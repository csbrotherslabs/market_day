from uuid import uuid4
from unittest import skipUnless
from django.test import TestCase, override_settings, Client
from django.db import connection
from django.utils import timezone
from django.urls import reverse
from core_app import models as m
from core_app.test_md11_tools import CONFIG
from core_app.tests.test_md8_gateway import D_CONFIG, make_claim
from core_app.communications.lumi import record


@override_settings(**(CONFIG | D_CONFIG))
class Workspace(TestCase):
    def setUp(self):
        self.claim = make_claim()
        self.user = self.claim.user
        self.client.force_login(self.user)
        self.url = reverse("lumi_workspace")
        self.guard = self.client.get(self.url).context["guard"]

    def post(self, action, **kw):
        return self.client.post(self.url, dict(action=action, guard=self.guard, **kw))

    def test_history(self):
        res = self.post("sample", topic="Shopping list")
        self.assertContains(res, "GH₵40")
        self.assertIn("no-store", res["Cache-Control"])
        key = res.context["chat"]
        self.assertContains(self.post("ask", chat=key, prompt="help"), "support area")
        self.assertContains(self.post("archive", chat=key), "Read only")
        self.assertEqual(self.post("ask", chat=key, prompt="help").status_code, 403)
        self.post("forget", chat=key)
        self.assertFalse(m.LumiMemory.objects.filter(pk=key).exists())

    def test_privacy(self):
        res = self.post("ask", prompt="OTP 123456")
        self.assertNotContains(res, "123456")
        key = res.context["chat"]
        self.client.force_login(m.User.objects.create_user("second"))
        self.assertEqual(self.client.get(self.url, {"chat": key}).status_code, 403)
        self.assertEqual(self.post("new").status_code, 403)

    def test_role(self):
        from core_app.grants import WORKSPACE_SESSION_KEY

        self.user.role_grants.create(role="SELLER", scope="OWNED", source="DEVELOPMENT")
        session = self.client.session
        session[WORKSPACE_SESSION_KEY] = "SELLER"
        session.save()
        self.assertEqual(self.post("new").status_code, 403)
        self.assertContains(self.client.get(self.url), "Store overview")

    def test_guards(self):
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(self.url, {"action": "new"}).status_code, 403)
        self.assertEqual(
            self.post("sample", topic="Delivery assignment").status_code, 403
        )
        with override_settings(MD11_LUMI_STOP=True):
            self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_inbound(self):
        key = uuid4()
        record(key, self.claim.pk, "ORDER_STATUS", timezone.now(), "a" * 64)
        self.assertContains(self.client.get(self.url), "Continue WhatsApp")
        self.assertContains(self.post("handoff", event=key), "WhatsApp demo")
        self.assertEqual(self.post("handoff", event=key).status_code, 403)

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL tools")
    def test_ticket(self):
        market = m.Market.objects.create(name="Demo")
        order = m.Order.objects.create(market=market, buyer=self.user)
        res = self.post("bind", market=market.pk, resource=order.pk)
        key = res.context["chat"]
        for action in ("cancel", "confirm"):
            ticket = self.post("preview", chat=key).context["ticket"]
            self.assertEqual(
                self.post(action, chat=key, ticket=ticket).status_code, 200
            )
            self.assertEqual(
                self.post("confirm", chat=key, ticket=ticket).status_code, 403
            )
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
