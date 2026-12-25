"""Nonempty integrated MD9.G evidence and fail-closed gate acceptance."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from uuid import uuid4

from django.core.management import CommandError, call_command
from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from core_app.models import LedgerJournal, LedgerLine
from core_app.ordering import place_order
from core_app.payments import checkout, adjustments as adj, reconciliation as rec
from core_app.payments.config import PaymentConfig
from core_app.payments.ledger import Approvals
from core_app.payments.mock import PaymentDenied
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test", "mock", 100))
class FinancialReleaseTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL financial guards required")
        self.buyer, *products = multi_fixture()
        cart, token = quote_order(self.buyer, products)
        self.order = place_order(self.buyer, cart, token, "Synthetic delivery", "", "123")[0]
        self.intent = self.order.payment_intents.get()
        self.approvals = Approvals(*[staff("g-"+d, self.order.market, "FINANCE_READ", "FINANCE_"+d)
            for d in ("PREPARE", "REVIEW", "AUTHORIZE")])
        self.reconciler = staff("g-reconcile", self.order.market, "FINANCE_READ", "FINANCE_RECONCILE")

    def capture(self):
        return rec.capture(self.reconciler, self.order.market_id, timezone.now()-timedelta(days=1),
                           timezone.now(), key=uuid4())

    def fund(self):
        checkout.submit(self.buyer, self.order.pk, self.intent.pk, "MTN")
        checkout.verify(self.buyer, self.order.pk, self.intent.pk)
        return checkout.post_verified(self.intent.pk, self.approvals)

    def test_multi_seller_exact_collection_concurrent_post_and_refund(self):
        self.assertEqual(self.order.seller_orders.count(), 2)
        self.assertEqual(self.intent.amount_minor, 3155)
        checkout.submit(self.buyer, self.order.pk, self.intent.pk, "MTN")
        checkout.verify(self.buyer, self.order.pk, self.intent.pk)
        barrier = Barrier(2)
        def post():
            try:
                barrier.wait(timeout=15)
                return checkout.post_verified(self.intent.pk, self.approvals).pk
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: post(), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(LedgerJournal.objects.count(), 1)
        c = adj.request_case(self.buyer, self.order.pk, "cancellation", key=uuid4())
        self.assertEqual(c.amount_minor, 3155)
        adj.prepare(self.approvals.preparer, c.pk)
        adj.review(self.approvals.reviewer, c.pk, approve=True)
        adj.authorize(self.approvals.authorizer, c.pk, approve=True)
        adj.submit(c.pk, self.approvals, scenario="unknown")
        self.assertEqual(adj.verify(c.pk, self.approvals).state, "uncertain")
        self.assertEqual(LedgerJournal.objects.count(), 1)
        held = self.capture()
        with self.assertRaises(PaymentDenied):
            rec.decide(self.approvals.reviewer, held.pk, close=True)
        rec.decide(self.approvals.reviewer, held.pk, close=False)
        adj.resolve_mock(c.pk, "succeeded")
        refund = adj.verify(c.pk, self.approvals)
        self.assertEqual(refund.state, "confirmed")
        self.assertEqual(adj.verify(c.pk, self.approvals).journal_id, refund.journal_id)
        run = rec.capture(self.reconciler, self.order.market_id, held.window_start, held.window_end,
                          key=uuid4(), predecessor_id=held.pk)
        self.assertEqual({row["result"] for row in run.results}, {"matched"})
        self.assertEqual(rec.decide(self.approvals.reviewer, run.pk, close=True).decision, "closed")
        self.assertEqual(LedgerJournal.objects.count(), 2)
        for code in ("buyer_liability", "provider_clearing"):
            lines = LedgerLine.objects.filter(account__code=code)
            self.assertEqual(sum(l.amount_minor * (1 if l.side == "D" else -1) for l in lines), 0)
        call_command("check_financial_integrity", require_mock_config=True, stdout=StringIO())

    def test_missing_guard_fails_without_repair(self):
        self.fund()
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE core_app_reconciliationrun DISABLE TRIGGER md9_f_capture")
        try:
            with self.assertRaises(CommandError):
                call_command("check_financial_integrity", stdout=StringIO())
            self.assertEqual(LedgerJournal.objects.count(), 1)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_reconciliationrun ENABLE TRIGGER md9_f_capture")

    def test_disabled_mock_requirement_and_unresolved_report(self):
        checkout.submit(self.buyer, self.order.pk, self.intent.pk, "MTN", scenario="unknown")
        report = StringIO()
        call_command("check_financial_integrity", require_mock_config=True, stdout=report)
        self.assertIn("Collection attempts awaiting resolution or posting: 1", report.getvalue())
        with override_settings(MD9_PAYMENT=PaymentConfig("test")):
            with self.assertRaises(CommandError):
                call_command("check_financial_integrity", require_mock_config=True, stdout=StringIO())
        self.assertFalse(LedgerJournal.objects.exists())

    def test_reconciliation_rollback_preserves_retained_evidence(self):
        from django.db.migrations.executor import MigrationExecutor
        self.fund()
        run = self.capture()
        from core_app.models import ReconciliationRun
        try:
            with self.assertRaisesMessage(RuntimeError, "retained reconciliation"):
                MigrationExecutor(connection).migrate([("core_app", "0049_governed_settlement")])
            # Django commits each successful reverse migration separately.
            # Verify retained MD9 evidence and its guard before restoring later apps.
            self.assertTrue(ReconciliationRun.objects.filter(pk=run.pk).exists())
            with connection.cursor() as cursor:
                cursor.execute("""SELECT count(*) FROM pg_trigger
                    WHERE tgrelid='core_app_reconciliationrun'::regclass
                    AND tgname='md9_f_capture' AND tgenabled IN ('O','A')""")
                self.assertEqual(cursor.fetchone()[0], 1)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
        call_command("check_financial_integrity", stdout=StringIO())

    def test_settlement_rollback_preserves_retained_policy(self):
        from django.db.migrations.executor import MigrationExecutor
        from core_app.models import SettlementPolicy
        from core_app.payments import settlements
        policy = settlements.register_policy(self.order.market_id, self.approvals,
                                              commission_bps=0, errand_minor=0, driver_minor=0)
        try:
            with self.assertRaisesMessage(RuntimeError, "retained settlement"):
                MigrationExecutor(connection).migrate([("core_app", "0048_financial_adjustments")])
            self.assertTrue(SettlementPolicy.objects.filter(pk=policy.pk).exists())
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
        call_command("check_financial_integrity", stdout=StringIO())
