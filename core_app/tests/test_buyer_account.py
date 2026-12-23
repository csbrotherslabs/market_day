from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal
from io import BytesIO
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.models import User
from django.db import transaction
from django.test import Client, TestCase
from django.urls import reverse
from buyers_app.purchases import history_query
from core_app.models import (DeliveryAssignment, DriverProfile, Dispute, Market, Order, OrderItem,
    OrderTrackingEvent, Product, Profile, QAProfile, Rating, SellerProfile, SellerStore)
from core_app.ordering import cart_lines, issue_quote, place_order, seller_transition

D = Decimal


class BuyerAccountTests(TestCase):
    @classmethod
    def actor(cls, name, role):
        user = User.objects.create_user(username=name)
        fixture_role(user, role)
        return User.objects.get(pk=user.pk)

    @classmethod
    def setUpTestData(cls):
        cls.buyer = cls.actor("account-buyer", "BUYER")
        cls.other = cls.actor("other-buyer", "BUYER")
        cls.vendor = cls.actor("account-seller", "SELLER")
        cls.qa = cls.actor("account-qa", "QA")
        cls.admin = cls.actor("account-admin", "ADMIN_STAFF")
        cls.driver = cls.actor("account-driver", "DRIVER")
        DriverProfile.objects.create(user=cls.driver)
        cls.market = Market.objects.create(name="Demo market", city="Accra", region="Greater Accra", country="GH")
        QAProfile.objects.create(user=cls.qa, region=cls.market.region)
        cls.seller = SellerProfile.objects.create(user=cls.vendor, market=cls.market)
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Fresh shop")
        cls.product = Product.objects.create(seller=cls.seller, store=cls.store, name="Tomatoes", unit="kg",
            price=D("10.02"), available_qty=D("4"))

    def setUp(self):
        self.client.force_login(User.objects.get(pk=self.buyer.pk))

    def create_order(self):
        cart = {str(self.product.pk): "0.25"}
        items, _, _, total = cart_lines(cart)
        return place_order(self.buyer, cart, issue_quote(self.buyer, items, total), "Demo street", "", "123")[0]

    def login(self, user):
        self.client.force_login(User.objects.get(pk=user.pk))

    def test_account_history_search_pagination_and_scope(self):
        for _ in range(10):
            order = Order.objects.create(buyer=self.buyer, market=self.market, status="DELIVERED")
            OrderItem.objects.create(order=order, seller=self.seller, product=self.product, qty_requested=1,
                unit_price=D("10.02"), line_total=D("10.02"))
        other = Order.objects.create(buyer=self.other, market=self.market, status="DELIVERED")
        page = self.client.get(reverse("buyer_orders"), {"status": "delivered", "q": "Tomatoes"})
        self.assertEqual(page.context["page_obj"].paginator.count, 10)
        self.assertEqual(len(page.context["orders"]), 8)
        self.assertContains(page, "Tomatoes")
        self.assertNotContains(page, f"Order #{other.pk}<")
        page2 = self.client.get(reverse("buyer_orders"), {"status": "delivered", "page": 2})
        self.assertEqual(len(page2.context["orders"]), 2)
        with self.assertNumQueries(2):
            self.assertEqual(len(list(history_query(self.buyer, "all", "")[:8])), 8)
        dashboard = self.client.get(reverse("buyer_dashboard"))
        self.assertEqual(dashboard.context["counts"]["delivered"], 10)
        self.assertIn("no-store", dashboard.headers["Cache-Control"])

    def test_event_history_and_legacy_no_fabrication(self):
        order = self.create_order()
        with transaction.atomic():
            locked = Order.objects.select_for_update().get(pk=order.pk)
            seller_transition(locked, self.seller, "confirm")
            seller_transition(locked, self.seller, "confirm")
            seller_transition(locked, self.seller, "qa_pending")
        self.assertEqual(list(order.tracking_events.order_by("pk").values_list("status", flat=True)),
                         ["CREATED", "SELLER_CONFIRMED", "QA_PENDING"])
        page = self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.assertContains(page, "Tracking history")
        self.assertEqual(len(page.context["timeline"]), 3)
        legacy = Order.objects.create(buyer=self.buyer, status="DELIVERED", total=D("20"))
        page = self.client.get(reverse("buyer_order_detail", args=[legacy.pk]))
        self.assertContains(page, "Detailed tracking history is not recorded")
        self.assertEqual(page.context["timeline"], [])
        self.assertContains(page, "GH₵20.00")

    def test_qa_admin_driver_lifecycle_and_replay(self):
        order = self.create_order()
        with transaction.atomic():
            seller_transition(order, self.seller, "confirm")
            seller_transition(order, self.seller, "qa_pending")
        item = order.items.get()
        self.login(self.qa)
        self.client.post(reverse("qa_order_review", args=[order.pk]), {"result": "APPROVED", f"approved_{item.pk}": "0.25", f"condition_{item.pk}": "PASS"})
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_APPROVED")
        self.client.post(reverse("qa_order_review", args=[order.pk]), {"action": "pack", "packed": "yes"})
        self.login(self.admin)
        self.client.post(reverse("admin_order_detail", args=[order.pk]), {"action": "assign_driver", "driver_id": self.driver.pk})
        assignment = DeliveryAssignment.objects.get(order=order)
        url = reverse("driver_assignment_detail", args=[assignment.pk])
        self.login(self.driver)
        self.client.post(url, {"action": "delivered", "dispatch_version": "1"})
        order.refresh_from_db()
        self.assertEqual(order.status, "DRIVER_ASSIGNED")
        for action in ("accept", "pickup", "out_for_delivery"):
            self.client.post(url, {"action": action, "dispatch_version": "1", "package_verified": "yes"})
        photo = BytesIO()
        Image.new("RGB", (30, 30), "green").save(photo, "PNG")
        self.client.post(url, {"action": "delivered", "dispatch_version": "1", "recipient": "BUYER",
            "handoff_confirmed": "yes", "proof_image": SimpleUploadedFile("package.png", photo.getvalue(), content_type="image/png")})
        for action in ("delivered", "decline"):
            self.client.post(url, {"action": action, "dispatch_version": "1"})
        order.refresh_from_db()
        self.assertEqual(order.status, "DELIVERED")
        self.assertEqual(list(order.tracking_events.order_by("pk").values_list("status", flat=True)),
            ["CREATED", "SELLER_CONFIRMED", "QA_PENDING", "QA_APPROVED", "DRIVER_PENDING_ASSIGNMENT", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED"])
        self.login(self.buyer)
        self.assertContains(self.client.get(reverse("buyer_order_detail", args=[order.pk])), "Delivered")

    def test_cancellation_is_request_only_and_ops_releases_once(self):
        order = self.create_order()
        url = reverse("request_cancellation", args=[order.pk])
        for _ in range(2):
            self.client.post(url, {"details": "Change of plans"})
        self.assertEqual(Dispute.objects.filter(order=order).count(), 1)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((order.status, self.product.available_qty), ("CREATED", D("3.75")))
        self.assertContains(self.client.get(reverse("buyer_order_detail", args=[order.pk])), "Cancellation requested")
        self.login(self.admin)
        ops = reverse("admin_order_detail", args=[order.pk])
        self.client.post(ops, {"action": "cancel_order"})
        self.client.post(ops, {"action": "cancel_order"})
        self.product.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((order.status, self.product.available_qty), ("CANCELLED", D("4")))
        self.assertEqual(order.tracking_events.filter(status="CANCELLED").count(), 1)

    def test_support_preserves_status_and_blocks_duplicate(self):
        order = self.create_order()
        url = reverse("create_dispute", args=[order.pk])
        for _ in range(2):
            self.client.post(url, {"category": "Order question", "details": "Question"})
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
        self.assertEqual(Dispute.objects.filter(order=order).count(), 1)
        self.assertEqual(self.client.get(reverse("buyer_orders"), {"status": "issues"}).context["page_obj"].paginator.count, 1)
        with transaction.atomic():
            seller_transition(order, self.seller, "confirm")
            seller_transition(order, self.seller, "qa_pending")
        response = self.client.post(reverse("request_cancellation", args=[order.pk]), {"details": "Too late"})
        self.assertContains(response, "Cancellation is no longer available")
        self.assertEqual(Dispute.objects.filter(order=order).count(), 1)

    def test_rating_validation_and_owner_scope(self):
        order = self.create_order()
        url = reverse("create_rating", args=[order.pk])
        self.assertContains(self.client.post(url, {"score": "5"}), "after delivery")
        legacy = Order.objects.create(buyer=self.buyer, status="DELIVERED")
        url = reverse("create_rating", args=[legacy.pk])
        self.assertEqual(self.client.post(url, {"score": "99"}).status_code, 200)
        self.assertFalse(Rating.objects.exists())
        self.client.post(url, {"score": "4", "comment": "Good"})
        self.client.post(url, {"score": "2", "comment": "Duplicate"})
        self.assertEqual(Rating.objects.get(order=legacy).score, 4)
        self.login(self.other)
        for name in ("buyer_order_detail", "create_dispute", "request_cancellation", "create_rating"):
            self.assertEqual(self.client.get(reverse(name, args=[order.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse(name, args=[order.pk]), {}).status_code, 404)

    def test_customer_actions_csrf_and_no_get_mutation(self):
        order = self.create_order()
        client = Client(enforce_csrf_checks=True)
        client.force_login(User.objects.get(pk=self.buyer.pk))
        url = reverse("request_cancellation", args=[order.pk])
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.post(url, {"details": "Cancel"}).status_code, 403)
        self.assertFalse(Dispute.objects.exists())
