"""MD4.B: session authority, decimal limits, stale edits and real PostgreSQL contention."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from core_app.models import Country, Currency, Market, Order, Product, SellerProfile, SellerStore, ShoppingCart, StockMovement

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def fixtures():
    currency, _ = Currency.objects.get_or_create(code="GHS", defaults={"minor_units": 2})
    Country.objects.get_or_create(code="GH", defaults={"name": "Ghana", "currency": currency, "timezone": "Africa/Accra"})
    buyer = User.objects.create_user("cart-governance-buyer")
    seller = SellerProfile.objects.create(user=User.objects.create_user("cart-governance-seller"))
    market = Market.objects.create(name="Cart market", city="Accra", region="Greater Accra", country_ref_id="GH")
    store = SellerStore.objects.create(seller=seller, market=market, name="Cart store")
    product = Product.objects.create(seller=seller, store=store, name="Synthetic produce",
        unit="kg", price=Decimal("10.02"), available_qty=Decimal("4.125"))
    return buyer, product


class CartGovernanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.product = fixtures()

    def setUp(self):
        self.client.force_login(self.buyer)
        self.add = reverse("add_to_cart", args=[self.product.pk])
        self.update = reverse("update_cart", args=[self.product.pk])
        self.remove = reverse("remove_from_cart", args=[self.product.pk])
        self.clear = reverse("clear_cart")

    def seed(self, raw):
        session = self.client.session
        session["cart"] = raw
        session.save()

    def row(self):
        return ShoppingCart.objects.get(session_id=self.client.session.session_key)

    def test_authoritative_cart_and_stale_absolute_actions(self):
        self.seed({str(self.product.pk): 1})
        page = self.client.get(reverse("buyer_cart"))
        self.assertEqual(page.context["cart_revision"], 0)
        self.assertFalse(ShoppingCart.objects.exists())
        result = self.client.post(self.update, {"cart_revision": "0", "qty": "0.75"}, **AJAX)
        self.assertEqual(result.json()["cart_revision"], 1)
        for url, fields in ((self.update, {"qty": "0.25"}), (self.remove, {}), (self.clear, {})):
            response = self.client.post(url, {"cart_revision": "0", **fields}, **AJAX)
            self.assertEqual(response.status_code, 409)
            self.assertIn("22.52", response.json()["html"])
        self.seed({str(self.product.pk): "4"})
        self.assertEqual(self.client.get(reverse("buyer_cart")).context["total"], Decimal("22.52"))
        self.assertEqual(self.row().items, {str(self.product.pk): "0.75"})

    def test_bounded_legacy_cart_and_explicit_reset(self):
        self.seed({str(i): "1" for i in range(1, 102)})
        page = self.client.get(reverse("buyer_cart"))
        self.assertTrue(page.context["malformed"])
        self.assertFalse(page.context["can_checkout"])
        self.assertContains(page, "Clear cart")
        self.assertEqual(self.client.post(self.add, {"qty": "0.25"}, **AJAX).status_code, 400)
        self.assertEqual(self.client.post(self.clear, {"cart_revision": "0"}, **AJAX).json()["cart_revision"], 1)
        self.assertEqual(self.row().items, {})
        self.assertFalse(self.row().needs_reset)

    def test_cart_count_limit_allows_existing_offer_add(self):
        initial = {str(self.product.pk): "0.25"}
        initial.update({str(10000+i): "1" for i in range(99)})
        self.seed(initial)
        other = Product.objects.create(seller=self.product.seller, store=self.product.store, name="Other", unit="kg", price=2, available_qty=2)
        self.assertEqual(self.client.post(reverse("add_to_cart", args=[other.pk]), {"qty": "0.25"}, **AJAX).status_code, 400)
        response = self.client.post(self.add, {"qty": "0.25"}, **AJAX)
        self.assertEqual(response.json()["cart_count"], 100)
        self.assertEqual(self.row().items[str(self.product.pk)], "0.5")

    def test_invalid_quantities_and_noop_revision(self):
        for value in ("1e-1", "0.2500", "0", "-1", "NaN", "9"*200, "0.26"):
            self.assertEqual(self.client.post(self.add, {"qty": value}, **AJAX).status_code, 400)
        self.assertFalse(ShoppingCart.objects.exists())
        self.client.post(self.add, {"qty": "0.25"}, **AJAX)
        response = self.client.post(self.update, {"qty": "0.250", "cart_revision": 1}, **AJAX)
        self.assertEqual(response.json()["cart_revision"], 1)
        self.assertEqual(self.row().items[str(self.product.pk)], "0.25")
        self.assertEqual(StockMovement.objects.count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_qty, Decimal("4.125"))

    def test_checkout_revision_and_replay_does_not_clear_new_cart(self):
        self.client.post(self.add, {"qty": "0.25"})
        url = reverse("buyer_checkout")
        first = self.client.get(url).context["quote"]
        self.client.post(self.update, {"qty": "0.50", "cart_revision": 1})
        self.client.post(self.update, {"qty": "0.25", "cart_revision": 2})
        data = {"quote": first, "delivery_address": "Synthetic", "delivery_phone": "123"}
        response = self.client.post(url, data)
        self.assertContains(response, "Your cart changed")
        self.assertFalse(Order.objects.exists())
        data["quote"] = response.context["quote"]
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.row().items, {})
        self.assertEqual(self.row().revision, 4)
        self.client.post(self.add, {"qty": "0.5"})
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(self.row().items[str(self.product.pk)], "0.5")
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_cart_clear_failure_rolls_back_order_and_stock(self):
        self.client.post(self.add, {"qty": "0.25"})
        url = reverse("buyer_checkout")
        quote = self.client.get(url).context["quote"]
        with patch("buyers_app.views.write_cart", side_effect=RuntimeError("synthetic cart write failure")):
            with self.assertRaisesMessage(RuntimeError, "synthetic cart write failure"):
                self.client.post(url, {"quote": quote, "delivery_address": "Synthetic", "delivery_phone": "123"})
        self.assertFalse(Order.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_qty, Decimal("4.125"))
        self.assertEqual(self.row().items[str(self.product.pk)], "0.25")

    def test_isolated_sessions_and_logout_cleanup(self):
        self.client.post(self.add, {"qty": "0.25"})
        another = Client()
        another.force_login(self.buyer)
        self.assertEqual(another.get(reverse("buyer_cart")).context["cart_size"], 0)
        another.post(self.add, {"qty": "0.75"})
        self.assertEqual(self.row().items[str(self.product.pk)], "0.25")
        self.client.logout()
        self.assertEqual(ShoppingCart.objects.count(), 1)
        self.assertEqual(another.get(reverse("buyer_cart")).context["cart_size"], 1)

    def test_recovery_for_invalid_value_keeps_other_valid_items(self):
        self.seed({str(self.product.pk): ["bad"]})
        page = self.client.get(reverse("buyer_cart"))
        self.assertFalse(page.context["can_checkout"])
        self.assertEqual(page.context["unavailable"][0]["recovery_quantity"], "0.25")
        self.client.post(self.update, {"cart_revision": 0, "qty": "0.25"})
        self.assertEqual(self.row().items[str(self.product.pk)], "0.25")


class CartConcurrencyTests(TransactionTestCase):
    def test_same_session_concurrent_adds_and_stale_edits(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row lock qualification")
        buyer, product = fixtures()
        client = Client()
        client.force_login(buyer)
        key = client.session.session_key

        def race(url, payloads):
            barrier = Barrier(2)
            def run(payload):
                try:
                    other = Client()
                    other.cookies[settings.SESSION_COOKIE_NAME] = key
                    barrier.wait(timeout=10)
                    return other.post(url, payload, **AJAX).status_code
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(run, payload) for payload in payloads]
                return sorted(future.result(timeout=20) for future in futures)

        self.assertEqual(race(reverse("add_to_cart", args=[product.pk]), [{"qty": "0.25"}, {"qty": "0.5"}]), [200, 200])
        row = ShoppingCart.objects.get(session_id=key)
        self.assertEqual((row.items[str(product.pk)], row.revision), ("0.75", 2))
        self.assertEqual(race(reverse("update_cart", args=[product.pk]), [
            {"qty": "1", "cart_revision": 2}, {"qty": "1.25", "cart_revision": 2}]), [200, 409])
        row.refresh_from_db()
        self.assertIn(row.items[str(product.pk)], ("1", "1.25"))
        self.assertEqual(row.revision, 3)
        self.assertFalse(StockMovement.objects.exists())
