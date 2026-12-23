"""MD3.A privacy-safe data preflight, not a migration or remediation tool."""
from decimal import Decimal
from io import StringIO
from django.contrib.auth.models import User
from django.core.management import call_command, CommandError
from django.test import TestCase
from core_app.models import CatalogProduct, Category, Market, Product, SellerProfile, SellerStore


class MarketplaceIntegrityTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Synthetic vegetables")
        self.catalog = CatalogProduct.objects.create(code="synthetic-tomato",name="Synthetic tomato",unit="kg",category=self.category,active=True)
        market = Market.objects.create(name="Synthetic market",city="Accra",region="Accra",country_ref_id="GH")
        self.seller = SellerProfile.objects.create(user=User.objects.create_user("private-seller"),market=market)
        self.store = SellerStore.objects.create(seller=self.seller,market=market,name="private-store")
        self.product = Product.objects.create(seller=self.seller,store=self.store,catalog=self.catalog,category=self.category,
            name="private-offer",unit="kg",price=Decimal("12.34"),available_qty=Decimal("8.125"))

    def report(self, *, fails=False):
        output=StringIO()
        if fails:
            with self.assertRaises(CommandError):
                call_command("check_marketplace_integrity",stdout=output)
        else:
            call_command("check_marketplace_integrity",stdout=output)
        result=output.getvalue()
        for private in ("private-seller","private-store","private-offer","12.34","8.125"):
            self.assertNotIn(private,result)
        return result

    def test_valid_fractional_inventory_and_legacy_review_are_not_blocked(self):
        Product.objects.create(seller=self.seller, name="legacy",unit="basket",price=10,available_qty=2)
        output=self.report()
        self.assertIn("legacy unmapped: 1",output)
        self.assertIn("active without store: 1",output)
        self.assertIn("Marketplace structural integrity passed",output)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price,Decimal("12.34"))
        self.assertEqual(self.product.available_qty,Decimal("8.125"))

    def test_detect_invalid_price_unit_category_stock_and_image_without_mutation(self):
        Product.objects.filter(pk=self.product.pk).update(price=-1,discount_price=-2,unit="piece",category=None)
        CatalogProduct.objects.filter(pk=self.catalog.pk).update(unit="basket",image_approved=True)
        output=self.report(fails=True)
        for label in ("catalog unit mismatch","catalog category mismatch","invalid regular price","invalid discount",
                      "fractional counted stock","unsupported catalog unit","approved without reference"):
            self.assertIn(f"{label}: 1",output)
        self.product.refresh_from_db()
        self.catalog.refresh_from_db()
        self.assertEqual(self.product.price,Decimal("-1"))
        self.assertTrue(self.catalog.image_approved)

    def test_detect_cross_owner_and_duplicate_groups_separately(self):
        Product.objects.create(seller=self.seller,store=self.store,catalog=self.catalog,category=self.category,
            name="duplicate",unit="kg",price=14,available_qty=1)
        self.assertIn("duplicate active offer groups: 1",self.report())
        other=SellerProfile.objects.create(user=User.objects.create_user("other-seller"))
        self.product.seller=other
        self.product.save(update_fields=["seller"])
        self.assertIn("cross owner store: 1",self.report(fails=True))
