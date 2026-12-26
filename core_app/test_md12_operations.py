from datetime import timedelta
import json
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app import models as m, test_md10_briefings as md10
from core_app.tests import test_md8_support_experience as md8
from core_app.tests.test_procurement_workspace import login
from core_app.tests.role_fixtures import fixture_role
from core_app.communications import support
from core_app.communications.webhook import _signature
from core_app.lumi import operations as ops, continuity as ch, buyer, context, seller
from core_app.test_md12_tasks import LOCAL
from core_app.payments.config import PaymentConfig

MOCK = (
    md8.F_CONFIG
    | LOCAL
    | dict(MD9_PAYMENT=PaymentConfig("test", "mock", 100), MD10_MOCK_BRIEFINGS=True)
)


def request(user, role="BUYER"):
    user._workspace_context = role
    client = Client()
    login(client, user)
    return SimpleNamespace(user=user, session=client.session)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL only")
@override_settings(**MOCK)
class Ops(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.claim, cls.first, cls.market, cls.order = md8.fixture()
        cls.mid = cls.market.pk
        cls.reviewer = md8.staff("ops-review", cls.market, "CASE_READ", "CASE_DECIDE")
        cls.peer = md8.staff("ops-peer", cls.market, "CASE_READ", "CASE_DECIDE")
        cls.reader = md8.staff(
            "ops-read",
            cls.market,
            "CASE_READ",
            "ORDER_READ",
            "MARKET_READ",
            "ORDER_DISPATCH",
            "QA_READ",
            "QA_EXCEPTION_REVIEW",
            "PROCUREMENT_EXCEPTION",
        )
        cls.finance = md8.staff(
            "ops-finance", cls.market, "FINANCE_READ", "FINANCE_RECONCILE"
        )

    def setUp(self):
        self.r = request(self.claim.user)
        self.c = buyer.select(self.r, self.mid)

    def staff(self, user):
        return request(user, "ADMIN_STAFF")

    def open(self):
        return support.open_case(
            self.r.user, self.order.pk, "QUALITY", "private test body", uuid4()
        )[0]

    def test_roles(self):
        for r in (self.r, self.staff(self.reviewer)):
            with self.assertRaises(PermissionDenied):
                ops.report(r, self.mid, ["orders"])
        with self.assertRaises(PermissionDenied):
            ops.report(self.staff(self.reader), self.mid + 1, ["orders"])

    def test_report(self):
        r = self.staff(self.reader)
        data = ops.report(
            r,
            self.mid,
            ["orders", "delivery", "support", "quality", "management", "procurement"],
        )
        self.assertEqual(data["sections"]["orders"]["active"], 1)
        self.assertNotIn("Synthetic address", str(data))
        for desk in ("quality", "delivery", "procurement"):
            self.assertIn("next_step", ops.investigate(r, self.mid, desk))

    def test_finance(self):
        with self.assertRaises(PermissionDenied):
            ops.report(self.staff(self.reader), self.mid, ["orders", "finance"])
        r = self.staff(self.finance)
        self.assertIn(
            "ledger", ops.report(r, self.mid, ["finance"])["sections"]["finance"]
        )
        self.assertFalse(ops.investigate(r, self.mid, "finance")["reconciliation"])

    def test_staff_mfa(self):
        r = self.staff(self.finance)
        r.user._staff_mfa = [r.user.pk, 0, 0]
        with self.assertRaises(PermissionDenied):
            ops.report(r, self.mid, ["finance"])

    def test_cases(self):
        case = self.open()
        self.assertEqual(ops.case_status(self.r, self.c, case.pk)["status"], "OPEN")
        other = request(m.User.objects.create_user("other"))
        c = buyer.select(other, self.mid)
        with self.assertRaises(PermissionDenied):
            ops.case_status(other, c, case.pk)
        with self.assertRaises(PermissionDenied):
            ops.support_draft(other, c, self.order.pk, "wrong item")

    def test_classify(self):
        for text, issue in [
            ("Damaged tomato", "damaged"),
            ("wrong order", "incorrect"),
            ("cancel order", "cancel"),
        ]:
            self.assertEqual(
                ops.support_draft(self.r, self.c, self.order.pk, text)["issue"], issue
            )
        self.assertTrue(
            ops.support_draft(self.r, self.c, self.order.pk, "wrong and missing")[
                "clarify"
            ]
        )
        self.assertFalse(m.SupportCase.objects.exists())

    def test_handover(self):
        case = self.open()
        a, b = self.staff(self.reviewer), self.staff(self.peer)

        def step(actor, action, revision):
            return ops.route_case(
                actor, self.mid, case.pk, action, revision, uuid4(), confirmed=True
            )

        self.assertNotIn("private test body", str(ops.escalations(a, self.mid)))
        with self.assertRaises(PermissionDenied):
            step(self.staff(self.reader), "TAKE", case.revision)
        taken = step(a, "TAKE", case.revision)
        with self.assertRaises(PermissionDenied):
            step(b, "ESCALATE", taken["revision"])
        sent = step(a, "ESCALATE", taken["revision"])
        with self.assertRaises(PermissionDenied):
            step(a, "TAKE", sent["revision"])
        self.assertEqual(step(b, "TAKE", sent["revision"])["status"], "IN_REVIEW")

    def send(self, intent, key=None, bad=False, expected=204):
        key = key or uuid4()
        raw = json.dumps(
            dict(event_key=str(key), claim_id=str(self.claim.pk), intent=intent)
        ).encode()
        stamp = str(int(timezone.now().timestamp()))
        sig = "0" * 64 if bad else _signature("mock_lumi_inbound", stamp, raw)
        result = self.client.post(
            reverse("mock_lumi_inbound"),
            raw,
            content_type="application/json",
            HTTP_X_MD8_TIMESTAMP=stamp,
            HTTP_X_MD8_SIGNATURE=sig,
        )
        self.assertEqual(result.status_code, 403 if bad else expected)
        return key

    def ticket(self, intent):
        return ch.issue(self.r, self.c, inbound_key=self.send(intent))

    def use(self, d, args, r=None):
        return ch.resume(r or self.r, d["task"], d["token"], args)

    def test_signed_replay(self):
        self.send("PRODUCT_SEARCH", bad=True)
        key = self.send("ORDER_STATUS")
        self.send("ORDER_STATUS", key)
        d = ch.issue(self.r, self.c, inbound_key=key)
        args = dict(order=self.order.pk)
        with self.assertRaises(PermissionDenied):
            ch.issue(self.r, self.c, inbound_key=key)
        self.assertEqual(self.use(d, args)["result"]["status"], "CREATED")
        with self.assertRaises(PermissionDenied):
            self.use(d, args)
        self.assertFalse(m.CommunicationOutbox.objects.exists())

    def test_expiry(self):
        d = self.ticket("SUPPORT")
        with patch.object(
            timezone, "now", return_value=d["expires"] + timedelta(seconds=1)
        ), self.assertRaises(PermissionDenied):
            self.use(d, dict(order=self.order.pk, text="damaged"))

    def test_devices(self):
        d = ch.issue(self.r, self.c, intent="ORDER_STATUS")
        args = dict(order=self.order.pk)
        with self.assertRaises(PermissionDenied):
            self.use(d, args, request(m.User.objects.create_user("intruder")))
        second = request(self.claim.user)
        self.assertEqual(ch.tasks(second, self.c)[0]["task"], d["task"])
        self.assertEqual(self.use(d, args, second)["task"], d["task"])
        self.assertFalse(ch.tasks(second, self.c))

    def test_failure_recovery(self):
        d = self.ticket("PRODUCT_SEARCH")
        with patch.object(ch.gateway, "enabled", return_value=False), self.assertRaises(
            PermissionDenied
        ):
            self.use(d, dict(text="unknown"))
        with patch.object(
            buyer, "discover", side_effect=TimeoutError
        ), self.assertRaises(TimeoutError):
            self.use(d, dict(text="unknown"))
        self.assertEqual(self.use(d, dict(text="unknown"))["result"], [])

    def test_shopping(self):
        d = self.ticket("SHOPPING_LIST")
        with self.assertRaises(PermissionDenied):
            self.use(d, dict(action="checkout"))
        self.assertTrue(
            self.use(d, dict(text="1 kg unknown", budget="150"))["result"]["clarify"]
        )
        self.assertEqual(m.Order.objects.count(), 1)

    def test_support_handoff(self):
        d = self.ticket("SUPPORT")
        self.assertEqual(
            self.use(d, dict(order=self.order.pk, text="missing"))["result"]["issue"],
            "missing",
        )
        self.assertFalse(m.SupportCase.objects.exists())

    def test_seller(self):
        user = self.claim.user
        fixture_role(user, "SELLER")
        profile = m.SellerProfile.objects.create(user=user)
        store = m.SellerStore.objects.create(
            seller=profile, market=self.market, name="Own"
        )
        self.r = request(user, "SELLER")
        self.c = seller.select(self.r, store.pk)
        context.preferences(user, "pwa", opt_in=True, values={"market": self.mid})
        self.assertIn("private", self.use(self.ticket("SELLER_BRIEFING"), {})["result"])

    def test_inventory_scope(self):
        actor = self.staff(self.reader)
        with self.assertRaises(PermissionDenied):
            ops.investigate(actor, self.mid, "management")
        grant = m.RoleGrant.objects.create(
            role="ADMIN_STAFF", scope="GLOBAL", source="APPROVED", user=self.reader
        )
        m.OperationalCapability.objects.create(grant=grant, code="CATALOG_READ")
        self.assertIn("review", ops.investigate(actor, self.mid, "management"))

    def test_extended_conflict(self):
        key = self.send("PRODUCT_SEARCH")
        self.send("SHOPPING_LIST", key, expected=400)
        with self.settings(MD12_SYNTHETIC=False):
            self.send("PRODUCT_SEARCH", expected=400)

    def test_suspension(self):
        d = self.ticket("PRODUCT_SEARCH")
        with self.settings(MD12_SUSPEND=("handoff",)), self.assertRaises(
            PermissionDenied
        ):
            self.use(d, dict(text="fixture"))
        with self.assertRaises(PermissionDenied):
            self.use(d | dict(token="0" * 64), dict(text="fixture"))

    def test_mock_shopping(self):
        cat = m.Category.objects.create(name="Synthetic market")
        item = m.CatalogProduct.objects.create(
            name="Test tomatoes",
            code="test-tomatoes",
            category=cat,
            unit="kg",
            active=True,
        )
        m.Product.objects.create(
            store=self.first.store,
            seller=self.first.seller,
            catalog=item,
            category=cat,
            unit="kg",
            price="10",
            available_qty=4,
            name=item.name,
        )
        result = self.use(self.ticket("PRODUCT_SEARCH"), dict(text=item.name))["result"]
        self.assertEqual(result[0]["offers"][0]["unit_price"], 10)
        result = self.use(
            self.ticket("SHOPPING_LIST"), dict(text="2 kg test tomatoes", budget="100")
        )["result"]
        self.assertEqual(result["subtotal"], 20)
        result = self.use(
            self.ticket("MARKET_PRICES"), dict(product=item.pk, source="field")
        )["result"]
        self.assertFalse(result["available"])

    def test_transaction_not_portable(self):
        args = dict(offer=self.first.pk, quantity="0.5")
        d = buyer.prepare(self.r, self.c, "add", args, uuid4())
        second = request(self.claim.user)
        self.assertEqual(ch.tasks(second, self.c)[0]["task"], d["task"])
        with self.assertRaises(PermissionDenied):
            buyer.confirm(second, self.c, d["task"], args, d["approval"])
        self.assertFalse(m.ShoppingCart.objects.filter(buyer=self.claim.user).exists())

    def test_staff_continuation(self):
        case = self.open()
        a = self.staff(self.reader)
        c = context.start(a.user, "personnel", {"market": self.mid})
        d = ch.issue(a, c, intent="SUPPORT_QUEUE")
        with self.assertRaises(PermissionDenied):
            self.use(d, {}, self.staff(self.peer))
        self.assertEqual(
            self.use(d, {}, self.staff(self.reader))["result"][0]["case"], case.pk
        )

    def test_archived(self):
        d = self.ticket("ORDER_STATUS")
        context.archive(self.r.user, "pwa", self.c)
        with self.assertRaises(PermissionDenied):
            self.use(d, dict(order=self.order.pk))

    def test_preferences(self):
        with self.assertRaises(PermissionDenied):
            ch.daily(self.r, self.c)
        r = self.staff(self.reader)
        c = context.start(r.user, "personnel", dict(market=self.mid))
        context.preferences(
            r.user, "personnel", opt_in=True, values={"market": self.mid}
        )
        self.assertIn("orders", ch.daily(r, c, desk="orders")["private"]["sections"])


@skipUnless(connection.vendor == "postgresql", "PostgreSQL only")
@override_settings(**(md10.MOCK_SETTINGS | LOCAL))
class Intelligence(md10.EditionMixin, TestCase):
    def test_reference(self):
        r = request(self.buyer)
        c = buyer.select(r, self.mid)
        self.assertFalse(ch.compare(r, c, self.catalog.pk)["available"])
        self.issue()
        context.preferences(self.buyer, "pwa", opt_in=True, values={"market": self.mid})
        self.assertTrue(ch.daily(r, c)["public"][0]["available"])
        self.assertTrue(
            ops.admin_reference(
                request(self.admin, "ADMIN_STAFF"), self.mid, self.catalog.pk
            )["current"]
        )
        md10.decide(self.publisher, self.mid, self.snap, "withdraw")
        self.assertFalse(ch.compare(r, c, self.catalog.pk)["available"])
