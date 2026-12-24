"""Order discovery diagnostics use synthetic data and never repair history."""
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from core_app.tests.order_fixtures import synthetic_order_drift
from django.core.management import CommandError, call_command
from django.test import TestCase

from core_app.models import CatalogProduct, Category, Market, Order, OrderItem, OrderTrackingEvent, Product, SellerProfile, SellerStore
from core_app.ordering import cart_lines, issue_quote, place_order, cancel_locked_order
from core_app.tests.role_fixtures import fixture_role


class OrderIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer = User.objects.create_user("order-audit-buyer")
        fixture_role(cls.buyer, "BUYER")
        vendor = User.objects.create_user("order-audit-seller")
        fixture_role(vendor, "SELLER")
        cls.seller = SellerProfile.objects.create(user=vendor)
        cls.market = Market.objects.create(name="Synthetic market", city="Accra", region="Greater Accra", country_ref_id="GH")
        store = SellerStore.objects.create(name="Synthetic store", seller=cls.seller, market=cls.market)
        category = Category.objects.create(name="Synthetic produce")
        catalog = CatalogProduct.objects.create(code="audit-tomato", name="Tomato", unit="kg", category=category, active=True)
        cls.product = Product.objects.create(seller=cls.seller, store=store, catalog=catalog, category=category,
            name="Tomato", unit="kg", price=Decimal("10.02"), available_qty=Decimal("4.125"))

    def order(self):
        cart = {str(self.product.pk): "0.75"}
        items, _, _, total = cart_lines(cart)
        return place_order(self.buyer, cart, issue_quote(self.buyer, items, total), "Synthetic private address", "", "123")[0]

    def report(self, fail=False):
        out = StringIO()
        if fail:
            with self.assertRaises(CommandError):
                call_command("check_order_integrity", stdout=out)
        else:
            call_command("check_order_integrity", stdout=out)
        result = out.getvalue()
        self.assertNotIn("order-audit-buyer", result)
        self.assertNotIn("Synthetic private address", result)
        return result

    def test_actual_checkout_and_cancel_are_consistent(self):
        order = self.order()
        self.assertIn("Quoted orders: 1; quoted lines: 1", self.report())
        cancel_locked_order(order, actor=self.buyer)
        self.assertIn("cancelled quoted lines retaining reservation: 0", self.report())
        self.assertEqual(order.items.get().reserved_qty, Decimal("0"))
        self.assertEqual(OrderTrackingEvent.objects.filter(order=order).count(), 2)

    def test_historical_and_tracking_findings_are_not_repaired(self):
        order = self.order()
        legacy = Order.objects.create(buyer=self.buyer, status="CREATED", total=1)
        with synthetic_order_drift("order"):
            Order.objects.filter(pk=order.pk).update(status="DISPUTED")
        report = self.report(fail=True)
        self.assertIn("historical orders without checkout key: 1", report)
        self.assertIn("quoted orders with latest event differing from status: 1", report)
        OrderTrackingEvent.objects.filter(order=order).delete()
        report = self.report(fail=True)
        self.assertIn("quoted orders without creation event: 1", report)
        self.assertIn("quoted orders without tracking events: 1", report)
        legacy.refresh_from_db()
        self.assertEqual(legacy.total, Decimal("1"))
        self.assertFalse(order.tracking_events.exists())

    def test_duplicate_lines_and_cancelled_reservation_are_blocking(self):
        order = self.order()
        line = order.items.get()
        OrderItem.objects.create(order=order, product=self.product, seller=self.seller,
            seller_order=line.seller_order, store_id_snapshot=line.store_id_snapshot, store_name_snapshot=line.store_name_snapshot,
            product_name_snapshot=line.product_name_snapshot, qty_requested=line.qty_requested, unit_snapshot=line.unit_snapshot, unit_price=line.unit_price,
            line_total=line.line_total)
        with synthetic_order_drift("order"):
            Order.objects.filter(pk=order.pk).update(status="CANCELLED")
        report = self.report(fail=True)
        self.assertIn("duplicate quoted offer groups: 1", report)
        self.assertIn("cancelled quoted lines retaining reservation: 1", report)
        self.assertEqual(order.items.count(), 2)
        line.refresh_from_db()
        self.assertEqual(line.reserved_qty, Decimal("0.75"))

    def test_empty_keyed_order_and_invalid_states_are_blocking(self):
        order = self.order()
        OrderItem.objects.filter(order=order).update(seller_stage="UNKNOWN")
        self.assertIn("unknown quoted seller stages: 1", self.report(fail=True))
        from uuid import uuid4
        Order.objects.create(buyer=self.buyer, checkout_key=uuid4(), status="UNKNOWN")
        report = self.report(fail=True)
        self.assertIn("quoted orders without lines: 1", report)
        self.assertIn("quoted orders without market: 1", report)
        self.assertIn("unknown quoted order statuses: 1", report)
