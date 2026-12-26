from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from unittest import skipUnless
from django.db import connection
from django.test import TestCase, override_settings
from django.core.exceptions import PermissionDenied
from core_app.lumi import buyer as b
from core_app.test_md12_tasks import LOCAL
from core_app.tests.test_md8_support_experience import F_CONFIG
from core_app.tests.test_cart_governance import fixtures
from core_app.models import CatalogProduct, Category, Order, Product, SupportCase, User

ADDRESS = dict(destination=None, address="Synthetic lane", landmark="", phone="123")


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**(F_CONFIG | LOCAL))
class Buyer(TestCase):
    def setUp(self):
        user, p = fixtures()
        self.p = p
        cat = Category.objects.create(name="Fixture veg")
        self.catalog = CatalogProduct.objects.create(
            category=cat,
            name="Fixture tomato",
            aliases="fixture toms",
            code="fixture-tom",
            unit="kg",
            active=True,
        )
        p.category = cat
        p.catalog = self.catalog
        p.save()
        self.client.force_login(user)
        self.r = SimpleNamespace(user=user, session=self.client.session)
        self.c = b.select(self.r, p.store.market_id)
        self.add = dict(offer=p.pk, quantity="1")

    def prepare(self, action="add", args=None):
        return b.prepare(self.r, self.c, action, args or self.add, uuid4())

    def confirm(self, d, args=None):
        return b.confirm(
            self.r,
            self.c,
            d["task"],
            args or self.add,
            d["approval"],
            d["preview"].get("quote"),
        )

    def checkout(self):
        self.confirm(self.prepare())
        return self.prepare("checkout", ADDRESS)

    def test_list(self):
        d = b.shopping(
            self.r,
            self.c,
            "I need two kilograms of fixture tomato and half a kilogram of fixture toms",
            "10",
        )
        self.assertEqual(d["subtotal"], Decimal("25.05"))
        self.assertFalse(d["affordable"])
        self.assertEqual(d["remaining"], 10 - d["total"])
        self.assertTrue(d["lines"][0]["alternative"])

    def test_units(self):
        for text in [
            "2 bags of fixture tomato",
            "fixture tomato",
            "1 kg of absent",
            "3 grams fixture tomato",
        ]:
            self.assertTrue(b.shopping(self.r, self.c, text)["clarify"])
        self.assertEqual(
            b.shopping(self.r, self.c, "500 g fixture tomato")["lines"][0]["quantity"],
            Decimal("0.5"),
        )

    def test_ambiguity(self):
        CatalogProduct.objects.create(
            category=self.catalog.category,
            name="Other",
            aliases="fixture toms",
            code="fixture-other",
            unit="kg",
            active=True,
        )
        self.assertTrue(b.shopping(self.r, self.c, "1 kg fixture toms")["clarify"])

    def test_discover(self):
        self.assertTrue(b.markets(self.r))
        self.assertEqual(
            b.discover(self.r, self.c, "fixture toms")[0]["offers"][0]["offer"],
            self.p.pk,
        )

    def test_cart(self):
        d = self.prepare()
        self.confirm(d)
        with self.assertRaises(PermissionDenied):
            self.confirm(d)
        args = self.add | dict(quantity="2")
        self.confirm(self.prepare("set", args), args)
        self.assertEqual(b.basket(self.r, self.c)["terms"]["subtotal"], "20.04")
        args = dict(offer=self.p.pk)
        self.confirm(self.prepare("remove", args), args)
        self.assertFalse(b.basket(self.r, self.c)["items"])

    def test_revision(self):
        d = self.prepare()
        self.confirm(self.prepare())
        with self.assertRaises(PermissionDenied):
            self.confirm(d)

    def test_stock(self):
        d = self.prepare()
        Product.objects.filter(pk=self.p.pk).update(available_qty=0)
        with self.assertRaises(ValueError):
            self.confirm(d)

    def test_price(self):
        d = self.checkout()
        Product.objects.filter(pk=self.p.pk).update(price=19)
        with self.assertRaises((ValueError, PermissionDenied)):
            self.confirm(d, ADDRESS)
        self.assertFalse(Order.objects.exists())

    def test_order(self):
        d = self.checkout()
        pk = self.confirm(d, ADDRESS)
        with self.assertRaises(PermissionDenied):
            self.confirm(d, ADDRESS)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(b.status(self.r, self.c, pk)["status"], "CREATED")
        self.assertTrue(b.reorder(self.r, self.c, pk)["draft"][0]["available"])
        self.assertFalse(b.basket(self.r, self.c)["items"])

    def test_cross_account(self):
        order = Order.objects.create(
            buyer=User.objects.create_user("foreign"), market=self.p.store.market
        )
        for f in (b.status, b.reorder):
            with self.assertRaises(PermissionDenied):
                f(self.r, self.c, order.pk)
        for issue in ("cancel", "missing"):
            with self.assertRaises(PermissionDenied):
                self.prepare("case", dict(order=order.pk, issue=issue))

    def test_support(self):
        pk = self.confirm(self.checkout(), ADDRESS)
        args = dict(order=pk, issue="damaged")
        case = self.confirm(self.prepare("case", args), args)
        self.assertEqual(SupportCase.objects.get(pk=case).owner, self.r.user)

    def test_suspend(self):
        d = self.prepare()
        with self.settings(MD12_SUSPEND=("buyer.add",)), self.assertRaises(
            PermissionDenied
        ):
            self.confirm(d)

    def test_budget_text(self):
        d = b.shopping(self.r, self.c, "GH₵150, buy 1 kg fixture toms")
        self.assertEqual(d["budget"], 150)
        self.assertTrue(d["affordable"])

    def test_expired_quote(self):
        from unittest.mock import patch
        from datetime import timedelta
        from django.utils import timezone

        with patch("core_app.quotations.QUOTE_SECONDS", 1):
            d = self.checkout()
        with patch.object(
            timezone, "now", return_value=timezone.now() + timedelta(seconds=2)
        ), self.assertRaises(PermissionDenied):
            self.confirm(d, ADDRESS)

    def test_remaining_stock_changed(self):
        d = self.checkout()
        Product.objects.filter(pk=self.p.pk).update(available_qty=3)
        with self.assertRaises(PermissionDenied):
            self.confirm(d, ADDRESS)

    def test_cancel_request(self):
        pk = self.confirm(self.checkout(), ADDRESS)
        args = dict(order=pk, issue="cancel")
        self.confirm(self.prepare("case", args), args)
        self.assertEqual(Order.objects.get(pk=pk).status, "CREATED")

    def test_session_revoked(self):
        d = self.prepare()
        from django.contrib.sessions.models import Session

        Session.objects.filter(pk=self.r.session.session_key).delete()
        with self.assertRaises(PermissionDenied):
            self.confirm(d)

    def test_confirmation_payload(self):
        d = self.checkout()
        with self.assertRaises(PermissionDenied):
            self.confirm(d, ADDRESS | dict(address="Changed"))

    def test_discard(self):
        d = self.prepare()
        self.assertEqual(b.discard(self.r, self.c, d["task"]), "cancelled")
        with self.assertRaises(PermissionDenied):
            self.confirm(d)

    def test_unavailable_removal(self):
        self.confirm(self.prepare())
        Product.objects.filter(pk=self.p.pk).update(active=False)
        self.assertEqual(b.basket(self.r, self.c)["unavailable"], [str(self.p.pk)])
        args = dict(offer=self.p.pk)
        self.confirm(self.prepare("remove", args), args)

    def test_reorder_change(self):
        pk = self.confirm(self.checkout(), ADDRESS)
        Product.objects.filter(pk=self.p.pk).update(price=20)
        self.assertTrue(b.reorder(self.r, self.c, pk)["draft"][0]["changed"])
        Product.objects.filter(pk=self.p.pk).update(active=False)
        self.assertFalse(b.reorder(self.r, self.c, pk)["draft"][0]["available"])

    def test_other_market(self):
        from core_app.models import Market

        other = Market.objects.create(name="Second", country_ref_id="GH")
        c = b.select(self.r, other.pk)
        self.assertFalse(b.discover(self.r, c, "fixture toms")[0]["offers"])
        with self.assertRaises(PermissionDenied):
            b.prepare(self.r, c, "add", self.add, uuid4())
