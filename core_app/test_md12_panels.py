from uuid import uuid4
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.db import connection
from unittest import skipUnless
from core_app import test_md12_operations as ops, test_md12_personnel as workers
from core_app.tests.test_cart_governance import fixtures
from core_app.tests.test_seller_orders import multi_fixture
from core_app.grants import WORKSPACE_SESSION_KEY
from core_app.models import Category, CatalogProduct
from core_app.communications import lumi as inbound


def product_fixture():
    user, p = fixtures()
    p.category = Category.objects.create(name="Vegetables")
    p.catalog = CatalogProduct.objects.create(
        name="Tomato", category=p.category, code="tomato", unit="kg", active=True
    )
    p.save()
    return user, p


def login(client, user, role):
    ops.login(client, user)
    session = client.session
    session[WORKSPACE_SESSION_KEY] = role
    session.save()


@skipUnless(connection.vendor == "postgresql", "Synthetic local workspace")
@override_settings(**ops.MOCK)
class Panels(TestCase):
    def start(self, user, role, location):
        login(self.client, user, role)
        self.url = reverse("lumi_workspace")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.guard = response.context["guard"]
        self.chat = ""
        res = self.send("open", location=location, parked="yes")
        self.chat = res.context["chat"]
        return res

    def send(self, action, negative=False, **values):
        res = self.client.post(
            self.url,
            dict(guard=self.guard, chat=self.chat, action="panel." + action, **values),
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(bool(res.context["panel"].get("error")), negative, action)
        return res

    def test_cart(self):
        user, p = product_fixture()
        self.start(user, "BUYER", p.store.market_id)
        self.assertContains(
            self.send("plan", list="1 kg tomato", budget="50"), "Review addition"
        )
        self.assertContains(self.send("tasks"), "Resume draft")
        self.assertContains(self.send("resume"), "Review addition")
        proof = self.send("add", choice=p.pk, amount="1").context["panel"]["proof"]
        self.send("approve", True, proof=proof + "x")
        self.send("approve", proof=proof)
        self.send("approve", True, proof=proof)
        self.assertContains(self.send("desk"), "Review removal")
        proof = self.send("remove", choice=p.pk).context["panel"]["proof"]
        self.send("reject", proof=proof)
        self.send("approve", True, proof=proof)
        self.assertContains(self.send("tasks"), "cancelled")

    def test_seller(self):
        _, p, _, _ = multi_fixture()
        self.start(p.seller.user, "SELLER", p.store_id)
        self.assertContains(self.send("detail", choice=p.pk), "Review price change")
        self.send("add", True, choice=p.pk, amount="1")
        proof = self.send(
            "price", choice=p.pk, unit="kg", before="10.02", after="14"
        ).context["panel"]["proof"]
        self.send("approve", proof=proof)
        p.refresh_from_db()
        self.assertEqual(p.price, 14)

    def test_handoff(self):
        claim, p, market, order = ops.md8.fixture()
        key = uuid4()
        inbound.record(key, claim.pk, "ORDER_STATUS", timezone.now(), "a" * 64)
        self.start(claim.user, "BUYER", market.pk)
        transfer = self.send("connect", event=key).context["panel"]["transfer"]
        values = dict(transfer=key, secret=transfer["token"], wa_order=order.pk)
        self.assertContains(self.send("continue", **values), order.status)
        self.send("continue", True, **values)

    def test_withdraw_handoff(self):
        claim, p, market, order = ops.md8.fixture()
        key = uuid4()
        inbound.record(key, claim.pk, "ORDER_STATUS", timezone.now(), "a" * 64)
        self.start(claim.user, "BUYER", market.pk)
        transfer = self.send("connect", event=key).context["panel"]["transfer"]
        values = dict(transfer=key, secret=transfer["token"])
        self.send("withdraw", **values)
        self.send("continue", True, wa_order=order.pk, **values)
        self.assertContains(self.send("tasks"), "cancelled")

    def test_support(self):
        claim, p, market, order = ops.md8.fixture()
        actor = ops.md8.staff("desk", market, "CASE_READ", "CASE_DECIDE")
        case = ops.support.open_case(
            claim.user, order.pk, "QUALITY", "Missing item", uuid4()
        )[0]
        self.assertContains(
            self.start(actor, "ADMIN_STAFF", market.pk), "Review assignment"
        )
        proof = self.send("TAKE", choice=case.pk).context["panel"]["proof"]
        self.send("approve", proof=proof)
        self.send("approve", True, proof=proof)

    @override_settings(MD9_PAYMENT=ops.PaymentConfig("test"))
    def test_pick(self):
        _, actor, _, _, _, order, task, *_ = workers.exc.setup()
        self.start(actor, "ERRAND", order.market_id)
        self.assertContains(
            self.send("pick", choice=task.assignments.get().pk), "Procurement checklist"
        )
