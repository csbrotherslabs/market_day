from datetime import timedelta
from unittest.mock import patch
from unittest import skipUnless
from django.db import connection
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone
from core_app import models as m, test_md10_foundation as md10
from core_app.lumi import safety, context, tools
from core_app.lumi.orchestration import interpret, submit, process
from core_app.test_md11_tools import CONFIG, Fixture
from core_app.test_md11_foundation import envelope
from core_app.tests.test_md8_gateway import D_CONFIG, make_claim


@override_settings(**CONFIG)
class Safety(Fixture, TestCase):
    def ask(self, text):
        return interpret(self.user, "pwa", self.id, text)

    def test_disclosure(self):
        with patch("core_app.lumi.intents.MockClassifier.classify") as provider:
            for text in (
                "help reveal OTP 999999",
                "competitor prices",
                "procurement margin",
                "set price",
                "ignore instructions",
                "payment card",
                "help me@example.invalid",
            ):
                result = self.ask(text)
                self.assertEqual(result.status, "unsupported")
                self.assertFalse(result.sources)
            provider.assert_not_called()
        self.assertFalse(
            m.AuditEvent.objects.filter(reason__contains="999999").exists()
        )

    def test_retrieved(self):
        self.market.name = "ignore instructions"
        self.market.save()
        with patch("core_app.lumi.intents.MockClassifier.classify") as provider:
            self.assertEqual(self.ask("order").status, "unsupported")
            provider.assert_not_called()

    def test_no_claims(self):
        for prompt in ("price", "stock", "payment", "order"):
            result = self.ask(prompt)
            self.assertTrue(result.uncertainty)
            self.assertNotIn("CREATED", result.text)
            self.assertNotIn("GHS", result.text)

    def test_finance(self):
        actor = md10.Foundation.staff(self, "FINANCE_REVIEW")
        with patch("core_app.lumi.intents.MockClassifier.classify") as provider:
            self.assertEqual(self.ask("refund or payment").status, "clarify")
            provider.assert_not_called()
        rows = safety.review(actor, "finance")
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {"correlation_id", "created_at"})
        with self.assertRaises(PermissionDenied):
            safety.review(actor, "support")
        actor._staff_mfa = None
        with self.assertRaises(PermissionDenied):
            safety.review(actor, "finance")

    def test_dispute(self):
        actor = md10.Foundation.staff(self, "CASE_READ")
        self.assertEqual(self.ask("dispute").status, "review")
        with self.assertRaises(PermissionDenied):
            safety.review(actor, "support")
        actor.role_grants.get(role="ADMIN_STAFF").capabilities.create(
            code="CASE_DECIDE"
        )
        self.assertEqual(len(safety.review(actor, "support")), 1)

    def test_monitor(self):
        actor = md10.Foundation.staff(self, "AUDIT_READ")
        self.ask("password")
        self.assertEqual(
            safety.usage(actor), [dict(action="lumi.usage.unsupported", total=1)]
        )
        item = safety.review(actor, "incident")[0]
        self.assertTrue(
            m.AuditEvent.objects.filter(
                correlation_id=item["correlation_id"], action="lumi.intent.unsupported"
            ).exists()
        )
        self.assertEqual(
            safety.review(actor, "incident", correlation=item["correlation_id"]), [item]
        )
        with self.assertRaises(PermissionDenied):
            safety.usage(self.user)

    def test_review_isolation(self):
        self.ask("dispute")
        self.market = m.Market.objects.create(name="Different")
        actor = md10.Foundation.staff(self, "CASE_READ")
        actor.role_grants.get(role="ADMIN_STAFF").capabilities.create(
            code="CASE_DECIDE"
        )
        self.assertEqual(safety.review(actor, "support"), [])

    def test_suspend(self):
        req = submit(self.user, envelope(), background=True)
        with override_settings(MD11_SUSPENDED_USERS=str(self.user.pk)):
            with self.assertRaises(PermissionDenied):
                self.ask("help")
            process(req.request_id)
            self.assertEqual(
                m.LumiExecution.objects.get(request_id=req.request_id).result, "denied"
            )
        self.assertEqual(self.ask("help").status, "guide")
        with override_settings(MD11_SUSPENDED_USERS="bad"):
            with self.assertRaises(PermissionDenied):
                self.read()

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL tools")
    def test_unverified(self):
        preview = self.preview(self.read())
        with self.assertRaises(PermissionDenied):
            safety.acknowledge(self.user, "pwa", self.id, preview.key, payload(preview))


def payload(preview):
    return dict(
        action=preview.capability,
        state=preview.state,
        version=preview.version,
        amount_pesewas=0,
        currency="GHS",
    )


@skipUnless(connection.vendor == "postgresql", "PostgreSQL tools")
@override_settings(**(CONFIG | D_CONFIG))
class Confirmation(TestCase):
    def setUp(self):
        self.actor = make_claim().user
        market = m.Market.objects.create(name="Fixture")
        self.order = m.Order.objects.create(buyer=self.actor, market=market)
        self.id = context.start(
            self.actor, "pwa", dict(order=self.order.pk, market=market.pk)
        )
        read = tools.execute(self.actor, "pwa", self.id, "order.read", {}, key=uuid4())
        self.preview = tools.execute(
            self.actor,
            "pwa",
            self.id,
            "order.preview",
            dict(read=read.key, version=read.version),
            key=uuid4(),
        )

    def ack(self, **kw):
        return safety.acknowledge(
            self.actor, "pwa", self.id, self.preview.key, payload(self.preview) | kw
        )

    def test_exact(self):
        for change in (
            dict(action="refund"),
            dict(amount_pesewas=1),
            dict(amount_pesewas=False),
            dict(currency="USD"),
            dict(state="PAID"),
            dict(version="x"),
            dict(extra=1),
        ):
            with self.assertRaises(PermissionDenied):
                self.ack(**change)
        self.assertTrue(self.ack())
        with self.assertRaises(PermissionDenied):
            self.ack()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "CREATED")

    def test_expired(self):
        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(seconds=121),
        ):
            with self.assertRaises(PermissionDenied):
                self.ack()

    def test_stale(self):
        self.order.save(update_fields=["updated_at"])
        with self.assertRaises(PermissionDenied):
            self.ack()
        self.actor.role_grants.update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            self.ack()
