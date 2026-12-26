from decimal import Decimal as D
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core_app.models import CatalogProduct, Category, Market, Order, OrderItem, Product, SellerProfile, SellerStore
from core_app.services import set_seller_offer_prices
from core_app.inventory import set_seller_stock
from core_app.tests.role_fixtures import fixture_role


class CommercialExperienceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user("commercial-owner")
        fixture_role(cls.actor, "SELLER")
        cls.other = User.objects.create_user("commercial-rival")
        fixture_role(cls.other, "SELLER")
        cls.buyer = User.objects.create_user("commercial-buyer")
        cls.seller = SellerProfile.objects.create(user=cls.actor)
        cls.rival = SellerProfile.objects.create(user=cls.other)
        cls.market = Market.objects.create(name="Commercial market", city="Accra", region="Greater Accra", country="GH")
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Owner store")
        cls.foreign_store = SellerStore.objects.create(seller=cls.rival, market=cls.market, name="Private rival store")
        cls.category = Category.objects.create(name="Commercial produce")
        cls.catalog = CatalogProduct.objects.create(code="commercial-tomato", name="Tomato", aliases="Ntoma", unit="kg", category=cls.category, active=True)
        cls.offer = Product.objects.create(seller=cls.seller, store=cls.store, catalog=cls.catalog, category=cls.category,
            name="Tomato", unit="kg", price="15", discount_price="8.5", available_qty="3.125")
        cls.legacy = Product.objects.create(seller=cls.seller, store=cls.store, name="Legacy", unit="kg", price="9", available_qty="2")
        cls.foreign = Product.objects.create(seller=cls.rival, store=cls.foreign_store, catalog=cls.catalog, category=cls.category,
            name="Rival tomato", unit="kg", price="11", available_qty="4")

    def setUp(self):
        self.client.force_login(self.actor)

    def test_inventory_effective_sort_and_owner_filters(self):
        url = reverse("seller_products")
        response = self.client.get(url, {"sort":"price-low"})
        self.assertEqual(list(response.context["page"]), [self.offer, self.legacy])
        self.assertEqual(response.context["stock"]["discounted"], 1)
        self.assertEqual(response.context["stock"]["unmapped"], 1)
        self.assertEqual(list(self.client.get(url, {"q":"Ntoma", "status":"discounted"}).context["page"]), [self.offer])
        self.assertEqual(list(self.client.get(url, {"status":"unmapped"}).context["page"]), [self.legacy])
        response = self.client.get(url, {"store":self.foreign_store.pk})
        self.assertEqual(response.context["page"].paginator.count, 0)
        self.assertNotContains(response, self.foreign_store.name)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_reservations_exclude_delivered_cancelled_and_mismatch(self):
        for status, unit, qty in (("CREATED","kg","0.5"), ("QA_PENDING","kg","0.25"), ("DELIVERED","kg","0.5"),
                                  ("CANCELLED","kg","0.5"), ("CREATED","piece","1")):
            order = Order.objects.create(buyer=self.buyer, market=self.market, status=status)
            OrderItem.objects.create(order=order, seller=self.seller, product=self.offer,
                unit_snapshot=unit, qty_requested=qty, reserved_qty=qty, unit_price=1, line_total=1)
        response = self.client.get(reverse("seller_products"), {"status":"reserved"})
        product = response.context["page"][0]
        self.assertEqual(product.reserved, D("0.75"))
        self.assertTrue(product.reservation_review)
        self.assertEqual(response.context["page"].paginator.count, 1)
        edit = self.client.get(reverse("edit_product", args=[self.offer.pk]))
        self.assertEqual(edit.context["pending_qty"], D("0.75"))
        self.assertContains(edit, "different or missing measurement")

    def test_history_actual_observations_and_no_cross_seller_leak(self):
        url = reverse("edit_product", args=[self.offer.pk])
        initial = self.client.get(url)
        self.assertEqual(initial.context["price_events"], [])
        self.assertEqual(initial.context["stock_movements"], [])
        set_seller_offer_prices(self.actor, self.offer.pk, "12.50", "8.00", expected_revision=0)
        set_seller_stock(self.actor, self.offer.pk, "4.125", expected_revision=0, expected_qty="3.125")
        result = self.client.get(url)
        self.assertEqual(result.context["price_events"][0].after_effective, D("8"))
        self.assertEqual(result.context["stock_movements"][0].after_qty, D("4.125"))
        self.assertContains(result, "<meter", count=3)
        self.assertEqual(result.context["price_chart_max"], D("12.50"))
        self.assertEqual(self.client.get(reverse("edit_product", args=[self.foreign.pk])).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_catalog_picker_preserves_invalid_submission_without_mutating(self):
        response = self.client.post(reverse("add_product"), {
            "store":self.store.pk, "catalog":self.catalog.pk, "price":"4", "discount_price":"5", "available_qty":"2.125",
            "description":"Attempted listing"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["values"]["catalog"], str(self.catalog.pk))
        self.assertContains(response, "Attempted listing")
        self.assertContains(response, 'data-code="commercial-tomato"')
        self.assertEqual(Product.objects.count(), 3)

    def test_comparison_counts_and_prices_are_filtered_and_like_for_like(self):
        self.client.logout()
        url = reverse("compare_products", args=[self.catalog.pk])
        response = self.client.get(url)
        self.assertEqual(response.context["comparison"], {"offers":2,"shops":2,"lowest":D("8.50"),"highest":D("11")})
        self.assertContains(response, "Lowest listed price")
        filtered = self.client.get(url, {"deals":"1"})
        self.assertEqual(filtered.context["comparison"]["offers"], 1)
        self.assertEqual(filtered.context["comparison"]["lowest"], filtered.context["comparison"]["highest"])
        self.assertNotContains(filtered, "Private rival store")
        empty = self.client.get(url, {"max_price":"1"})
        self.assertIsNone(empty.context["comparison"]["lowest"])
        self.assertEqual(empty.context["comparison"]["offers"], 0)
