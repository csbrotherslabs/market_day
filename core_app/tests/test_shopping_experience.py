from decimal import Decimal
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from core_app.models import CatalogProduct, Category, Market, Order, Product, Profile, SellerProfile, SellerStore
from buyers_app.shopping import shopping_context

D = Decimal


class ShoppingExperienceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer = User.objects.create_user(username="shop-buyer")
        Profile.objects.update_or_create(user=cls.buyer, defaults={"role": "BUYER", "phone": "0240000000"})
        cls.other = User.objects.create_user(username="other-buyer")
        Profile.objects.update_or_create(user=cls.other, defaults={"role": "BUYER"})
        seller = SellerProfile.objects.create(user=User.objects.create_user(username="shop-seller"))
        cls.market = Market.objects.create(name="Demo market", city="Accra", region="Greater Accra", country="GH")
        cls.store = SellerStore.objects.create(seller=seller, market=cls.market, name="Fresh shop")
        category = Category.objects.create(name="Vegetables")
        cls.catalog = CatalogProduct.objects.create(code="tomatoes", name="Tomatoes", category=category, unit="kg", active=True,
                                                     image="catalog/tomatoes.webp", image_approved=True)
        cls.product = Product.objects.create(seller=seller, store=cls.store, catalog=cls.catalog, category=category, name="Tomatoes", unit="kg",
            price=D("12"), discount_price=D("10.02"), available_qty=D("1.125"))

    def setUp(self):
        self.client.force_login(User.objects.get(pk=self.buyer.pk))

    def set_cart(self, cart=None):
        if cart is None:
            cart = {str(self.product.pk): "0.25"}
        session = self.client.session
        session["cart"] = cart
        session.save()

    def test_cart_grouping_images_rounding_and_stock_step(self):
        self.set_cart()
        page = self.client.get(reverse("buyer_cart"))
        self.assertContains(page, "Fresh shop")
        self.assertContains(page, "catalog/tomatoes.webp")
        self.assertContains(page, "GH₵2.51")
        self.assertContains(page, 'step="0.25"')
        self.assertEqual(page.context["groups"][0]["items"][0]["maximum"], D("1"))
        self.assertEqual(page.context["savings"], D("0.49"))
        self.assertIn("no-store", page.headers["Cache-Control"])

    def test_ajax_update_and_remove_return_authoritative_fragment(self):
        self.set_cart()
        url = reverse("update_cart", args=[self.product.pk])
        response = self.client.post(url, {"qty": "0.75", "price": "0.01", "cart_revision": "0"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertIn("22.52", data["html"])
        self.assertEqual(data["cart_count"], 1)
        self.assertEqual(self.client.session["cart"][str(self.product.pk)], "0.75")
        invalid = self.client.post(url, {"qty": "9", "cart_revision": data["cart_revision"]}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("22.52", invalid.json()["html"])
        self.assertEqual(self.client.session["cart"][str(self.product.pk)], "0.75")
        removed = self.client.post(reverse("remove_from_cart", args=[self.product.pk]), {"cart_revision": data["cart_revision"]}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(removed.json()["cart_count"], 0)
        self.assertIn("Your cart is empty", removed.json()["html"])

    def test_stale_cart_recovery_fixed_query_count(self):
        self.set_cart({str(self.product.pk): "2", "999999999": "1"})
        with self.assertNumQueries(1):
            context = shopping_context({str(self.product.pk): "2", "999999999": "1"})
        self.assertFalse(context["can_checkout"])
        self.assertEqual(len(context["unavailable"]), 2)
        self.assertIsNone(context["total"])
        self.assertEqual(context["unavailable"][0]["recovery_quantity"], "0.25")
        self.assertRedirects(self.client.get(reverse("buyer_checkout")), reverse("buyer_cart"), fetch_redirect_response=False)

    def test_groups_and_mixed_markets(self):
        new_market = Market.objects.create(name="Second market", city="Tema", region="Greater Accra", country="GH")
        store = SellerStore.objects.create(seller=self.store.seller, market=new_market, name="Second shop")
        product = Product.objects.create(seller=self.store.seller, store=store, name="Rice", unit="kg", price=D("2"), available_qty=D("3"))
        self.set_cart({str(self.product.pk): "0.25", str(product.pk): "1"})
        page = self.client.get(reverse("buyer_cart"))
        self.assertContains(page, "Shop one market at a time")
        self.assertEqual(len(page.context["groups"]), 2)
        self.assertFalse(page.context["can_checkout"])

    def test_checkout_review_address_and_historical_total(self):
        self.set_cart()
        response = self.client.get(reverse("buyer_checkout"))
        self.assertContains(response, "0240000000")
        self.assertContains(response, "Review your products")
        self.assertContains(response, "No online payment is collected here")
        token = response.context["quote"]
        data = {"quote": token, "delivery_address": "House 4", "delivery_area": "Osu",
                "delivery_phone": "0240000000", "delivery_landmark": "Near school"}
        Product.objects.filter(pk=self.product.pk).update(discount_price=D("11"))
        changed = self.client.post(reverse("buyer_checkout"), data)
        self.assertContains(changed, "Review your updated order")
        self.assertContains(changed, "House 4")
        self.assertFalse(Order.objects.exists())
        data["quote"] = changed.context["quote"]
        placed = self.client.post(reverse("buyer_checkout"), data)
        order = Order.objects.get()
        self.assertEqual((order.delivery_address, order.total), ("House 4, Osu", D("17.75")))
        self.assertRedirects(placed, reverse("buyer_order_detail", args=[order.pk]))
        Product.objects.filter(pk=self.product.pk).update(price=D("99"))
        detail = self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.assertContains(detail, "Order placed")
        self.assertContains(detail, "GH₵17.75")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("buyer_order_detail", args=[order.pk])).status_code, 404)

    def test_csrf_and_get_mutations(self):
        self.set_cart()
        secured = Client(enforce_csrf_checks=True)
        secured.force_login(self.buyer)
        url = reverse("update_cart", args=[self.product.pk])
        self.assertEqual(secured.post(url, {"qty": "0.5"}).status_code, 403)
        self.assertEqual(secured.get(url).status_code, 405)
