from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal, localcontext
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings

from core_app.models import Country, Market, OperationalCapability
from core_app.payments.authorization import require_finance, require_independent
from core_app.payments.config import PaymentConfig, load_config
from core_app.payments.contracts import Channel, Operation, PaymentRequest, ProviderStatus, Submission
from core_app.payments.lifecycle import PaymentState, AdjustmentState, SettlementState, require_transition
from core_app.payments.mock import MockPaymentProvider, PaymentDenied, configured_provider
from core_app.payments.money import money, round_calculation, to_minor_units, from_minor_units
from core_app.payments.policy import CommercialPolicy, PolicyRegistry, PolicyStatus
from core_app.tests.test_procurement_spending import staff

MOCK = PaymentConfig("test", "mock", 5)


class FinancialFoundationTests(SimpleTestCase):
    def setUp(self):
        self.request = PaymentRequest(uuid4(), Operation.COLLECT, uuid4(), Channel.MOBILE_MONEY, 30000)

    def test_configuration_fails_closed(self):
        self.assertEqual(load_config("development", {}).mode, "disabled")
        for values in ({"MD9_PAYMENT_MODE": "live"}, {"MD9_PAYMENT_MODE": "mock"},
                       {"MD9_MOCK_ATTEMPT_LIMIT": "-1"}, {"MD9_TRANSPORT_TIMEOUT_SECONDS": "31"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                load_config("test", values)
        with self.assertRaises(ValueError):
            load_config("production", {"MD9_PAYMENT_MODE": "mock", "MD9_MOCK_ATTEMPT_LIMIT": "2"})
        with self.assertRaises(PaymentDenied):
            MockPaymentProvider(PaymentConfig("production"))
        with override_settings(DJANGO_ENV="production", MD9_PAYMENT=MOCK), self.assertRaises(PaymentDenied):
            configured_provider()

    def test_money_precision_and_ranges(self):
        self.assertEqual(to_minor_units("300.01"), 30001)
        self.assertEqual(from_minor_units(30001), Decimal("300.01"))
        self.assertEqual(round_calculation("1.005"), Decimal("1.01"))
        self.assertEqual(money(Decimal("2.000")), Decimal("2.00"))
        for value in (True, 1.0, "2.001", "NaN", Decimal("Infinity"), "-1", "100000000", "1e3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                money(value)
        for value in (True, 1.0, -1, 10_000_000_000):
            with self.assertRaises(ValueError):
                from_minor_units(value)
        with self.assertRaises(ValueError):
            money("1.00", currency="USD")
        with localcontext() as ctx:
            ctx.prec = 2
            self.assertEqual(to_minor_units("99999999.99"), 9999999999)

    def test_submit_verify_and_statement_separate(self):
        provider = MockPaymentProvider(MOCK, observation=ProviderStatus.SUCCEEDED)
        receipt = provider.submit(self.request)
        self.assertIs(receipt.submission, Submission.ACCEPTED)
        observed = provider.verify(self.request.request_id)
        self.assertTrue(observed.synthetic)
        self.assertIs(observed.status, ProviderStatus.SUCCEEDED)
        self.assertEqual(observed.amount_minor, 30000)
        self.assertEqual(provider.statement().observations, (observed,))
        self.assertNotIn(str(self.request.subject_id), repr(self.request))
        self.assertNotIn("30000", repr(observed))
        self.assertEqual(provider.submit(self.request), receipt)
        with self.assertRaises(PaymentDenied):
            provider.submit(replace(self.request, amount_minor=30001))
        self.assertEqual(provider.usage()["attempts"], 1)

    def test_concurrent_replay_and_limit(self):
        provider = MockPaymentProvider(PaymentConfig("test", "mock", 1))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(provider.submit, [self.request] * 8))
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(provider.usage()["attempts"], 1)
        with self.assertRaises(PaymentDenied):
            provider.submit(replace(self.request, request_id=uuid4()))

    def test_uncertain_does_not_retry_or_assume_success(self):
        provider = MockPaymentProvider(MOCK, submission=Submission.UNKNOWN, observation=ProviderStatus.UNKNOWN)
        result = provider.submit(self.request)
        self.assertIsNone(result.provider_reference)
        self.assertEqual(provider.submit(self.request), result)
        self.assertIs(provider.verify(self.request.request_id).status, ProviderStatus.UNKNOWN)
        self.assertEqual(provider.usage()["attempts"], 1)

    def test_refund_limit_and_payout_pagination(self):
        provider = MockPaymentProvider(MOCK, observation=ProviderStatus.SUCCEEDED)
        refund = replace(self.request, operation=Operation.REFUND, request_id=uuid4(),
                         amount_minor=20000, original_collection=self.request.request_id)
        with self.assertRaises(PaymentDenied):
            provider.submit(refund)
        provider.submit(self.request)
        with self.assertRaises(PaymentDenied):
            provider.submit(replace(refund, subject_id=uuid4()))
        provider.submit(refund)
        with self.assertRaises(PaymentDenied):
            provider.submit(replace(refund, request_id=uuid4(), amount_minor=10001))
        provider.submit(replace(refund, request_id=uuid4(), amount_minor=10000))
        provider.submit(replace(self.request, request_id=uuid4(), operation=Operation.PAYOUT))
        first = provider.statement(limit=2)
        self.assertEqual(first.next_offset, 2)
        self.assertIsNone(provider.statement(offset=first.next_offset, limit=2).next_offset)

    def test_independent_lifecycle_graphs(self):
        require_transition(PaymentState.INITIATED, PaymentState.PENDING)
        require_transition(PaymentState.UNCERTAIN, PaymentState.VERIFIED)
        require_transition(AdjustmentState.APPROVED, AdjustmentState.SUBMITTED)
        require_transition(SettlementState.DISBURSEMENT_PENDING, SettlementState.SETTLED)
        for before, after in ((PaymentState.INITIATED, PaymentState.VERIFIED),
                              (PaymentState.PENDING, SettlementState.SETTLED),
                              (PaymentState.VERIFIED, PaymentState.FAILED),
                              (SettlementState.ELIGIBLE, SettlementState.SETTLED),
                              (AdjustmentState.REQUESTED, AdjustmentState.CONFIRMED)):
            with self.assertRaises(ValueError):
                require_transition(before, after)

    def test_unapproved_policy_and_versioning(self):
        draft = CommercialPolicy(uuid4(), 1)
        self.assertIsNone(draft.commission_bps)
        with self.assertRaises(ValueError):
            draft.require_synthetic()
        with self.assertRaises(ValueError):
            replace(draft, status=PolicyStatus.SYNTHETIC).require_synthetic()
        with self.assertRaises(ValueError):
            replace(draft, status="approved")
        with self.assertRaises(ValueError):
            replace(draft, commission_bps=10001)
        second = replace(draft, revision=2, commission_bps=0)
        registry = PolicyRegistry().append(draft).append(second)
        self.assertIsNone(registry.get(draft.policy_id, 1).commission_bps)
        with self.assertRaises(ValueError):
            registry.append(second)
        with self.assertRaises(ValueError):
            registry.append(replace(second, revision=4))


class FinanceAuthorityTests(TestCase):
    def setUp(self):
        country = Country.objects.get(pk="GH")
        self.market = Market.objects.create(name="Finance fixture A", country_ref=country)
        self.other = Market.objects.create(name="Finance fixture B", country_ref=country)
        self.preparer = staff("finance-preparer", self.market, "FINANCE_READ", "FINANCE_PREPARE")
        self.reviewer = staff("finance-reviewer", self.market, "FINANCE_READ", "FINANCE_REVIEW")

    def test_scoped_independent_actions(self):
        require_finance(self.preparer, "FINANCE_PREPARE", self.market.pk)
        from core_app.operations_policy import has, at_market
        self.assertFalse(has(self.preparer, "FINANCE_PREPARE"))
        self.assertFalse(at_market(self.preparer, "FINANCE_PREPARE", self.market.pk))
        require_independent(self.reviewer, "FINANCE_REVIEW", self.market.pk,
                            previous_actor_ids=[self.preparer.pk], beneficiary_ids=[])
        for actor, code, market in ((self.preparer, "FINANCE_AUTHORIZE", self.market),
                                    (self.reviewer, "FINANCE_REVIEW", self.other)):
            with self.assertRaises(PermissionDenied):
                require_finance(actor, code, market.pk)
        with self.assertRaises(PermissionDenied):
            require_independent(self.reviewer, "FINANCE_REVIEW", self.market.pk,
                                previous_actor_ids=[self.reviewer.pk], beneficiary_ids=[])
        with self.assertRaises(PermissionDenied):
            require_independent(self.reviewer, "FINANCE_REVIEW", self.market.pk,
                                previous_actor_ids=[], beneficiary_ids=[self.reviewer.pk])

    def test_no_legacy_or_stale_proof_or_conflicting_duties(self):
        user = User.objects.create_superuser("finance-superuser", email="fixture@example.invalid", password="synthetic-only-fixture")
        with self.assertRaises(PermissionDenied):
            require_finance(user, "FINANCE_READ", self.market.pk)
        proof = self.preparer._staff_mfa
        self.preparer._staff_mfa = (proof[0], proof[1], proof[2] - 901)
        with self.assertRaises(PermissionDenied):
            require_finance(self.preparer, "FINANCE_PREPARE", self.market.pk)
        self.preparer._staff_mfa = proof
        grant = self.preparer.role_grants.get(role="ADMIN_STAFF")
        OperationalCapability.objects.create(grant=grant, code="FINANCE_REVIEW")
        with self.assertRaises(PermissionDenied):
            require_finance(self.preparer, "FINANCE_PREPARE", self.market.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OperationalCapability.objects.create(grant=grant, code="FINANCE_UNRECOGNIZED")

    def test_no_implicit_finance_grants(self):
        existing = staff("nonfinancial", self.market)
        with self.assertRaises(PermissionDenied):
            require_finance(existing, "FINANCE_READ", self.market.pk)
        # A stale in-memory User must not retain finance rights after email changes.
        User.objects.filter(pk=self.preparer.pk).update(email="changed@example.invalid")
        with self.assertRaises(PermissionDenied):
            require_finance(self.preparer, "FINANCE_PREPARE", self.market.pk)
        self.reviewer.role_grants.filter(role="ADMIN_STAFF").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            require_finance(self.reviewer, "FINANCE_REVIEW", self.market.pk)
