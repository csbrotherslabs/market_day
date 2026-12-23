from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal as D
from io import BytesIO
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image
from core_app.models import (Profile, DriverProfile, Market, Order, OrderItem, Product, SellerProfile,
                             QAReport, DeliveryAssignment, DeliveryEvidence, DeliveryIncident, AuditEvent)
from django.utils import timezone
from drivers_app.workspace import assignment_queue


def photo():
    stream = BytesIO()
    Image.new("RGB", (1400, 800), "green").save(stream, "JPEG")
    return SimpleUploadedFile("proof.jpg", stream.getvalue(), content_type="image/jpeg")


class DriverWorkspaceTests(TestCase):
    @classmethod
    def actor(cls, name, role):
        user = User.objects.create_user(username=name)
        fixture_role(user, role)
        return User.objects.get(pk=user.pk)

    @classmethod
    def setUpTestData(cls):
        cls.driver = cls.actor("driver-one", "DRIVER")
        cls.peer = cls.actor("driver-two", "DRIVER")
        cls.admin = cls.actor("driver-operations", "ADMIN_STAFF")
        cls.buyer = cls.actor("driver-buyer", "BUYER")
        cls.qa = cls.actor("driver-qa", "QA")
        seller = cls.actor("driver-seller", "SELLER")
        cls.seller = SellerProfile.objects.create(user=seller)
        cls.product = Product.objects.create(seller=cls.seller, name="Rice", unit="kg", price=D("12"), available_qty=D("3"))
        cls.market = Market.objects.create(name="Accra market", city="Accra", region="Greater Accra", country="GH")
        for driver in (cls.driver, cls.peer):
            DriverProfile.objects.create(user=driver)

    def setUp(self):
        self.client.force_login(self.driver)

    def make_order(self, status="DRIVER_ASSIGNED", driver=None, assigned_status="ASSIGNED", ready=True):
        order = Order.objects.create(buyer=self.buyer, market=self.market, status=status, total=D("24"),
            delivery_address="Private address", delivery_phone="Private phone", delivery_landmark="Private landmark")
        item = OrderItem.objects.create(order=order, seller=self.seller, product=self.product, qty_requested=D("0.75"),
            qty_approved=D("0.75"), qa_condition="PASS", unit_snapshot="kg", unit_price=D("12"), line_total=D("9"),
            reserved_qty=D("0.75"))
        QAReport.objects.create(order=order, qa_user=self.qa, result="APPROVED",
                                packed_at=timezone.now() if ready else None, packed_by=self.qa if ready else None)
        assignment = DeliveryAssignment.objects.create(order=order, driver=driver or self.driver, status=assigned_status)
        return order, item, assignment

    def url(self, assignment):
        return reverse("driver_assignment_detail", args=[assignment.pk])

    def post(self, assignment, action, **data):
        return self.client.post(self.url(assignment), {"action":action, "dispatch_version":str(assignment.dispatch_version), **data})

    def current(self, order, assignment, os, ass):
        order.refresh_from_db(); assignment.refresh_from_db()
        self.assertEqual((order.status,assignment.status),(os,ass))

    def test_owner_scope_and_contact_minimization(self):
        order,_,ass = self.make_order()
        other,_,foreign = self.make_order(driver=self.peer)
        response = self.client.get(reverse("driver_dashboard"))
        self.assertEqual(response.context["metrics"]["new"],1)
        self.assertNotContains(response,"Private address")
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertNotContains(self.client.get(self.url(ass)),"Private phone")
        self.assertEqual(self.client.get(self.url(foreign)).status_code,404)
        self.assertEqual(self.post(foreign,"accept").status_code,404)
        self.post(ass,"accept")
        response = self.client.get(self.url(ass))
        self.assertContains(response,"Private address")
        self.assertContains(response,"Private landmark")
        self.assertContains(response,"Private phone")
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(self.url(ass)).status_code,302)

    def test_pickup_and_handoff_enforced(self):
        order,item,ass = self.make_order()
        self.post(ass,"out_for_delivery")
        self.current(order,ass,"DRIVER_ASSIGNED","ASSIGNED")
        self.post(ass,"accept")
        self.post(ass,"out_for_delivery")
        self.post(ass,"pickup")
        self.current(order,ass,"DRIVER_ASSIGNED","ACCEPTED")
        self.assertIsNone(ass.picked_up_at)
        self.post(ass,"pickup",package_verified="yes")
        ass.refresh_from_db(); stamp=ass.picked_up_at
        self.assertIsNotNone(stamp)
        self.post(ass,"pickup",package_verified="yes")
        ass.refresh_from_db(); self.assertEqual(ass.picked_up_at,stamp)
        self.post(ass,"out_for_delivery")
        self.current(order,ass,"OUT_FOR_DELIVERY","ACCEPTED")
        self.post(ass,"delivered",recipient="BUYER",handoff_confirmed="yes")
        self.current(order,ass,"OUT_FOR_DELIVERY","ACCEPTED")
        self.post(ass,"delivered",recipient="BUYER",handoff_confirmed="yes",proof_image=photo())
        self.current(order,ass,"DELIVERED","COMPLETED")
        self.assertEqual(ass.handoff_recipient,"BUYER")
        self.assertNotContains(self.client.get(self.url(ass)),"Private phone")
        self.post(ass,"delivered",recipient="BUYER",handoff_confirmed="yes",proof_image=photo())
        self.assertEqual(DeliveryEvidence.objects.filter(assignment=ass).count(),1)
        self.assertEqual(order.tracking_events.filter(status="DELIVERED").count(),1)
        self.assertEqual(AuditEvent.objects.filter(action="delivery.delivered",target_id=str(ass.pk)).count(),1)
        item.refresh_from_db()
        self.assertEqual((order.total,item.line_total,item.reserved_qty),(D("24"),D("9"),D("0.75")))

    def test_reject_unpacked_modern_order(self):
        order,_,ass=self.make_order(ready=False)
        self.post(ass,"accept")
        self.post(ass,"pickup",package_verified="yes")
        ass.refresh_from_db()
        self.assertIsNone(ass.picked_up_at)

    def test_private_photo_and_invalid_upload_atomicity(self):
        order,_,ass=self.make_order(status="OUT_FOR_DELIVERY",assigned_status="ACCEPTED")
        bad=SimpleUploadedFile("fake.jpg",b"fake",content_type="image/jpeg")
        self.post(ass,"delivered",recipient="BUYER",handoff_confirmed="yes",proof_image=bad)
        self.current(order,ass,"OUT_FOR_DELIVERY","ACCEPTED")
        self.assertFalse(DeliveryEvidence.objects.exists())
        self.post(ass,"delivered",recipient="AUTHORIZED",handoff_confirmed="yes",proof_image=photo())
        url=reverse("driver_delivery_proof",args=[ass.pk])
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertIn("no-store",response.headers["Cache-Control"])
        with Image.open(BytesIO(response.content)) as image:
            self.assertEqual(image.format,"WEBP")
            self.assertLessEqual(max(image.size),1280)
            self.assertFalse(image.getexif())
        self.client.force_login(self.peer)
        self.assertEqual(self.client.get(url).status_code,404)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin_delivery_proof",args=[order.pk])).status_code,200)

    def test_decline_reassignment_and_stale_token(self):
        order,_,ass=self.make_order()
        self.post(ass,"decline",reason="UNAVAILABLE")
        self.current(order,ass,"DRIVER_PENDING_ASSIGNMENT","DECLINED")
        self.assertEqual(DeliveryIncident.objects.filter(driver=self.driver).count(),1)
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_order_detail",args=[order.pk]),{"action":"assign_driver","driver_id":self.driver.pk})
        self.current(order,ass,"DRIVER_ASSIGNED","ASSIGNED")
        self.assertEqual(ass.dispatch_version,2)
        self.client.force_login(self.driver)
        self.client.post(self.url(ass),{"action":"accept","dispatch_version":"1"})
        self.current(order,ass,"DRIVER_ASSIGNED","ASSIGNED")
        self.post(ass,"decline",reason="VEHICLE")
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_order_detail",args=[order.pk]),{"action":"assign_driver","driver_id":self.peer.pk})
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(self.url(ass)).status_code,404)
        self.assertEqual(self.client.get(reverse("driver_dashboard"),{"section":"incidents"}).context["page"].paginator.count,2)

    def test_exception_stops_delivery_no_automatic_stock_or_refund(self):
        order,item,ass=self.make_order(status="OUT_FOR_DELIVERY",assigned_status="ACCEPTED")
        self.post(ass,"exception",reason="OTHER")
        self.current(order,ass,"OUT_FOR_DELIVERY","ACCEPTED")
        self.post(ass,"exception",reason="RECIPIENT",notes="No response")
        self.current(order,ass,"DISPUTED","EXCEPTION")
        self.post(ass,"delivered",recipient="BUYER",handoff_confirmed="yes",proof_image=photo())
        self.current(order,ass,"DISPUTED","EXCEPTION")
        self.assertNotContains(self.client.get(self.url(ass)),"Private address")
        self.assertEqual(DeliveryIncident.objects.filter(assignment=ass).count(),1)
        item.refresh_from_db(); self.assertEqual(item.reserved_qty,D("0.75"))
        self.product.refresh_from_db(); self.assertEqual(self.product.available_qty,D("3"))
        self.assertEqual(order.total,D("24"))

    def test_availability_and_inactive_profile(self):
        order,_,ass=self.make_order()
        self.client.post(reverse("driver_profile_setup"),{"vehicle_type":"Bike","license_id":"ABC","region":"Accra","availability":"unavailable"})
        self.assertFalse(DriverProfile.objects.get(user=self.driver).available)
        self.post(ass,"accept")
        self.current(order,ass,"DRIVER_ASSIGNED","ACCEPTED")
        pending=Order.objects.create(buyer=self.buyer,market=self.market,status="DRIVER_PENDING_ASSIGNMENT")
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_order_detail",args=[pending.pk]),{"action":"assign_driver","driver_id":self.driver.pk})
        self.assertFalse(DeliveryAssignment.objects.filter(order=pending).exists())
        DriverProfile.objects.filter(user=self.driver).update(active=False)
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(self.url(ass)).status_code,404)
        self.client.post(reverse("driver_profile_setup"),{"availability":"available"})
        self.assertFalse(DriverProfile.objects.get(user=self.driver).available)

    def test_pagination_and_legacy_history(self):
        for _ in range(21):
            self.make_order()
        legacy,_,ass=self.make_order(status="DELIVERED",assigned_status="COMPLETED")
        dashboard=self.client.get(reverse("driver_dashboard"))
        self.assertEqual(dashboard.context["page"].paginator.count,21)
        self.assertEqual(len(dashboard.context["page"]),20)
        with self.assertNumQueries(1):
            self.assertEqual(len(list(assignment_queue(self.driver,"active")[:20])),20)
        self.assertContains(self.client.get(self.url(ass)),"Private proof not recorded")
        self.assertFalse(DeliveryEvidence.objects.filter(assignment=ass).exists())
        self.assertNotContains(self.client.get(self.url(ass)),"Private address")


from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections, connections
from django.test import Client, TransactionTestCase, skipUnlessDBFeature


class DeliveryCompletionConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update", "has_select_for_update_of")
    def test_concurrent_completion_one_proof_and_event(self):
        driver=DriverWorkspaceTests.actor("delivery-race-driver","DRIVER")
        DriverProfile.objects.create(user=driver)
        buyer=User.objects.create_user(username="delivery-race-buyer")
        order=Order.objects.create(buyer=buyer,status="OUT_FOR_DELIVERY")
        assignment=DeliveryAssignment.objects.create(order=order,driver=driver,status="ACCEPTED")
        barrier=Barrier(2)
        url=reverse("driver_assignment_detail",args=[assignment.pk])

        def attempt(_):
            close_old_connections()
            try:
                client=Client()
                client.force_login(User.objects.get(pk=driver.pk))
                barrier.wait(timeout=10)
                return client.post(url,{"action":"delivered","dispatch_version":"1","recipient":"BUYER",
                    "handoff_confirmed":"yes","proof_image":photo()}).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(attempt,range(2))),[302,302])
        order.refresh_from_db()
        self.assertEqual(order.status,"DELIVERED")
        self.assertEqual(DeliveryEvidence.objects.filter(assignment=assignment).count(),1)
        self.assertEqual(order.tracking_events.filter(status="DELIVERED").count(),1)
