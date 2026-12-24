from decimal import Decimal
from io import StringIO
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.management import call_command, CommandError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from core_app.admin import CatalogProductForm
from core_app.catalog_policy import associate_legacy_offer, eligible_offers
from core_app.models import CatalogProduct, Category, Market, Order, OrderItem, Product, SellerProfile, SellerStore
from core_app.ordering import purchasable_products
from core_app.tests.role_fixtures import fixture_role


class CatalogGovernanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("catalog-seller")
        fixture_role(cls.user, "SELLER")
        cls.buyer = User.objects.create_user("catalog-buyer")
        cls.seller = SellerProfile.objects.create(user=cls.user)
        cls.market = Market.objects.create(name="Market", city="Accra", region="Accra", country="GH")
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Shop")
        cls.category = Category.objects.create(name="Test produce")
        cls.catalog = CatalogProduct.objects.create(code="plantain", name="Plantain", aliases="Green plantain; Apem",
            unit="kg", category=cls.category, active=True)
        cls.product = Product.objects.create(seller=cls.seller, store=cls.store, catalog=cls.catalog,
            category=cls.category, name="Plantain", price="12.34", unit="kg", available_qty="2.125")

    def test_shared_eligibility_and_minimum(self):
        def visible():
            return eligible_offers().filter(pk=self.product.pk).exists()
        self.assertTrue(visible())
        Product.objects.filter(pk=self.product.pk).update(available_qty="0.25")
        self.assertFalse(visible())
        Product.objects.filter(pk=self.product.pk).update(available_qty=2, category=None)
        self.assertFalse(visible())
        self.assertFalse(purchasable_products().filter(pk=self.product.pk).exists())
        Product.objects.filter(pk=self.product.pk).update(category=self.category)
        CatalogProduct.objects.filter(pk=self.catalog.pk).update(active=False)
        self.assertFalse(visible())
        self.assertFalse(purchasable_products().filter(pk=self.product.pk).exists())
        for url, arg in (("public_storefront", self.store.pk), ("market_detail", self.market.pk)):
            response = self.client.get(reverse(url, args=[arg]))
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(self.product, response.context["products"])
        self.client.force_login(self.buyer)
        response = self.client.get(reverse("buyer_market_products", args=[self.market.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.product, response.context["products"])

    def test_catalog_database_constraints(self):
        for changes in ({"unit": "basket"}, {"image_approved": True}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                CatalogProduct.objects.filter(pk=self.catalog.pk).update(**changes)

    def test_admin_identity_and_measurement_changes_rejected(self):
        other = Category.objects.create(name="Other")
        form = CatalogProductForm({"code": "changed", "name": "Plantain", "unit": "piece",
            "category": other.pk, "active": True}, instance=self.catalog)
        self.assertFalse(form.is_valid())
        self.assertTrue({"code", "unit", "category"}.issubset(form.errors))

    def legacy(self, **kwargs):
        return Product.objects.create(seller=self.seller, store=self.store, name="  GREEN plantain ",
            price="11.25", discount_price="10.10", available_qty="3.125", unit="kg", **kwargs)

    def test_explicit_owner_mapping_preserves_commercial_data(self):
        legacy = self.legacy()
        self.assertTrue(eligible_offers().filter(pk=legacy.pk).exists())
        with self.assertRaises(PermissionDenied):
            associate_legacy_offer(self.buyer, legacy.pk, self.catalog.pk)
        self.client.force_login(self.user)
        response = self.client.post(reverse("edit_product", args=[legacy.pk]), {
            "action": "associate_catalog", "catalog": self.catalog.pk, "price": "0", "available_qty": "0"})
        self.assertEqual(response.status_code, 302)
        legacy.refresh_from_db()
        self.assertEqual(legacy.catalog_id, self.catalog.pk)
        self.assertEqual(legacy.category_id, self.category.pk)
        self.assertEqual((legacy.price, legacy.discount_price, legacy.available_qty),
                         (Decimal("11.25"), Decimal("10.10"), Decimal("3.125")))
        with self.assertRaises(ValueError):
            associate_legacy_offer(self.user, legacy.pk, self.catalog.pk)

    def test_history_protects_legacy_identity_and_order_item(self):
        legacy = self.legacy()
        order = Order.objects.create(buyer=self.buyer, delivery_address="Synthetic", delivery_phone="123")
        item = OrderItem.objects.create(order=order, product=legacy, seller=self.seller,
            qty_requested="0.5", unit_price="11.25", line_total="5.63", unit_snapshot="kg")
        with self.assertRaises(ValueError):
            associate_legacy_offer(self.user, legacy.pk, self.catalog.pk)
        with self.assertRaises(ProtectedError):
            legacy.delete()
        item.refresh_from_db()
        self.assertEqual(item.line_total, Decimal("5.63"))

    def test_image_audit_reports_missing_approved_file(self):
        CatalogProduct.objects.filter(pk=self.catalog.pk).update(image="catalog/missing-test.webp", image_approved=True)
        output = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_catalog_images", stdout=output)
        self.assertIn("invalid: 1", output.getvalue())
        self.catalog.refresh_from_db()
        self.assertTrue(self.catalog.image_approved)


from django.test import TransactionTestCase


class CatalogMigrationTests(TransactionTestCase):
    def test_preflight_blocks_invalid_catalog_and_preserves_clean_migration(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        before = ("core_app", "0019_staff_authority_mfa")
        after = ("core_app", "0020_catalog_governance")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        catalog = old.get_model("core_app", "CatalogProduct")
        category = old.get_model("core_app", "Category").objects.create(name="Legacy migration produce")
        record = catalog.objects.create(code="historical-test", name="Historical", unit="basket", category=category)
        try:
            with self.assertRaisesMessage(RuntimeError, "Catalog migration blocked"):
                MigrationExecutor(connection).migrate([after])
            self.assertEqual(catalog.objects.get(pk=record.pk).unit, "basket")
            # Explicit synthetic repair solely for migration test; never a production backfill.
            catalog.objects.filter(pk=record.pk).update(unit="kg")
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(CatalogProduct.objects.get(pk=record.pk).unit, "kg")
            MigrationExecutor(connection).migrate([before])
            self.assertEqual(catalog.objects.get(pk=record.pk).code, "historical-test")
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
