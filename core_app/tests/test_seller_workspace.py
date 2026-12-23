from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal as D
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from core_app.models import AuditEvent, CatalogProduct, Category, Market, Order, OrderItem, Product, Profile, SellerProfile, SellerStore
from sellers_app.workspace import inventory, orders_for


class SellerWorkspaceTests(TestCase):
    @classmethod
    def actor(cls, name, role):
        user = User.objects.create_user(username=name)
        fixture_role(user, role)
        return User.objects.get(pk=user.pk)

    @classmethod
    def setUpTestData(cls):
        cls.user = cls.actor("workspace-seller", "SELLER")
        cls.other = cls.actor("workspace-other", "SELLER")
        cls.buyer = cls.actor("workspace-buyer", "BUYER")
        cls.market = Market.objects.create(name="Market", city="Accra", region="Accra", country="GH")
        cls.seller = SellerProfile.objects.create(user=cls.user, market=cls.market)
        cls.rival = SellerProfile.objects.create(user=cls.other, market=cls.market)
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Own shop")
        cls.other_store = SellerStore.objects.create(seller=cls.rival, market=cls.market, name="Private rival shop")
        cls.category = Category.objects.create(name="Produce")
        cls.catalog = CatalogProduct.objects.create(code="rice", name="Rice", category=cls.category, unit="kg", active=True)
        cls.product = Product.objects.create(seller=cls.seller, store=cls.store, catalog=cls.catalog, category=cls.category,
            name="Rice", unit="kg", available_qty=D("0.375"), price=D("12"), discount_price=D("10"))
        cls.rival_product = Product.objects.create(seller=cls.rival, store=cls.other_store, name="Private rival item", price=D("999"), available_qty=10)

    def setUp(self):
        self.client.force_login(self.user)

    def order(self, status="CREATED", mixed=True):
        order = Order.objects.create(buyer=self.buyer, market=self.market, status=status, total=D("999.99"))
        OrderItem.objects.create(order=order, seller=self.seller, product=self.product, qty_requested=D("0.5"),
            unit_snapshot="kg", unit_price=D("10"), line_total=D("5"))
        if mixed:
            OrderItem.objects.create(order=order, seller=self.rival, product=self.rival_product, unit_price=D("999"), line_total=D("999"))
        return order

    def test_dashboard_and_order_scope(self):
        order = self.order("DELIVERED")
        self.order()
        response = self.client.get(reverse("seller_dashboard"))
        self.assertEqual(response.context["metrics"]["delivered"], {"count": 1, "value": D("5")})
        self.assertEqual(response.context["metrics"]["incoming"], 1)
        self.assertNotContains(response, "Private rival")
        self.assertIn("no-store", response.headers["Cache-Control"])
        response = self.client.get(reverse("seller_orders"))
        self.assertEqual([o.own_value for o in response.context["page"]], [D("5"), D("5")])
        response = self.client.get(reverse("seller_order_detail", args=[order.pk]))
        self.assertContains(response, "GHS 5.00")
        self.assertNotContains(response, "Private rival")
        self.assertNotContains(response, "999.99")

    def test_inventory_minimum_and_pagination(self):
        for n in range(21):
            Product.objects.create(seller=self.seller, store=self.store, name=f"Counted {n}", price=2, available_qty=4)
        response = self.client.get(reverse("seller_products"))
        self.assertEqual(response.context["stock"]["out"], 1)
        self.assertEqual(response.context["stock"]["low"], 21)
        self.assertEqual(len(response.context["page"]), 20)
        self.assertEqual(self.client.get(reverse("seller_products"), {"status":"out"}).context["page"].paginator.count, 1)
        with self.assertNumQueries(1):
            products = list(inventory(self.seller).select_related("catalog", "store")[:20])
            for product in products:
                _ = product.approved_image

    def test_discount_change_clear_and_audit(self):
        url = reverse("edit_product", args=[self.product.pk])
        data = {"store": self.store.pk, "price":"8.00", "discount_price":"7.25", "active":"on",
                "price_revision":"0", "stock_revision": "0", "stock_before":"0.375", "available_qty":"1.125"}
        self.assertRedirects(self.client.post(url, data), reverse("seller_products"))
        self.product.refresh_from_db()
        self.assertEqual((self.product.price,self.product.discount_price,self.product.available_qty),(D("8"),D("7.25"),D("1.125")))
        self.assertTrue(AuditEvent.objects.filter(action="product.discount.updated").exists())
        self.assertTrue(AuditEvent.objects.filter(action="product.stock.updated").exists())
        data.update(discount_price="", stock_before="1.125", price_revision="1", stock_revision="1")
        self.client.post(url, data)
        self.product.refresh_from_db()
        self.assertIsNone(self.product.discount_price)

    def test_invalid_discount_or_stale_stock_is_atomic(self):
        url = reverse("edit_product", args=[self.product.pk])
        data = {"store": self.store.pk, "price":"8", "discount_price":"8", "active":"on", "price_revision":"0", "stock_revision": "0", "stock_before":"0.375", "available_qty":"3"}
        self.assertEqual(self.client.post(url, data).status_code, 200)
        data.update(discount_price="7", stock_before="1")
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.product.refresh_from_db()
        self.assertEqual((self.product.price,self.product.discount_price,self.product.available_qty),(D("12"),D("10"),D("0.375")))

    def test_store_and_product_access(self):
        response = self.client.get(reverse("seller_stores"))
        self.assertContains(response, "Own shop")
        self.assertNotContains(response, "Private rival shop")
        self.assertEqual(self.client.get(reverse("edit_product", args=[self.rival_product.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("seller_store_edit", args=[self.other_store.pk])).status_code, 404)
        self.client.force_login(self.buyer)
        self.assertRedirects(self.client.get(reverse("seller_stores")), reverse("home"), fetch_redirect_response=False)

    def test_order_workflow_and_foreign_order_access(self):
        order = self.order()
        url = reverse("seller_order_detail", args=[order.pk])
        response = self.client.get(url)
        self.assertTrue(response.context["can_confirm"])
        self.assertFalse(response.context["can_cancel"])
        self.client.post(url, {"action":"confirm"})
        self.assertTrue(self.client.get(url).context["can_handoff"])
        self.client.post(url, {"action":"qa_pending"})
        self.assertEqual(order.items.get(seller=self.seller).seller_stage, "READY")
        self.assertEqual(order.items.get(seller=self.rival).seller_stage, "PENDING")
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
        outsider = Order.objects.create(buyer=self.buyer)
        OrderItem.objects.create(order=outsider, seller=self.rival, product=self.rival_product, unit_price=1, line_total=1)
        self.assertEqual(self.client.get(reverse("seller_order_detail", args=[outsider.pk])).status_code, 404)

    def test_new_offer_discount_and_catalog_governance(self):
        response = self.client.post(reverse("add_product"), {"store":self.store.pk, "catalog":self.catalog.pk,
            "price":"15", "discount_price":"12.25", "available_qty":"1.125"})
        self.assertRedirects(response, reverse("seller_products"))
        product = Product.objects.filter(seller=self.seller).exclude(pk=self.product.pk).get()
        self.assertEqual((product.catalog_id,product.unit,product.discount_price),(self.catalog.pk,"kg",D("12.25")))
        self.assertEqual(self.client.get(reverse("add_product")).status_code, 200)
