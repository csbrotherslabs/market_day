from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command, CommandError
from django.db import connection, connections, IntegrityError, transaction
from django.http import Http404
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse

from core_app.models import AuditEvent, CatalogProduct, Category, Market, OfferPriceEvent, Order, Product, SellerProfile, SellerStore
from core_app.ordering import cart_lines, issue_quote, place_order
from core_app.services import set_seller_offer_prices, set_seller_price, validate_price
from core_app.tests.role_fixtures import fixture_role


class PriceHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vendor = User.objects.create_user("pricing-owner")
        fixture_role(cls.vendor, "SELLER")
        cls.seller = SellerProfile.objects.create(user=cls.vendor)
        cls.buyer = User.objects.create_user("pricing-buyer")
        cls.other = User.objects.create_user("pricing-other")
        fixture_role(cls.other, "SELLER")
        cls.market = Market.objects.create(name="Market", city="Accra", region="Accra", country="GH")
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Shop")
        cls.category = Category.objects.create(name="Produce")
        cls.catalog = CatalogProduct.objects.create(code="price-tomato", name="Tomato", unit="kg", category=cls.category, active=True)
        cls.product = Product.objects.create(seller=cls.seller, store=cls.store, catalog=cls.catalog,
            category=cls.category, name="Tomato", unit="kg", available_qty=D("4"), price=D("12"), discount_price=D("10.02"))

    def change(self, price="11.00", discount="9.00", rev=0):
        return set_seller_offer_prices(self.vendor, self.product.pk, price, discount, expected_revision=rev)

    def test_decimal_input_and_zero_policy(self):
        for value in (True, 2.03, "NaN", "Infinity", "-1", "1.001", "100000000.00", "1"*65, ""):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_price(value)
        self.assertEqual(validate_price("0"), D("0.00"))
        self.change("0", "")
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, D("0.00"))
        self.assertIsNone(self.product.discount_price)

    def test_observed_history_discount_changes_clear_and_noop(self):
        self.assertFalse(OfferPriceEvent.objects.exists())
        self.change()
        self.change("11", "9", rev=1)
        self.assertEqual(OfferPriceEvent.objects.count(), 1)
        self.change("11", "", rev=1)
        first, second = OfferPriceEvent.objects.order_by("revision")
        self.assertEqual((first.revision, first.before_price, first.before_discount, first.after_price, first.after_discount),
                         (1, D("12"), D("10.02"), D("11"), D("9")))
        self.assertEqual((second.revision, second.before_effective, second.after_effective), (2, D("9"), D("11")))
        self.assertEqual((first.currency, first.catalog_code, first.unit, first.store_id_snapshot, first.market_id_snapshot),
                         ("GHS", self.catalog.code, "kg", self.store.pk, self.market.pk))
        self.assertEqual(AuditEvent.objects.filter(correlation_id=first.correlation_id).count(), 2)
        self.assertEqual(first.actor_id_snapshot, self.vendor.pk)
        self.assertEqual(first.seller_id_snapshot, self.seller.pk)

    def test_new_listing_initial_observation_and_private_history(self):
        self.client.force_login(self.vendor)
        response = self.client.post(reverse("add_product"), {"store": self.store.pk, "catalog": self.catalog.pk,
            "price": "24.99", "discount_price": "20.01", "available_qty": "1.125"})
        self.assertEqual(response.status_code, 302)
        event = OfferPriceEvent.objects.get()
        self.assertEqual((event.revision, event.before_price, event.after_price, event.after_discount),
                         (0, None, D("24.99"), D("20.01")))
        url = reverse("edit_product", args=[event.product_id])
        self.assertContains(self.client.get(url), "Recent price changes")
        self.assertContains(self.client.get(url), "20.01")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_stale_or_missing_revision_rejects_entire_edit(self):
        self.change()
        self.client.force_login(self.vendor)
        url = reverse("edit_product", args=[self.product.pk])
        data = {"store": self.store.pk, "price": "5", "discount_price": "", "active": "on",
                "available_qty": "3", "stock_before": "4", "stock_revision": "0", "price_revision": "0"}
        self.assertContains(self.client.post(url, data), "outdated")
        data.pop("price_revision")
        self.assertContains(self.client.post(url, data), "outdated")
        self.product.refresh_from_db()
        self.assertEqual((self.product.price, self.product.available_qty, self.product.price_revision),
                         (D("11"), D("4"), 1))
        self.assertEqual(OfferPriceEvent.objects.count(), 1)

    def test_ownership_and_inactive_profile_deny_price_update(self):
        for actor in (self.buyer, self.other):
            with self.assertRaises(Http404):
                set_seller_price(actor, self.product.pk, "20", expected_revision=0)
        SellerProfile.objects.filter(pk=self.seller.pk).update(active=False)
        with self.assertRaises(Http404):
            self.change()
        self.assertFalse(OfferPriceEvent.objects.exists())

    def test_database_price_constraints(self):
        for updates in ({"price": -1}, {"discount_price": -1}, {"discount_price": 12}, {"price": 9}):
            with self.subTest(updates=updates), self.assertRaises(IntegrityError), transaction.atomic():
                Product.objects.filter(pk=self.product.pk).update(**updates)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, D("12"))

    def test_atomic_failure_cannot_leave_unrecorded_change(self):
        with patch("core_app.services._record_price_event", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaises(RuntimeError):
                self.change()
        self.product.refresh_from_db()
        self.assertEqual((self.product.price, self.product.discount_price, self.product.price_revision), (D("12"), D("10.02"), 0))
        self.assertFalse(OfferPriceEvent.objects.exists())

    def test_reconciliation_detects_unsupported_direct_write(self):
        self.change()
        out = StringIO()
        call_command("check_price_history", stdout=out)
        self.assertIn("latest mismatches: 0", out.getvalue())
        Product.objects.filter(pk=self.product.pk).update(price=15)
        with self.assertRaises(CommandError):
            call_command("check_price_history", stdout=StringIO())
        with self.assertRaisesMessage(ValidationError, "history is inconsistent"):
            self.change("16", "", rev=1)
        self.assertEqual(OfferPriceEvent.objects.count(), 1)

    def test_price_change_rejects_stale_quote_and_preserves_order_money(self):
        cart = {str(self.product.pk): "0.75"}
        items, _, _, total = cart_lines(cart)
        token = issue_quote(self.buyer, items, total)
        order, _ = place_order(self.buyer, cart, token, "Address", "", "123")
        stale_items, _, _, stale_total = cart_lines(cart)
        stale = issue_quote(self.buyer, stale_items, stale_total)
        self.change()
        with self.assertRaises(ValueError):
            place_order(self.buyer, cart, stale, "Address", "", "123")
        order.refresh_from_db()
        line = order.items.get()
        self.assertEqual((line.unit_price, line.line_total, order.total), (D("10.02"), D("7.52"), D("22.52")))
        self.assertEqual(Order.objects.count(), 1)

    def test_postgres_history_is_append_only(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL runtime trigger")
        self.change()
        with self.assertRaises(IntegrityError), transaction.atomic():
            OfferPriceEvent.objects.update(after_price=15)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OfferPriceEvent.objects.all().delete()
        self.assertEqual(OfferPriceEvent.objects.count(), 1)


class PriceConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_two_concurrent_edits_one_revision_only_one_wins(self):
        vendor = User.objects.create_user("price-race")
        fixture_role(vendor, "SELLER")
        product = Product.objects.create(seller=SellerProfile.objects.create(user=vendor), name="Tomato", price=10)
        barrier = Barrier(2)

        def update(price):
            try:
                actor = User.objects.get(pk=vendor.pk)
                barrier.wait(timeout=10)
                try:
                    set_seller_price(actor, product.pk, price, expected_revision=0)
                    return "won"
                except ValidationError:
                    return "stale"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(update, price) for price in ("11", "12")]
            self.assertEqual(sorted(f.result(timeout=20) for f in futures), ["stale", "won"])
        product.refresh_from_db()
        event = OfferPriceEvent.objects.get()
        self.assertEqual((event.revision, event.before_price, event.after_price), (1, D("10"), product.price))


class PriceMigrationTests(TransactionTestCase):
    def test_invalid_existing_price_blocks_migration_without_backfill(self):
        from django.db.migrations.executor import MigrationExecutor
        before = ("core_app", "0020_catalog_governance")
        after = ("core_app", "0021_offer_price_history")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        user = old.get_model("auth", "User").objects.create(username="price-migration")
        seller = old.get_model("core_app", "SellerProfile").objects.create(user_id=user.pk)
        product = old.get_model("core_app", "Product").objects.create(seller_id=seller.pk, name="Synthetic", price=10, discount_price=11)
        try:
            with self.assertRaisesMessage(RuntimeError, "Price migration blocked"):
                MigrationExecutor(connection).migrate([after])
            self.assertEqual(old.get_model("core_app", "Product").objects.get(pk=product.pk).discount_price, D("11"))
            # Synthetic test repair only. Production migrations never change data.
            old.get_model("core_app", "Product").objects.filter(pk=product.pk).update(discount_price=9)
            MigrationExecutor(connection).migrate([after])
            migrated = MigrationExecutor(connection).loader.project_state([after]).apps.get_model("core_app", "Product").objects.get(pk=product.pk)
            self.assertEqual((migrated.price, migrated.discount_price, migrated.price_revision), (D("10"), D("9"), 0))
            self.assertFalse(OfferPriceEvent.objects.exists())
        finally:
            old.get_model("core_app", "Product").objects.filter(pk=product.pk).update(discount_price=9)
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
