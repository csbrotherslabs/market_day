from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal
from django.contrib.auth.models import User
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from core_app.measurements import comparable_price, inventory_quantity, measurement
from core_app.models import CatalogProduct, Category, Market, Order, OrderItem, Product, Profile, QAProfile, SellerProfile, SellerStore
from core_app.ordering import cart_lines, issue_quote, place_order, cancel_locked_order, seller_transition

D = Decimal


class FractionalOrderTests(TestCase):
    def actor(self, username, role):
        user = User.objects.create_user(username=username)
        fixture_role(user, role)
        return User.objects.get(pk=user.pk)

    def setUp(self):
        self.buyer = self.actor("buyer", "BUYER")
        self.vendor = self.actor("vendor", "SELLER")
        self.market = Market.objects.create(name="Market", city="Accra", region="Greater Accra", country="Ghana")
        self.seller = SellerProfile.objects.create(user=self.vendor, market=self.market)
        self.store = SellerStore.objects.create(name="Store", seller=self.seller, market=self.market)
        category = Category.objects.create(name="Vegetables")
        self.catalog = CatalogProduct.objects.create(code="tomatoes", name="Tomatoes", unit="kg", category=category, active=True)
        self.product = Product.objects.create(catalog=self.catalog, category=category, seller=self.seller, store=self.store,
            name="Tomatoes", unit="kg", available_qty=D("1.125"), price=D("12.00"), discount_price=D("10.02"))
        self.client.force_login(self.buyer)

    def cart(self, qty="0.25"):
        return {str(self.product.pk): qty}

    def quote(self, cart):
        items, _, _, total = cart_lines(cart)
        return issue_quote(self.buyer, items, total)

    def order(self, qty="0.25"):
        cart = self.cart(qty)
        return place_order(self.buyer, cart, self.quote(cart), "Address", "", "123")[0]

    def test_measurement_rules_and_comparison(self):
        self.assertEqual(measurement("kg", "plantain").minimum, D("0.5"))
        self.assertEqual(measurement("kg", "rice").increment, D("0.5"))
        self.assertEqual(measurement("kg", "tomatoes").increment, D("0.25"))
        self.assertEqual(comparable_price(self.product), ((self.catalog.pk, "kg"), D("10.02")))
        self.assertEqual(inventory_quantity("1.125", measurement("kg")), D("1.125"))
        self.product.catalog = None
        self.assertIsNone(comparable_price(self.product))

    def test_fractional_cart_and_checkout_replay(self):
        add = reverse("add_to_cart", args=[self.product.pk])
        self.assertEqual(self.client.get(add).status_code, 405)
        response = self.client.post(add, {"qty": "0.25"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.json()["product_qty"], "0.25")
        self.assertEqual(self.client.session["cart"], self.cart())
        page = self.client.get(reverse("buyer_cart"))
        self.assertContains(page, "10.02")
        self.assertEqual(page.context["total"], D("17.51"))
        self.client.post(reverse("update_cart", args=[self.product.pk]), {"qty": "0.75", "cart_revision": page.context["cart_revision"]})
        self.assertEqual(self.client.session["cart"], self.cart("0.75"))
        response = self.client.get(reverse("buyer_checkout"))
        quote = response.context["quote"]
        data = {"quote": quote, "delivery_address": "Address", "delivery_phone": "123"}
        self.client.post(reverse("buyer_checkout"), data)
        self.client.post(reverse("buyer_checkout"), data)
        order = Order.objects.get()
        item = order.items.get()
        self.assertEqual((item.qty_requested, item.unit_snapshot, item.line_total, order.total),
                         (D("0.75"), "kg", D("7.52"), D("22.52")))
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_qty, D("0.375"))
        self.assertEqual(self.client.session["cart"], {})

    def test_invalid_cart_and_legacy_integer_session(self):
        add = reverse("add_to_cart", args=[self.product.pk])
        for value in ["0.26", "NaN", "-1", "1.25", "0", "Infinity"]:
            response = self.client.post(add, {"qty": value}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            self.assertEqual(response.status_code, 400, value)
        session = self.client.session
        session["cart"] = self.cart(1)
        session.save()
        self.assertEqual(self.client.get(reverse("buyer_cart")).context["subtotal"], D("10.02"))
        self.assertEqual(self.client.get(reverse("remove_from_cart", args=[self.product.pk])).status_code, 405)

    def test_quote_change_and_oversell_do_not_create_orders(self):
        cart = self.cart("1")
        quote = self.quote(cart)
        Product.objects.filter(pk=self.product.pk).update(discount_price=D("9"))
        with self.assertRaises(ValueError):
            place_order(self.buyer, cart, quote, "Address", "", "123")
        quote = self.quote(cart)
        Product.objects.filter(pk=self.product.pk).update(available_qty=D("0.25"))
        with self.assertRaises(ValueError):
            place_order(self.buyer, cart, quote, "Address", "", "123")
        self.assertFalse(Order.objects.exists())

    def test_cancellation_releases_exactly_once_and_historical_is_untouched(self):
        order = self.order()
        with transaction.atomic():
            cancel_locked_order(Order.objects.select_for_update().get(pk=order.pk))
            cancel_locked_order(Order.objects.select_for_update().get(pk=order.pk))
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_qty, D("1.125"))
        old = Order.objects.create(buyer=self.buyer, subtotal=D("6"), total=D("21"))
        item = OrderItem.objects.create(order=old, product=self.product, seller=self.seller, qty_requested=1, unit_price=D("6"), line_total=D("6"))
        with transaction.atomic():
            cancel_locked_order(Order.objects.select_for_update().get(pk=old.pk))
        item.refresh_from_db()
        old.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((item.unit_snapshot, item.line_total, old.total, self.product.available_qty), ("", D("6"), D("21"), D("1.125")))

    def test_qa_partial_preserves_quote_and_reservation(self):
        order = self.order("0.75")
        with transaction.atomic():
            seller_transition(order, self.seller, "confirm")
            seller_transition(order, self.seller, "qa_pending")
        qa = self.actor("qa", "QA")
        QAProfile.objects.create(user=qa, region=self.market.region)
        self.client.force_login(qa)
        item = order.items.get()
        url = reverse("qa_order_review", args=[order.pk])
        self.assertContains(self.client.get(url), "Approved Tomatoes")
        self.client.post(url, {"result": "APPROVED", f"approved_{item.pk}": "0.5", f"condition_{item.pk}": "PASS"})
        item.refresh_from_db()
        self.assertIsNone(item.qty_approved)
        self.client.post(url, {"result": "PARTIAL", f"approved_{item.pk}": "0.625", f"condition_{item.pk}": "PASS", "notes": "Short quantity"})
        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual((order.status, item.qty_approved, order.total, item.reserved_qty),
                         ("QA_PARTIAL", D("0.625"), D("22.52"), D("0.75")))
        with self.assertRaises(ValueError), transaction.atomic():
            cancel_locked_order(Order.objects.select_for_update().get(pk=order.pk))

    def test_seller_fractional_inventory_and_pricing(self):
        self.client.force_login(self.vendor)
        response = self.client.post(reverse("add_product"), {"store": self.store.pk,
            "catalog": self.catalog.pk, "price": "27.50", "available_qty": "2.125"})
        self.assertEqual(response.status_code, 302)
        new = Product.objects.exclude(pk=self.product.pk).get()
        self.assertEqual((new.price, new.available_qty, new.unit), (D("27.50"), D("2.125"), "kg"))
        self.client.post(reverse("edit_product", args=[new.pk]), {"store": self.store.pk,
            "price": "29.99", "available_qty": "1.125", "price_revision": "0", "stock_revision": "0", "stock_before": "2.125", "active": "on"})
        new.refresh_from_db()
        self.assertEqual((new.available_qty, new.price), (D("1.125"), D("29.99")))

    def test_single_market_checkout_and_multi_seller_readiness(self):
        other_vendor = self.actor("vendor2", "SELLER")
        other_seller = SellerProfile.objects.create(user=other_vendor, market=self.market)
        store = SellerStore.objects.create(name="Other store", seller=other_seller, market=self.market)
        other = Product.objects.create(catalog=self.catalog, category=self.catalog.category, seller=other_seller, store=store,
            name="Tomatoes", unit="kg", price=D("11"), available_qty=D("2"))
        cart = {**self.cart(), str(other.pk): "0.5"}
        order, _ = place_order(self.buyer, cart, self.quote(cart), "Address", "", "123")
        with transaction.atomic():
            with self.assertRaises(ValueError):
                seller_transition(order, self.seller, "cancel")
            seller_transition(order, self.seller, "confirm")
            seller_transition(order, self.seller, "qa_pending")
            self.assertEqual(order.status, "CREATED")
            seller_transition(order, other_seller, "confirm")
            self.assertEqual(order.status, "SELLER_CONFIRMED")
            seller_transition(order, other_seller, "qa_pending")
            self.assertEqual(order.status, "QA_PENDING")
        market2 = Market.objects.create(name="Other market", city="Tema", region="Greater Accra", country="Ghana")
        store.market = market2
        store.save(update_fields=["market"])
        with self.assertRaises(ValueError):
            place_order(self.buyer, cart, self.quote(cart), "Address", "", "123")

    def test_seller_cannot_overwrite_stock_from_stale_form(self):
        self.order("0.25")
        self.client.force_login(self.vendor)
        self.client.post(reverse("edit_product", args=[self.product.pk]), {
            "store": self.store.pk, "price": "15", "available_qty": "2.125",
            "price_revision": "0", "stock_revision": "0", "stock_before": "1.125", "active": "on"})
        self.product.refresh_from_db()
        self.assertEqual((self.product.available_qty, self.product.price), (D("0.875"), D("12")))


from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections
from django.test import TransactionTestCase, skipUnlessDBFeature


class ReservationConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_two_buyers_competing_for_last_fraction(self):
        market = Market.objects.create(name="Market", city="Accra", region="Greater Accra", country="GH")
        seller = SellerProfile.objects.create(user=User.objects.create_user(username="race-seller"), market=market)
        store = SellerStore.objects.create(name="Store", seller=seller, market=market)
        product = Product.objects.create(seller=seller, store=store, name="Tomatoes", unit="kg",
            price=D("12"), available_qty=D("0.25"))
        buyers = [User.objects.create_user(username=f"race-buyer-{i}") for i in range(2)]
        cart = {str(product.pk): "0.25"}
        items, _, _, total = cart_lines(cart)
        tokens = [issue_quote(buyer, items, total) for buyer in buyers]
        barrier = Barrier(2)

        def attempt(index):
            close_old_connections()
            try:
                buyer = User.objects.get(pk=buyers[index].pk)
                barrier.wait(timeout=10)
                try:
                    place_order(buyer, cart, tokens[index], "Address", "", "123")
                    return True
                except ValueError:
                    return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, range(2)))
        self.assertEqual(sorted(results), [False, True])
        product.refresh_from_db()
        self.assertEqual(product.available_qty, D("0"))
        self.assertEqual(Order.objects.count(), 1)

