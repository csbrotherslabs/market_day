from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal as D
from io import BytesIO
from uuid import uuid4
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image
from core_app.models import (Profile, QAProfile, Market, SellerProfile, SellerStore, Product, Order, OrderItem,
                             QAReport, QAInspectionEvidence, AuditEvent, DeliveryAssignment, DriverProfile)
from qa_app.workspace import queue


class QAWorkspaceTests(TestCase):
    @classmethod
    def actor(cls, name, role, *, region="Greater Accra"):
        user = User.objects.create_user(username=name)
        fixture_role(user, role, region=region)
        return User.objects.get(pk=user.pk)

    @classmethod
    def setUpTestData(cls):
        cls.qa = cls.actor("inspector", "QA")
        cls.peer = cls.actor("packer", "QA")
        cls.outside = cls.actor("remote-inspector", "QA", region="Ashanti")
        cls.buyer = cls.actor("qa-buyer", "BUYER")
        cls.admin = cls.actor("qa-operations", "ADMIN_STAFF")
        cls.driver = cls.actor("qa-driver", "DRIVER")
        DriverProfile.objects.create(user=cls.driver)
        seller = cls.actor("qa-seller", "SELLER")
        cls.market = Market.objects.create(name="Accra market", city="Accra", region="Greater Accra", country="GH")
        cls.remote = Market.objects.create(name="Kumasi market", city="Kumasi", region="Ashanti", country="GH")
        for actor, region in [(cls.qa, cls.market.region), (cls.peer, cls.market.region), (cls.outside, cls.remote.region)]:
            QAProfile.objects.create(user=actor, region=region)
        cls.seller = SellerProfile.objects.create(user=seller, market=cls.market)
        store = SellerStore.objects.create(name="Green stall", market=cls.market, seller=cls.seller)
        cls.product = Product.objects.create(seller=cls.seller, store=store, name="Tomatoes", unit="kg",
                                             price=D("12"), available_qty=D("3"))

    def setUp(self):
        self.client.force_login(self.qa)

    def order(self, market=None, status="QA_PENDING", qty="0.75", unit="kg", legacy=False):
        order = Order.objects.create(buyer=self.buyer, market=market or self.market, status=status,
                                     checkout_key=None if legacy else uuid4(), total=D("24"),
                                     delivery_address="Private street", delivery_phone="Private phone")
        item = OrderItem.objects.create(order=order, seller=self.seller, product=self.product,
            unit_snapshot=unit, qty_requested=D(qty), reserved_qty=D(qty), unit_price=D("12"),
            line_total=D("9"), seller_stage="READY")
        return order, item

    def url(self, order):
        return reverse("qa_order_review", args=[order.pk])

    def data(self, item, result="APPROVED", amount="0.75", condition="PASS", **extra):
        return {"result":result, f"approved_{item.pk}":amount, f"condition_{item.pk}":condition, **extra}

    def test_regional_queue_scope_pagination_and_privacy(self):
        for _ in range(21):
            self.order()
        remote, _ = self.order(self.remote)
        not_ready, _ = self.order(status="SELLER_CONFIRMED")
        legacy, _ = self.order(status="SELLER_CONFIRMED", legacy=True)
        page = self.client.get(reverse("qa_dashboard"))
        self.assertEqual(page.context["metrics"]["inspect"], 22)
        self.assertEqual(len(page.context["page"]), 20)
        self.assertNotContains(page, "Private street")
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertEqual(self.client.get(self.url(remote)).status_code, 404)
        self.assertEqual(self.client.get(self.url(not_ready)).status_code, 404)
        self.assertEqual(self.client.get(self.url(legacy)).status_code, 200)
        with self.assertNumQueries(1):
            self.assertEqual(len(list(queue(self.qa, "inspect", "")[:20])), 20)

    def test_full_inspection_requires_separate_pack_and_operations_gate(self):
        order, item = self.order()
        self.assertRedirects(self.client.post(self.url(order), self.data(item)), self.url(order))
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_APPROVED")
        self.assertTrue(self.client.get(self.url(order)).context["can_pack"])
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_order_detail", args=[order.pk]), {"action":"assign_driver","driver_id":self.driver.pk})
        self.assertFalse(DeliveryAssignment.objects.filter(order=order).exists())
        self.client.force_login(self.peer)
        self.assertEqual(self.client.get(reverse("qa_dashboard"), {"status":"pack"}).context["page"].paginator.count, 1)
        self.client.post(self.url(order), {"action":"pack"})
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_APPROVED")
        self.client.post(self.url(order), {"action":"pack","packed":"yes"})
        self.client.post(self.url(order), {"action":"pack","packed":"yes"})
        order.refresh_from_db()
        report = QAReport.objects.get(order=order)
        self.assertEqual((order.status,report.packed_by_id),("DRIVER_PENDING_ASSIGNMENT",self.peer.pk))
        self.assertIsNotNone(report.packed_at)
        self.assertEqual(AuditEvent.objects.filter(action="order.qa.packed",target_id=str(order.pk)).count(),1)
        self.assertEqual(list(order.tracking_events.order_by("pk").values_list("status",flat=True)),["QA_APPROVED","DRIVER_PENDING_ASSIGNMENT"])
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_order_detail", args=[order.pk]), {"action":"assign_driver","driver_id":self.driver.pk})
        self.assertTrue(DeliveryAssignment.objects.filter(order=order).exists())

    def test_bad_measurement_and_condition_fail_atomically(self):
        order, item = self.order()
        for amount,condition,result in [("-1","PASS","APPROVED"),("0.7501","PASS","APPROVED"),
            ("0.8","PASS","APPROVED"),("NaN","PASS","APPROVED"),("0.75","","APPROVED"),
            ("0.75","FAIL","APPROVED"),("0.75","PARTIAL","APPROVED"),("0","PASS","REJECTED"),
            ("0.25","PASS","APPROVED"),("0.25","PASS","PARTIAL")]:
            response = self.client.post(self.url(order),self.data(item,result,amount,condition))
            self.assertEqual(response.status_code,200)
            self.assertFalse(QAReport.objects.filter(order=order).exists())
        item.refresh_from_db()
        self.assertIsNone(item.qty_approved)
        self.assertEqual(item.qa_condition,"")

    def test_partial_and_rejected_keep_reserved_stock_and_original_money(self):
        for result,amount,condition in [("PARTIAL","0.625","PARTIAL"),("REJECTED","0","FAIL")]:
            order,item = self.order()
            self.client.post(self.url(order),self.data(item,result,amount,condition,notes="Quality exception"))
            item.refresh_from_db()
            order.refresh_from_db()
            self.assertEqual((order.status,order.total,item.qty_requested,item.qty_approved,item.reserved_qty,item.line_total),
                             ("QA_"+result,D("24"),D("0.75"),D(amount),D("0.75"),D("9")))
            self.client.post(self.url(order),{"action":"pack","packed":"yes"})
            self.assertIsNone(QAReport.objects.get(order=order).packed_at)
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_qty,D("3"))
        self.assertEqual(self.client.get(reverse("qa_dashboard"),{"status":"exceptions"}).context["page"].paginator.count,2)

    def test_counted_and_unknown_historical_units_are_not_fractional(self):
        for unit in ("piece",""):
            order,item = self.order(qty="2",unit=unit,legacy=True)
            self.client.post(self.url(order),self.data(item,"PARTIAL","0.5","PASS",notes="Short"))
            self.assertFalse(QAReport.objects.filter(order=order).exists())
            self.client.post(self.url(order),self.data(item,"PARTIAL","1","PASS",notes="Short"))
            item.refresh_from_db()
            self.assertEqual((item.qty_approved,item.unit_snapshot),(D("1"),unit))

    def test_private_photo_sanitized_and_access_scoped(self):
        order,item = self.order()
        buffer = BytesIO()
        Image.new("RGB",(1400,800),"green").save(buffer,"JPEG")
        upload = SimpleUploadedFile("evidence.jpg",buffer.getvalue(),content_type="image/jpeg")
        self.client.post(self.url(order),self.data(item,photo=upload))
        url = reverse("qa_inspection_photo",args=[order.pk])
        photo = self.client.get(url)
        self.assertEqual(photo.status_code,200)
        self.assertEqual(photo["Content-Type"],"image/webp")
        self.assertIn("no-store",photo.headers["Cache-Control"])
        with Image.open(BytesIO(photo.content)) as image:
            self.assertEqual(image.format,"WEBP")
            self.assertLessEqual(max(image.size),1280)
            self.assertFalse(image.getexif())
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(url).status_code,404)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin_qa_photo",args=[order.pk])).status_code,200)

    def test_invalid_evidence_and_repeated_submission(self):
        order,item = self.order()
        bad = SimpleUploadedFile("fake.jpg",b"not an image",content_type="image/jpeg")
        self.client.post(self.url(order),self.data(item,photo=bad))
        self.assertFalse(QAReport.objects.filter(order=order).exists())
        self.assertFalse(QAInspectionEvidence.objects.exists())
        self.client.post(self.url(order),self.data(item))
        self.client.post(self.url(order),self.data(item,"REJECTED","0","FAIL",notes="Replay"))
        self.assertEqual(QAReport.objects.filter(order=order).count(),1)
        item.refresh_from_db()
        self.assertEqual(item.qty_approved,D("0.75"))

    def test_legacy_reports_not_fabricated_and_inactive_scope(self):
        order,item = self.order(status="QA_APPROVED",legacy=True)
        item.qty_approved=item.qty_requested
        item.save(update_fields=["qty_approved"])
        report = QAReport.objects.create(order=order,qa_user=self.qa,result="APPROVED")
        self.assertFalse(self.client.get(self.url(order)).context["can_pack"])
        self.client.post(self.url(order),{"action":"pack","packed":"yes"})
        report.refresh_from_db()
        self.assertIsNone(report.packed_at)
        self.assertEqual(self.client.get(reverse("qa_dashboard"),{"status":"pack"}).context["page"].paginator.count,0)
        QAProfile.objects.filter(user=self.qa).update(active=False)
        self.assertEqual(self.client.get(self.url(order)).status_code,404)


from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections, connections
from django.test import Client, TransactionTestCase, skipUnlessDBFeature


class QAPackConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update", "has_select_for_update_of")
    def test_two_packers_release_once(self):
        market = Market.objects.create(name="Race market", city="Accra", region="Greater Accra", country="GH")
        actors = [QAWorkspaceTests.actor(f"race-qa-{i}", "QA") for i in range(2)]
        for actor in actors:
            QAProfile.objects.create(user=actor, region=market.region)
        buyer = User.objects.create_user(username="qa-race-buyer")
        seller = SellerProfile.objects.create(user=User.objects.create_user(username="qa-race-seller"))
        product = Product.objects.create(seller=seller, name="Tomatoes", unit="kg", price=D("12"))
        order = Order.objects.create(buyer=buyer, market=market, status="QA_APPROVED")
        OrderItem.objects.create(order=order, seller=seller, product=product, qty_requested=D("0.75"),
            qty_approved=D("0.75"), qa_condition="PASS", unit_snapshot="kg", unit_price=D("12"), line_total=D("9"))
        QAReport.objects.create(order=order, qa_user=actors[0], result="APPROVED")
        barrier = Barrier(2)
        url = reverse("qa_order_review", args=[order.pk])

        def pack(actor_id):
            close_old_connections()
            try:
                client = Client()
                client.force_login(User.objects.get(pk=actor_id))
                barrier.wait(timeout=10)
                return client.post(url, {"action":"pack","packed":"yes"}).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(pack, [actor.pk for actor in actors]))
        self.assertTrue(all(code in (302,404) for code in responses))
        self.assertIn(302,responses)
        order.refresh_from_db()
        self.assertEqual(order.status,"DRIVER_PENDING_ASSIGNMENT")
        self.assertIsNotNone(QAReport.objects.get(order=order).packed_at)
        self.assertEqual(AuditEvent.objects.filter(action="order.qa.packed",target_id=str(order.pk)).count(),1)
        self.assertEqual(order.tracking_events.filter(status="DRIVER_PENDING_ASSIGNMENT").count(),1)
