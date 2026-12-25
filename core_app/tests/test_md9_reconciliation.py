"""MD9.F focused PostgreSQL reconciliation and private experience acceptance."""
from datetime import timedelta
from dataclasses import replace
from io import StringIO
from uuid import uuid4
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import connection, IntegrityError, transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app.models import ReconciliationRun, ReconciliationDecision, LedgerJournal, BusinessNotification, PaymentIntent
from core_app.payments import checkout, reconciliation as rec
from core_app.payments.config import PaymentConfig
from core_app.payments.ledger import Approvals
from core_app.payments.mock import PaymentDenied
from core_app.ordering import place_order
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
class ReconciliationTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL reconciliation required")
        self.buyer,product,*_=multi_fixture()
        cart,token=quote_order(self.buyer,[product])
        self.order=place_order(self.buyer,cart,token,"Synthetic address","","123")[0]
        self.market=self.order.market
        self.intent=self.order.payment_intents.get()
        self.approvals=Approvals(*[staff("f-"+duty,self.market,"FINANCE_READ","FINANCE_"+duty)
            for duty in ("PREPARE","REVIEW","AUTHORIZE")])
        self.reconciler=staff("f-reconciler",self.market,"FINANCE_READ","FINANCE_RECONCILE")
        self.start=timezone.now()-timedelta(days=1)

    def submit(self,scenario="succeeded"):
        checkout.submit(self.buyer,self.order.pk,self.intent.pk,"MTN",scenario=scenario)

    def fund(self):
        self.submit()
        checkout.verify(self.buyer,self.order.pk,self.intent.pk)
        checkout.post_verified(self.intent.pk,self.approvals)

    def capture(self,*,end=None,key=None,records=None,predecessor=None):
        return rec.capture(self.reconciler,self.market.pk,self.start,end or timezone.now(),
            key=key or uuid4(),records=records,predecessor_id=predecessor)

    def test_exact_match_independent_close_and_retained_integrity(self):
        self.fund()
        end=timezone.now()
        key=uuid4()
        run=self.capture(end=end,key=key)
        self.assertEqual([x["result"] for x in run.results],["matched"])
        self.assertEqual(self.capture(end=end,key=key).pk,run.pk)
        with self.assertRaises(PermissionDenied):
            rec.decide(self.reconciler,run.pk,close=True)
        decision=rec.decide(self.approvals.reviewer,run.pk,close=True)
        self.assertEqual(decision.decision,"closed")
        with self.assertRaises(IntegrityError),transaction.atomic():
            ReconciliationRun.objects.filter(pk=run.pk).update(results=[])
        with self.assertRaises(IntegrityError),transaction.atomic():
            ReconciliationDecision.objects.filter(pk=run.pk).delete()
        call_command("check_reconciliation_integrity",stdout=StringIO())
        self.assertEqual(LedgerJournal.objects.count(),1)

    def test_missing_or_mismatched_statement_followup_and_duplicate_rejection(self):
        self.fund()
        end=timezone.now()
        records=rec.statement_records(self.market.pk,self.start,end)
        with self.assertRaises(PaymentDenied):
            self.capture(end=end,records=records+records)
        bad=self.capture(end=end,records=(replace(records[0],amount=records[0].amount+1),))
        self.assertEqual(bad.results[0]["result"],"terms_mismatch")
        with self.assertRaises(PaymentDenied):
            rec.decide(self.approvals.reviewer,bad.pk,close=True)
        rec.decide(self.approvals.reviewer,bad.pk,close=False)
        follow=self.capture(end=end,predecessor=bad.pk)
        self.assertEqual(follow.results[0]["result"],"matched")
        self.assertEqual(rec.decide(self.approvals.reviewer,follow.pk,close=True).decision,"closed")
        missing=self.capture(end=end,records=())
        self.assertEqual(missing.results[0]["result"],"missing_statement")
        self.assertEqual(LedgerJournal.objects.count(),1)

    def test_uncertain_and_empty_never_close(self):
        empty=self.capture()
        self.assertEqual(empty.results,[])
        with self.assertRaises(PaymentDenied):
            rec.decide(self.approvals.reviewer,empty.pk,close=True)
        self.submit("unknown")
        run=self.capture()
        self.assertEqual(run.results[0]["result"],"unresolved_provider")
        with self.assertRaises(PaymentDenied):
            rec.decide(self.approvals.reviewer,run.pk,close=True)
        self.assertEqual(LedgerJournal.objects.count(),0)

    def test_private_workspace_and_buyer_statement(self):
        self.fund()
        run=self.capture()
        login(self.client,self.reconciler)
        url=reverse("finance_command")+"?market="+str(self.market.pk)+"&run="+str(run.pk)
        response=self.client.get(url)
        self.assertContains(response,"Finance command center")
        self.assertContains(response,"Matched")
        self.assertContains(self.client.get(url+"&queue=residual"),"Unallocated liability")
        self.assertContains(self.client.get(url+"&queue=payables"),"No records in this queue.")
        self.assertNotContains(response,"Accept matched snapshot")
        self.assertEqual(self.client.post(url,{"action":"close","run":run.pk}).status_code,403)
        login(self.client,self.approvals.reviewer)
        self.assertContains(self.client.get(url),"Accept matched snapshot")
        self.assertEqual(self.client.post(url,{"action":"close","run":run.pk}).status_code,302)
        self.client.force_login(self.buyer)
        response=self.client.get(reverse("financial_statements")+"?view=buyer")
        self.assertContains(response,"Recorded synthetic collection")
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertNotEqual(self.client.get(url).status_code,200)

    def test_financial_notice_is_private_and_in_app_only(self):
        from core_app.tests.test_md8_gateway import D_CONFIG
        from core_app.communications import notifications
        from core_app.models import CommunicationOutbox
        with override_settings(**D_CONFIG):
            self.fund()
            notice=BusinessNotification.objects.get(kind="finance_update",recipient=self.buyer)
            self.assertTrue(notifications.source_allowed(notice,self.buyer))
            self.assertFalse(notifications.source_allowed(notice,self.reconciler))
            notifications.project(notice.pk)
            notice.refresh_from_db()
            self.assertEqual(notice.outcome,"in_app")
            self.assertFalse(CommunicationOutbox.objects.filter(event_key=notice.pk).exists())

    def test_successful_provider_without_journal_cannot_close(self):
        self.submit("succeeded")
        checkout.verify(self.buyer,self.order.pk,self.intent.pk)
        run=self.capture()
        self.assertEqual(run.results[0]["result"],"missing_journal")
        with self.assertRaises(PaymentDenied):
            rec.decide(self.approvals.reviewer,run.pk,close=True)

    def test_refund_three_way_and_no_cash_failure(self):
        from core_app.payments import adjustments as adj
        self.fund()
        case=adj.request_case(self.buyer,self.order.pk,"cancellation",key=uuid4())
        adj.prepare(self.approvals.preparer,case.pk)
        adj.review(self.approvals.reviewer,case.pk,approve=True)
        adj.authorize(self.approvals.authorizer,case.pk,approve=True)
        adj.submit(case.pk,self.approvals)
        adj.verify(case.pk,self.approvals)
        run=self.capture()
        self.assertEqual({r["internal"]["op"] for r in run.results},{"collection","refund"})
        self.assertEqual({r["result"] for r in run.results},{"matched"})
        self.assertEqual(rec.decide(self.approvals.reviewer,run.pk,close=True).decision,"closed")
        call_command("check_financial_integrity",stdout=StringIO())


class ReconciliationTransferTests(TransactionTestCase):
    """Run existing evidence-bound direct settlement and reconcile all cash journals."""
    @override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
    def test_collection_and_direct_payout_three_way(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL required")
        from core_app.tests import test_md9_settlement as e
        self.fund=e.SettlementTests.fund.__get__(self)
        self.approve=e.SettlementTests.approve.__get__(self)
        self.direct_seller_obligations=e.SettlementTests.direct_seller_obligations.__get__(self)
        start=timezone.now()-timedelta(days=1)
        e.SettlementTests.test_direct_seller_fee_and_driver_obligations(self)
        intent=PaymentIntent.objects.get()
        market=intent.order.market
        actor=staff("f-transfer-recon",market,"FINANCE_READ","FINANCE_RECONCILE")
        run=rec.capture(actor,market.pk,start,timezone.now(),key=uuid4())
        self.assertEqual(len(run.results),3)
        self.assertEqual({r["result"] for r in run.results},{"matched"})
        self.assertEqual(rec.decide(self.approvals.reviewer,run.pk,close=True).decision,"closed")
        call_command("check_financial_integrity",stdout=StringIO())

    @override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
    def test_advance_and_return_three_way(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL required")
        from core_app.tests import test_md9_settlement as e
        self.fund=e.SettlementTests.fund.__get__(self)
        self.funded=e.SettlementTests.funded.__get__(self)
        self.approve=e.SettlementTests.approve.__get__(self)
        start=timezone.now()-timedelta(days=1)
        e.SettlementTests.test_verified_advance_return_and_exclusive_reimbursement_offset(self)
        intent=PaymentIntent.objects.get()
        market=intent.order.market
        actor=staff("f-advance-recon",market,"FINANCE_READ","FINANCE_RECONCILE")
        run=rec.capture(actor,market.pk,start,timezone.now(),key=uuid4())
        self.assertEqual({r["internal"]["op"] for r in run.results},{"collection","advance","return"})
        self.assertEqual({r["result"] for r in run.results},{"matched"})
        self.assertEqual(rec.decide(self.approvals.reviewer,run.pk,close=True).decision,"closed")
        call_command("check_financial_integrity",stdout=StringIO())
