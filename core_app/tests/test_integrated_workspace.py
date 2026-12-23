from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal as D
from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from core_app.models import (DeliveryAssignment, DriverProfile, Market, Order,
                             Product, Profile, QAProfile, SellerProfile, SellerStore)


class IntegratedWorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actors = {}
        for role in ("BUYER", "SELLER", "QA", "DRIVER", "ADMIN_STAFF"):
            user = User.objects.create_user(username=role.lower())
            fixture_role(user, role)
            cls.actors[role] = user
        cls.second = User.objects.create_user(username="second-seller")
        fixture_role(cls.second, "SELLER")
        cls.market = Market.objects.create(name="Accra market", city="Accra", region="Greater Accra", country="GH")
        QAProfile.objects.create(user=cls.actors["QA"], region=cls.market.region)
        DriverProfile.objects.create(user=cls.actors["DRIVER"])
        cls.products = []
        for user, name, price in ((cls.actors["SELLER"], "Tomato", "10.02"), (cls.second, "Rice", "8.00")):
            seller = SellerProfile.objects.create(user=user, market=cls.market)
            store = SellerStore.objects.create(seller=seller, market=cls.market, name=name + " shop")
            cls.products.append(Product.objects.create(seller=seller, store=store, name=name, unit="kg",
                price=D(price), available_qty=D("4")))

    def login(self, role):
        self.client.force_login(User.objects.get(pk=self.actors[role].pk))

    def test_role_navigation_and_access(self):
        dashboards = {"BUYER": "buyer_dashboard", "SELLER": "seller_dashboard", "QA": "qa_dashboard",
                      "DRIVER": "driver_dashboard", "ADMIN_STAFF": "admin_dashboard"}
        for role, route in dashboards.items():
            with self.subTest(role=role):
                self.login(role)
                page = self.client.get(reverse("home"))
                self.assertContains(page, f'href="{reverse(route)}"')
                self.assertIn("no-store", page["Cache-Control"])
                for other_role, other_route in dashboards.items():
                    if other_role not in (role, "BUYER"):
                        self.assertNotContains(page, f'href="{reverse(other_route)}"')
                        self.assertEqual(self.client.get(reverse(other_route)).status_code, 302)
                dashboard = self.client.get(reverse(route))
                self.assertContains(dashboard, 'aria-current="page"')
                self.assertIn("no-store", dashboard["Cache-Control"])
                self.assertIn("no-store", self.client.get(reverse("profile"))["Cache-Control"])
        self.client.logout()
        page = self.client.get(reverse("home"))
        for route in dashboards.values():
            self.assertNotContains(page, f'href="{reverse(route)}"')

    def test_two_seller_fractional_checkout_to_handoff(self):
        self.login("BUYER")
        for product, quantity in zip(self.products, ("0.25", "0.75")):
            self.assertEqual(self.client.post(reverse("add_to_cart", args=[product.pk]), {"qty": quantity}).status_code, 302)
        checkout = self.client.get(reverse("buyer_checkout"))
        total = checkout.context["total"]
        response = self.client.post(reverse("buyer_checkout"), {"quote": checkout.context["quote"],
            "delivery_address": "Private handoff location", "delivery_area": "Accra", "delivery_phone": "0240000000", "delivery_landmark": "Demo"})
        self.assertEqual(response.status_code, 302)
        order = Order.objects.get(buyer=self.actors["BUYER"])
        self.assertEqual(order.total, total)
        self.assertEqual(list(order.items.order_by("product_id").values_list("line_total", flat=True)), [D("2.51"), D("6.00")])
        self.assertEqual(self.client.session["cart"], {})
        url = reverse("seller_order_detail", args=[order.pk])
        for index, user in enumerate((self.actors["SELLER"], self.second)):
            self.client.force_login(User.objects.get(pk=user.pk))
            page = self.client.get(url)
            self.assertEqual(len(page.context["seller_items"]), 1)
            for action in ("confirm", "qa_pending"):
                self.assertEqual(self.client.post(url, {"action": action}).status_code, 302)
            order.refresh_from_db()
            self.assertEqual(order.status, "CREATED" if index == 0 else "QA_PENDING")
        self.login("QA")
        review = reverse("qa_order_review", args=[order.pk])
        data = {"result": "APPROVED"}
        for item in order.items.all():
            data.update({f"approved_{item.pk}": str(item.qty_requested), f"condition_{item.pk}": "PASS"})
        self.client.post(review, data)
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_APPROVED")
        self.client.post(review, {"action": "pack", "packed": "yes"})
        self.login("ADMIN_STAFF")
        self.client.post(reverse("admin_order_detail", args=[order.pk]), {"action": "assign_driver", "driver_id": self.actors["DRIVER"].pk})
        assignment = DeliveryAssignment.objects.get(order=order)
        self.login("DRIVER")
        detail = reverse("driver_assignment_detail", args=[assignment.pk])
        self.assertNotContains(self.client.get(detail), "Private handoff location")
        for action in ("accept", "pickup", "out_for_delivery"):
            self.client.post(detail, {"action": action, "dispatch_version": "1", "package_verified": "yes"})
        self.assertContains(self.client.get(detail), "Private handoff location")
        stream = BytesIO()
        Image.new("RGB", (32, 32), "green").save(stream, "PNG")
        self.client.post(detail, {"action": "delivered", "dispatch_version": "1", "recipient": "BUYER", "handoff_confirmed": "yes",
            "proof_image": SimpleUploadedFile("handoff.png", stream.getvalue(), content_type="image/png")})
        order.refresh_from_db()
        self.assertEqual((order.status, order.total), ("DELIVERED", total))
        self.assertNotContains(self.client.get(detail), "Private handoff location")
        self.login("BUYER")
        self.assertContains(self.client.get(reverse("buyer_order_detail", args=[order.pk])), "Delivered")
        self.assertNotEqual(self.client.get(reverse("driver_delivery_proof", args=[assignment.pk])).status_code, 200)
        for product, stock in zip(self.products, (D("3.75"), D("3.25"))):
            product.refresh_from_db()
            self.assertEqual(product.available_qty, stock)
