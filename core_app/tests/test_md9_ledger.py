from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import StringIO
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import IntegrityError, connection, connections, transaction
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from core_app.models import Country, Currency, Market, LedgerAccount, LedgerJournal, LedgerLine, Order
from core_app.payments.config import PaymentConfig
from core_app.payments.contracts import Channel, Operation, PaymentRequest, ProviderStatus
from core_app.payments.ledger import (Approvals, account_balance, allocate_mock_collection,
                                      post_mock_collection, reverse_mock_journal)
from core_app.payments.ledger_types import Code, Entry, SHARED, Side, allocate_minor, normalized
from core_app.payments.mock import MockPaymentProvider, PaymentDenied
from core_app.tests.test_procurement_spending import staff

MOCK = PaymentConfig("test", "mock", 5)


class AllocationTests(SimpleTestCase):
    def test_largest_remainder_and_canonical_tie(self):
        refs = [UUID(int=n) for n in (3, 2, 1)]
        self.assertEqual(allocate_minor(5, dict.fromkeys(refs, 1)),
                         {UUID(int=1): 2, UUID(int=2): 2, UUID(int=3): 1})
        self.assertEqual(sum(allocate_minor(9999999999, {refs[0]: 7, refs[1]: 3}).values()), 9999999999)

    def test_invalid_weight_or_journal(self):
        ref = uuid4()
        for value in (True, 0, -1, 1.1):
            with self.assertRaises(ValueError):
                allocate_minor(100, {ref: value})
        with self.assertRaises(ValueError):
            Entry(Code.PROVIDER_CLEARING, ref, Side.DEBIT, 1)
        with self.assertRaises(ValueError):
            Entry(Code.SELLER_PAYABLE, SHARED, Side.CREDIT, 1)
        with self.assertRaises(ValueError):
            normalized((Entry(Code.PROVIDER_CLEARING, SHARED, Side.DEBIT, 1),
                        Entry(Code.BUYER_LIABILITY, ref, Side.CREDIT, 2)))


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=MOCK)
class LedgerTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL ledger guards required")
        currency, _ = Currency.objects.get_or_create(pk="GHS", defaults={"minor_units": 2})
        country, _ = Country.objects.get_or_create(pk="GH", defaults={"name": "Ghana", "currency": currency, "timezone": "Africa/Accra"})
        # Use inherited staff fixture: no automatic issuance, current MFA proof.
        self.market = Market.objects.create(name="Synthetic book", country_ref=country)
        self.other = Market.objects.create(name="Other book", country_ref=country)
        self.preparer = staff("ledger-preparer", self.market, "FINANCE_READ", "FINANCE_PREPARE")
        self.reviewer = staff("ledger-reviewer", self.market, "FINANCE_READ", "FINANCE_REVIEW")
        self.authorizer = staff("ledger-authorizer", self.market, "FINANCE_READ", "FINANCE_AUTHORIZE")
        self.approvals = Approvals(self.preparer, self.reviewer, self.authorizer)
        self.request = PaymentRequest(uuid4(), Operation.COLLECT, uuid4(), Channel.MOBILE_MONEY, 101)
        self.provider = MockPaymentProvider(MOCK, observation=ProviderStatus.SUCCEEDED)
        self.provider.submit(self.request)
        self.key = uuid4()

    def post(self, **changes):
        params = dict(market_id=self.market.pk, approvals=self.approvals, request=self.request,
                      provider=self.provider, key=self.key)
        return post_mock_collection(**(params | changes))

    def allocate(self, journal, **changes):
        params = dict(market_id=self.market.pk, approvals=self.approvals, collection_id=journal.pk,
                      key=uuid4(), evidence=uuid4(), credits=(
                          Entry(Code.SELLER_PAYABLE, uuid4(), Side.CREDIT, 100),
                          Entry(Code.DELIVERY_PAYABLE, uuid4(), Side.CREDIT, 1)))
        return allocate_mock_collection(**(params | changes))

    def reverse(self, journal, **changes):
        params = dict(market_id=self.market.pk, approvals=self.approvals,
                      journal_id=journal.pk, key=uuid4(), evidence=uuid4())
        return reverse_mock_journal(**(params | changes))

    def test_post_allocation_and_report(self):
        order_count = Order.objects.count()
        j = self.post()
        self.assertTrue(j.posted)
        self.assertEqual(self.post().pk, j.pk)
        a = self.allocate(j)
        self.assertEqual(a.total_minor, 101)
        self.assertEqual(Order.objects.count(), order_count)
        for code, expected in [(Code.PROVIDER_CLEARING, 101), (Code.BUYER_LIABILITY, 0),
                               (Code.SELLER_PAYABLE, 100), (Code.DELIVERY_PAYABLE, 1)]:
            account = LedgerAccount.objects.get(code=code)
            self.assertEqual(account_balance(actor=self.preparer, market_id=self.market.pk,
                                             account_id=account.pk), expected)
        out = StringIO()
        call_command("check_ledger_integrity", stdout=out)
        self.assertIn("Invalid journal shape/seal: 0", out.getvalue())
        self.assertIn("Invalid journal digest: 0", out.getvalue())
        self.assertNotIn(str(j.pk), out.getvalue())

    def test_replay_conflict_and_failed_pending_unbound(self):
        self.post()
        with self.assertRaises(PaymentDenied):
            self.post(key=uuid4())
        with self.assertRaises(PaymentDenied):
            self.post(request=replace(self.request, subject_id=uuid4()))
        pending = MockPaymentProvider(MOCK, observation=ProviderStatus.PENDING)
        pending.submit(self.request)
        with self.assertRaises(PaymentDenied):
            self.post(provider=pending)
        self.assertEqual(LedgerJournal.objects.count(), 1)

    def test_independent_authority_and_disabled(self):
        with self.assertRaises(PermissionDenied):
            self.post(approvals=Approvals(self.preparer, self.preparer, self.authorizer))
        with self.assertRaises(PermissionDenied):
            self.post(market_id=self.other.pk)
        with override_settings(MD9_PAYMENT=PaymentConfig("test")), self.assertRaises(PaymentDenied):
            self.post()
        j = self.post()
        self.reviewer.role_grants.filter(role="ADMIN_STAFF").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            self.post()
        self.assertEqual(LedgerJournal.objects.get().pk, j.pk)

    def test_duplicate_allocation_and_atomic_failed_seal(self):
        j = self.post()
        with self.assertRaises(ValueError):
            self.allocate(j, credits=(Entry(Code.SELLER_PAYABLE, uuid4(), Side.CREDIT, 100),))
        self.assertEqual(LedgerJournal.objects.count(), 1)
        a = self.allocate(j)
        accounts = LedgerAccount.objects.count()
        with self.assertRaises(PaymentDenied):
            self.allocate(j)
        self.assertEqual(LedgerJournal.objects.count(), 2)
        self.assertEqual(LedgerAccount.objects.count(), accounts)
        self.assertEqual(LedgerLine.objects.count(), a.line_count + j.line_count)

    def test_exact_reversal_order_and_reallocation(self):
        j = self.post()
        a = self.allocate(j)
        with self.assertRaises(PaymentDenied):
            self.reverse(j)
        rev = self.reverse(a)
        self.assertEqual({(l.account_id, l.amount_minor, l.side) for l in rev.lines.all()},
                         {(l.account_id, l.amount_minor, "D" if l.side == "C" else "C") for l in a.lines.all()})
        with self.assertRaises(PaymentDenied):
            self.reverse(a)
        with self.assertRaises(PaymentDenied):
            self.reverse(rev)
        corrected = self.allocate(j)
        self.reverse(corrected)
        self.reverse(j)
        with self.assertRaises(PaymentDenied):
            self.allocate(j)

    def test_database_immutable_and_no_late_lines(self):
        j = self.post()
        line = j.lines.first()
        for change in (
            lambda: LedgerJournal.objects.filter(pk=j.pk).update(total_minor=2),
            lambda: LedgerJournal.objects.filter(pk=j.pk).update(posted=False),
            lambda: LedgerJournal.objects.filter(pk=j.pk).delete(),
            lambda: LedgerLine.objects.filter(pk=line.pk).update(amount_minor=2),
            lambda: LedgerLine.objects.filter(pk=line.pk).delete(),
            lambda: LedgerAccount.objects.filter(pk=line.account_id).update(code=Code.PROVIDER_FEE),
            lambda: LedgerLine.objects.create(journal=j, account=line.account, side="D", amount_minor=1),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                change()
        self.assertEqual(j.lines.count(), 2)

    def test_unsealed_cannot_commit_and_unbalanced_rejected(self):
        def draft():
            return LedgerJournal.objects.create(market=self.market, kind="collection",
                subject_ref=uuid4(), idempotency_key=uuid4(), evidence_ref=uuid4(), fingerprint="a"*64,
                collection_channel="mobile_money", total_minor=100, line_count=2,
                prepared_by=self.preparer, reviewed_by=self.reviewer, authorized_by=self.authorizer)
        with self.assertRaises(IntegrityError), transaction.atomic():
            draft()
        with self.assertRaises(IntegrityError), transaction.atomic():
            j = draft()
            LedgerJournal.objects.filter(pk=j.pk).update(posted=True)
        self.assertFalse(LedgerJournal.objects.exists())

    def test_cross_market_line_direct_db_rejected(self):
        other = LedgerAccount.objects.create(market=self.other, code=Code.PROVIDER_CLEARING, subject_ref=SHARED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            j = LedgerJournal.objects.create(market=self.market, kind="collection", subject_ref=uuid4(),
                idempotency_key=uuid4(), evidence_ref=uuid4(), fingerprint="a"*64, collection_channel="mobile_money",
                total_minor=100, line_count=2, prepared_by=self.preparer, reviewed_by=self.reviewer,
                authorized_by=self.authorizer)
            LedgerLine.objects.create(journal=j, account=other, side="D", amount_minor=100)
        self.assertFalse(LedgerJournal.objects.exists())

    def test_concurrent_collection_replay(self):
        def post(_):
            try:
                return self.post().pk
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(post, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(LedgerJournal.objects.count(), 1)

    def test_concurrent_allocations_only_one_posts(self):
        j = self.post()
        def attempt(_):
            try:
                return self.allocate(j).pk
            except PaymentDenied:
                return None
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(LedgerJournal.objects.filter(kind="allocation").count(), 1)

    def test_balanced_but_wrong_shape_or_authority_rejected(self):
        # Even correctly balanced lines cannot invent collection account semantics
        # or use a reviewer as preparer via a raw ORM write.
        for wrong_shape in (True, False):
            with self.assertRaises(IntegrityError), transaction.atomic():
                subject = uuid4()
                j = LedgerJournal.objects.create(market=self.market, kind="collection",
                    subject_ref=subject, idempotency_key=uuid4(), evidence_ref=uuid4(),
                    fingerprint="a"*64, collection_channel="mobile_money", total_minor=100, line_count=2,
                    prepared_by=self.preparer if wrong_shape else self.reviewer,
                    reviewed_by=self.reviewer if wrong_shape else self.preparer,
                    authorized_by=self.authorizer)
                debit = LedgerAccount.objects.create(market=self.market,
                    code=Code.PROVIDER_FEE if wrong_shape else Code.PROVIDER_CLEARING, subject_ref=SHARED)
                credit = LedgerAccount.objects.create(market=self.market,
                    code=Code.BUYER_LIABILITY, subject_ref=subject)
                LedgerLine.objects.bulk_create([LedgerLine(journal=j, account=debit, side="D", amount_minor=100),
                    LedgerLine(journal=j, account=credit, side="C", amount_minor=100)])
                LedgerJournal.objects.filter(pk=j.pk).update(posted=True)
        self.assertFalse(LedgerJournal.objects.exists())
        self.assertFalse(LedgerAccount.objects.exists())

    def test_downgrade_guard_retains_evidence(self):
        from importlib import import_module
        from django.apps import apps
        j = self.post()
        migration = import_module("core_app.migrations.0046_financial_ledger")
        with self.assertRaisesMessage(RuntimeError, "retained accounting evidence"):
            with connection.schema_editor() as editor:
                migration.remove_guards(apps, editor)
        self.assertTrue(LedgerJournal.objects.get(pk=j.pk).posted)

    def test_ledger_read_cannot_cross_scope(self):
        j = self.post()
        with self.assertRaises(PermissionDenied):
            account_balance(actor=self.preparer, market_id=self.other.pk, account_id=j.lines.first().account_id)
        foreign = LedgerAccount.objects.create(market=self.other, code=Code.PROVIDER_CLEARING, subject_ref=SHARED)
        with self.assertRaises(PermissionDenied):
            account_balance(actor=self.preparer, market_id=self.market.pk, account_id=foreign.pk)
