from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from io import StringIO
from threading import Barrier

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command, CommandError
from django.db import connection, connections, IntegrityError, transaction
from django.http import Http404
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse

from core_app.inventory import set_seller_stock
from core_app.models import CatalogProduct, Category, Market, Order, OrderItem, Product, SellerProfile, SellerStore, StockMovement, QAProfile
from core_app.ordering import cart_lines, issue_quote, place_order, cancel_locked_order, seller_transition
from core_app.tests.role_fixtures import fixture_role


class InventoryMovementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vendor = User.objects.create_user("stock-owner")
        fixture_role(cls.vendor, "SELLER")
        cls.seller = SellerProfile.objects.create(user=cls.vendor)
        cls.buyer = User.objects.create_user("stock-buyer")
        cls.other = User.objects.create_user("stock-other")
        fixture_role(cls.other, "SELLER")
        cls.market = Market.objects.create(name="Market", city="Accra", region="Accra", country="GH")
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Shop")
        cls.category = Category.objects.create(name="Produce")
        cls.catalog = CatalogProduct.objects.create(code="stock-tomato", name="Tomato", unit="kg", category=cls.category, active=True)
        cls.product = Product.objects.create(seller=cls.seller, store=cls.store, catalog=cls.catalog, category=cls.category,
            name="Tomato", unit="kg", available_qty=D("2.125"), price=D("12"))

    def adjust(self, target, rev=0, before="2.125"):
        return set_seller_stock(self.vendor, self.product.pk, target, expected_revision=rev, expected_qty=before)

    def order(self):
        cart = {str(self.product.pk): "0.75"}
        items, _, _, total = cart_lines(cart)
        quote = issue_quote(self.buyer, items, total)
        return place_order(self.buyer, cart, quote, "Address", "", "123"), cart, quote

    def test_opening_observation_on_actual_seller_listing(self):
        self.client.force_login(self.vendor)
        r = self.client.post(reverse("add_product"), {"store": self.store.pk, "catalog": self.catalog.pk, "price": "10", "available_qty": "0.125"})
        self.assertEqual(r.status_code, 302)
        movement = StockMovement.objects.get()
        self.assertEqual((movement.kind, movement.revision, movement.before_qty, movement.after_qty), ("OPENING", 0, None, D("0.125")))
        self.assertContains(self.client.get(reverse("edit_product", args=[movement.product_id])), "Recent stock movements")

    def test_adjustment_owned_revision_and_noop(self):
        self.adjust("2.125")
        self.assertFalse(StockMovement.objects.exists())
        self.adjust("4.375")
        self.adjust("2.125", 1, "4.375")
        with self.assertRaises(ValidationError):
            self.adjust("5", 0, "2.125")
        with self.assertRaises(Http404):
            set_seller_stock(self.other, self.product.pk, "5", expected_revision=2, expected_qty="2.125")
        self.assertEqual(list(StockMovement.objects.order_by("revision").values_list("after_qty", flat=True)), [D("4.375"), D("2.125")])

    def test_reserve_replay_release_and_money_preservation(self):
        (order, created), cart, quote = self.order()
        self.assertTrue(created)
        same, created = place_order(self.buyer, cart, quote, "Address", "", "123")
        self.assertFalse(created)
        self.assertEqual(same.pk, order.pk)
        cancel_locked_order(order, actor=self.vendor)
        cancel_locked_order(order, actor=self.vendor)
        reserve, release = StockMovement.objects.order_by("revision")
        self.assertEqual((reserve.kind, reserve.delta, release.kind, release.delta), ("RESERVE", D("-0.75"), "RELEASE", D("0.75")))
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_qty, D("2.125"))
        line = order.items.get()
        self.assertEqual((line.reserved_qty, line.unit_price, line.line_total, order.total), (D("0"), D("12"), D("9"), D("24")))
        out = StringIO()
        call_command("check_inventory_integrity", stdout=out)
        self.assertIn("reservation inconsistencies: 0", out.getvalue())

    def test_legacy_release_uses_only_existing_reservation(self):
        order = Order.objects.create(buyer=self.buyer, market=self.market)
        OrderItem.objects.create(order=order, product=self.product, seller=self.seller, unit_snapshot="kg",
            qty_requested=D("0.75"), reserved_qty=D("0.5"), unit_price=12, line_total=9)
        cancel_locked_order(order, actor=self.vendor)
        event = StockMovement.objects.get()
        self.assertEqual((event.kind, event.delta), ("LEGACY_RELEASE", D("0.5")))

    def test_post_qa_no_release_and_store_move_denied(self):
        (order, _), _, _ = self.order()
        seller_transition(order, self.seller, "confirm")
        seller_transition(order, self.seller, "qa_pending")
        inspector = User.objects.create_user("stock-inspector")
        fixture_role(inspector, "QA", region=self.market.region)
        QAProfile.objects.create(user=inspector, region=self.market.region)
        self.client.force_login(inspector)
        item = order.items.get()
        self.client.post(reverse("qa_order_review", args=[order.pk]), {
            "result": "PARTIAL", "notes": "Synthetic shortage",
            f"approved_{item.pk}": "0.25", f"condition_{item.pk}": "PARTIAL",
        })
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_PARTIAL")
        with self.assertRaises(ValueError):
            cancel_locked_order(order, actor=self.vendor)
        self.assertEqual(StockMovement.objects.count(), 1)
        self.client.force_login(self.vendor)
        target = SellerStore.objects.create(seller=self.seller, market=self.market, name="Other")
        response = self.client.post(reverse("edit_product", args=[self.product.pk]), {"store": target.pk, "price": "12",
            "available_qty": "1.375", "stock_before": "1.375", "stock_revision": "1", "price_revision": "0", "active": "on"})
        self.assertContains(response, "pending reservation")
        self.product.refresh_from_db()
        self.assertEqual(self.product.store_id, self.store.pk)
        market = Market.objects.create(name="Other market", city="Tema", region="Accra", country="GH")
        response = self.client.post(reverse("seller_store_edit", args=[self.store.pk]), {"market": market.pk, "name": "Shop",
            "description": "Description", "template_key": "fresh_simple", "active": "on"})
        self.assertContains(response, "outstanding reservations")
        self.store.refresh_from_db()
        self.assertEqual(self.store.market_id, self.market.pk)

    def test_bounds_and_counted_stock(self):
        for value in ("-1", "1.0001", "2147483648", "NaN"):
            with self.assertRaises(ValueError):
                self.adjust(value)
        for updates in ({"available_qty": D("2147483648")}, {"unit": "piece"}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Product.objects.filter(pk=self.product.pk).update(**updates)
        self.assertFalse(StockMovement.objects.exists())

    def test_tracked_drift_detected_and_no_further_mutation(self):
        self.adjust("3")
        Product.objects.filter(pk=self.product.pk).update(available_qty=4)
        with self.assertRaises(CommandError):
            call_command("check_inventory_integrity", stdout=StringIO())
        with self.assertRaisesMessage(ValueError, "stock history is inconsistent"):
            self.adjust("5", 1, "4")

    def test_postgres_append_only(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL runtime trigger")
        self.adjust("3")
        with self.assertRaises(IntegrityError), transaction.atomic():
            StockMovement.objects.update(after_qty=4)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StockMovement.objects.all().delete()


class StockConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_two_adjustments_one_revision_one_winner(self):
        vendor = User.objects.create_user("stock-race")
        fixture_role(vendor, "SELLER")
        p = Product.objects.create(seller=SellerProfile.objects.create(user=vendor), name="Stock", unit="kg", price=1, available_qty=2)
        barrier = Barrier(2)

        def run(value):
            try:
                actor = User.objects.get(pk=vendor.pk)
                barrier.wait(timeout=10)
                try:
                    set_seller_stock(actor, p.pk, value, expected_revision=0, expected_qty="2")
                    return "won"
                except ValidationError:
                    return "stale"
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, value) for value in ("3", "4")]
            self.assertEqual(sorted(f.result(timeout=20) for f in futures), ["stale", "won"])
        self.assertEqual(StockMovement.objects.count(), 1)


class StockMigrationTests(TransactionTestCase):
    def test_invalid_counted_stock_blocks_without_backfill(self):
        from django.db.migrations.executor import MigrationExecutor
        before = ("core_app", "0021_offer_price_history")
        after = ("core_app", "0022_stock_movements")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        user = old.get_model("auth", "User").objects.create(username="stock-migration")
        seller = old.get_model("core_app", "SellerProfile").objects.create(user_id=user.pk)
        p = old.get_model("core_app", "Product").objects.create(seller_id=seller.pk, name="Synthetic", price=1, unit="piece", available_qty=D("1.5"))
        try:
            with self.assertRaisesMessage(RuntimeError, "Stock migration blocked"):
                MigrationExecutor(connection).migrate([after])
            self.assertEqual(old.get_model("core_app", "Product").objects.get(pk=p.pk).available_qty, D("1.5"))
            old.get_model("core_app", "Product").objects.filter(pk=p.pk).update(available_qty=2)
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(Product.objects.get(pk=p.pk).stock_revision, 0)
            self.assertFalse(StockMovement.objects.exists())
        finally:
            old.get_model("core_app", "Product").objects.filter(pk=p.pk).update(available_qty=2)
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
