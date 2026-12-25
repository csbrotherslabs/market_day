"""Integrated MD3 acceptance with synthetic commercial records only."""
from decimal import Decimal as D
from io import StringIO
from django.contrib.auth.models import User
from core_app.tests.order_fixtures import synthetic_order_drift
from django.core.management import call_command, CommandError
from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from core_app.models import CatalogProduct, Category, Market, Order, OrderItem, Product, SellerProfile, SellerStore
from core_app.tests.role_fixtures import fixture_role
from core_app.services import set_seller_offer_prices
from core_app.ordering import cart_lines, issue_quote, place_order, cancel_locked_order


class MD3QualificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vendor = User.objects.create_user("qualification-seller")
        fixture_role(cls.vendor, "SELLER")
        cls.buyer = User.objects.create_user("qualification-buyer")
        cls.seller = SellerProfile.objects.create(user=cls.vendor)
        cls.market = Market.objects.create(name="Qualification market", city="Accra", region="Greater Accra", country_ref_id="GH")
        cls.store = SellerStore.objects.create(name="Qualification store", seller=cls.seller, market=cls.market)
        cls.category = Category.objects.create(name="Qualification produce")
        cls.catalog = CatalogProduct.objects.create(code="qualification-tomato", name="Qualification tomato", aliases="Ntoma", unit="kg", category=cls.category, active=True)

    def offer(self):
        self.client.force_login(self.vendor)
        response = self.client.post(reverse("add_product"), {"store":self.store.pk,"catalog":self.catalog.pk,
            "price":"12.50","discount_price":"10.02","available_qty":"4.125"})
        self.assertEqual(response.status_code, 302)
        return Product.objects.get(seller=self.seller)

    def report(self, *, fail=False, **kwargs):
        out = StringIO()
        if fail:
            with self.assertRaises(CommandError):
                call_command("check_marketplace_readiness", stdout=out, **kwargs)
        else:
            call_command("check_marketplace_readiness", stdout=out, **kwargs)
        self.assertNotIn("qualification-seller", out.getvalue())
        return out.getvalue()

    def test_end_to_end_discount_checkout_snapshot_and_release(self):
        product = self.offer()
        self.client.force_login(self.buyer)
        compare = self.client.get(reverse("compare_products", args=[self.catalog.pk]))
        self.assertEqual(compare.context["comparison"]["lowest"], D("10.02"))
        cart = {str(product.pk): "0.75"}
        items, _, _, total = cart_lines(cart)
        token = issue_quote(self.buyer, items, total)
        order, created = place_order(self.buyer, cart, token, "Synthetic private address", "", "123")
        self.assertTrue(created)
        set_seller_offer_prices(self.vendor, product.pk, "15", "11", expected_revision=0)
        replay, created = place_order(self.buyer, cart, token, "Other address", "", "456")
        self.assertFalse(created)
        self.assertEqual(replay.pk, order.pk)
        product.refresh_from_db()
        self.assertEqual(product.available_qty, D("3.375"))
        cancel_locked_order(order, actor=self.vendor)
        cancel_locked_order(order, actor=self.vendor)
        line = order.items.get()
        product.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((line.qty_requested, line.unit_price, line.line_total, order.total, product.available_qty),
                         (D("0.75"), D("10.02"), D("7.52"), D("22.52"), D("4.125")))
        output = self.report()
        self.assertIn("Price observations: 2", output)
        self.assertIn("Stock movements: 3", output)
        self.assertIn("Quoted orders checked: 1; quoted lines checked: 1; order total inconsistencies: 0; line snapshot inconsistencies: 0", output)
        self.assertNotIn("Synthetic private address", output)

    def test_snapshot_drift_detected_without_legacy_rewrite(self):
        product = self.offer()
        cart = {str(product.pk): "0.25"}
        items, _, _, total = cart_lines(cart)
        order, _ = place_order(self.buyer, cart, issue_quote(self.buyer, items, total), "Address", "", "123")
        legacy = Order.objects.create(buyer=self.buyer, subtotal="30", total="1")
        with synthetic_order_drift("line"):
            OrderItem.objects.filter(order=order).update(line_total=D("1"))
        output = self.report(fail=True)
        self.assertIn("order total inconsistencies: 1; line snapshot inconsistencies: 1", output)
        self.assertIn("historical orders without checkout key (not certified): 1", output)
        legacy.refresh_from_db()
        self.assertEqual(legacy.total, D("1"))
        self.assertEqual(order.items.get().line_total, D("1"))

    def test_complete_image_gate_does_not_approve_assets(self):
        self.offer()
        self.assertIn("active unapproved: 1", self.report(fail=True, require_complete_images=True))
        self.catalog.refresh_from_db()
        self.assertFalse(self.catalog.image_approved)

    def test_postgresql_trigger_gate_detects_disabled_protection(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigger qualification")
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_offerpriceevent DISABLE TRIGGER md3_price_event_immutable")
            self.assertIn("enabled: 1/2", self.report(fail=True, require_postgresql=True))
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_offerpriceevent ENABLE TRIGGER md3_price_event_immutable")
        self.assertIn("enabled: 2/2", self.report(require_postgresql=True))

    def test_paginated_discovery_stays_bounded_on_larger_synthetic_inventory(self):
        Product.objects.bulk_create([Product(seller=self.seller, store=self.store, catalog=self.catalog,
            category=self.category, name=f"Qualification tomato {i}", unit="kg", price=D("10"), available_qty=D("1"))
            for i in range(480)])
        self.client.logout()
        for route in (reverse("product_collection", args=["all"]), reverse("compare_products", args=[self.catalog.pk])):
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(route, {"q":"Qualification tomato", "page":2})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["result_count"], 480)
            self.assertEqual(len(response.context["products"]), 24)
            self.assertLessEqual(len(queries), 6)
            self.assertLessEqual(len(response.content), 100*1024)
