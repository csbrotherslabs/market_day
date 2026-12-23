from core_app.tests.role_fixtures import fixture_role
from decimal import Decimal as D
from io import BytesIO
from tempfile import TemporaryDirectory
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from PIL import Image
from core_app.models import (Profile, Market, Category, CatalogProduct, Product, SellerProfile, SellerStore,
                             DriverProfile, QAProfile, Order, Dispute, AuditEvent, OrderItem)
from adminops_app.workspace import order_rows, directory_rows


def webp(color):
    stream=BytesIO()
    Image.new("RGB",(320,320),color).save(stream,"WEBP")
    return stream.getvalue()


class OperationsWorkspaceTests(TestCase):
    @classmethod
    def actor(cls, name, role):
        user=User.objects.create_user(username=name)
        fixture_role(user, role)
        return User.objects.get(pk=user.pk)

    @classmethod
    def setUpTestData(cls):
        cls.admin=cls.actor("ops-admin","ADMIN_STAFF")
        cls.buyer=cls.actor("ops-buyer","BUYER")
        cls.vendor=cls.actor("ops-seller","SELLER")
        cls.qa=cls.actor("ops-qa","QA")
        cls.driver=cls.actor("ops-driver","DRIVER")
        DriverProfile.objects.create(user=cls.driver)
        QAProfile.objects.create(user=cls.qa,region="Greater Accra")
        cls.market=Market.objects.create(name="Accra market",city="Accra",region="Greater Accra",country="GH")
        cls.category=Category.objects.create(name="Produce")
        cls.catalog=CatalogProduct.objects.create(name="Tomato",code="tomato",category=cls.category,unit="kg",active=True)
        cls.seller=SellerProfile.objects.create(user=cls.vendor,market=cls.market)
        cls.store=SellerStore.objects.create(seller=cls.seller,market=cls.market,name="Market shop")
        cls.product=Product.objects.create(seller=cls.seller,store=cls.store,catalog=cls.catalog,category=cls.category,
            name="Tomato",unit="kg",price=D("11"),discount_price=D("10"),available_qty=D("2.125"))

    def setUp(self):
        self.client.force_login(self.admin)
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings=override_settings(MEDIA_ROOT=self.tmp.name)
        settings.enable()
        self.addCleanup(settings.disable)

    def order(self,status="CREATED"):
        order=Order.objects.create(buyer=self.buyer,market=self.market,status=status,total=D("25"),
                                   delivery_address="Sensitive address",delivery_phone="Sensitive phone")
        OrderItem.objects.create(order=order,product=self.product,seller=self.seller,qty_requested=D("0.5"),
                                 unit_price=D("10"),line_total=D("5"),unit_snapshot="kg")
        return order

    def test_dashboard_real_metrics_and_order_queue(self):
        self.order("QA_PENDING")
        self.order("QA_APPROVED")
        delivered=self.order("DELIVERED")
        self.order("DISPUTED")
        Dispute.objects.create(order=delivered,opened_by=self.buyer,category="Order question",details="Support")
        response=self.client.get(reverse("admin_dashboard"))
        self.assertEqual(response.context["metrics"]["orders"],4)
        self.assertEqual(response.context["metrics"]["delivered"],{"count":1,"value":D("25")})
        self.assertEqual(response.context["metrics"]["open_cases"],1)
        self.assertEqual(response.context["metrics"]["available_drivers"],1)
        self.assertNotContains(response,"Sensitive address")
        self.assertIn("no-store",response.headers["Cache-Control"])
        page=self.client.get(reverse("admin_order_list"),{"queue":"inspection"})
        self.assertEqual(page.context["page"].paginator.count,1)
        self.assertEqual(page.context["page"][0].status,"QA_PENDING")

    def test_pagination_search_and_bounded_related_reads(self):
        for _ in range(23):
            self.order()
        response=self.client.get(reverse("admin_order_list"),{"q":"Accra"})
        self.assertEqual(len(response.context["page"]),20)
        self.assertEqual(response.context["page"].paginator.count,23)
        self.assertNotContains(response,"Sensitive phone")
        with self.assertNumQueries(1):
            rows=list(order_rows()[:20])
            for row in rows:
                _=row.buyer.username; _=row.market.name
        with self.assertNumQueries(1):
            rows=list(directory_rows("offers","","")[:20])
            for row in rows:
                _=row.approved_image; _=row.seller.user.username; _=row.store.name
        self.assertEqual(self.client.get(reverse("admin_order_list"),{"q":str(rows[0].pk)*50}).status_code,200)

    def test_directory_filters_and_read_only_people(self):
        response=self.client.get(reverse("admin_marketplace"),{"section":"offers","store":self.store.pk})
        self.assertContains(response,"10.00")
        self.assertEqual(response.context["page"].paginator.count,1)
        response=self.client.get(reverse("admin_user_list"),{"role":"DRIVER","status":"available"})
        self.assertEqual(response.context["page"].paginator.count,1)
        self.assertContains(self.client.get(reverse("admin_user_detail",args=[self.vendor.pk])),"Market shop")
        response=self.client.post(reverse("admin_user_detail",args=[self.buyer.pk]),{"role":"ADMIN_STAFF","is_active":"false"})
        self.assertEqual(response.status_code,405)
        self.buyer.refresh_from_db()
        self.assertTrue(self.buyer.is_active)
        self.assertEqual(Profile.objects.get(user=self.buyer).role,"BUYER")

    def test_catalog_exact_candidate_approval_and_revocation(self):
        self.catalog.image.save("tomato.webp",ContentFile(webp("red")))
        url=reverse("admin_catalog_detail",args=[self.catalog.pk])
        page=self.client.get(url)
        self.assertTrue(page.context["candidate_valid"])
        preview=self.client.get(reverse("admin_catalog_preview",args=[self.catalog.pk]))
        self.assertEqual(preview["Content-Type"],"image/webp")
        self.assertIn("no-store",preview.headers["Cache-Control"])
        self.assertFalse(self.catalog.image_approved)
        data={"action":"approve","reviewed":"yes","reason":"Correct tomato image","review_token":page.context["review_token"]}
        self.client.post(url,data)
        self.catalog.refresh_from_db();self.assertTrue(self.catalog.image_approved)
        self.client.post(url,data)
        self.assertEqual(AuditEvent.objects.filter(action="catalog.image.approve").count(),1)
        self.assertEqual(AuditEvent.objects.get(action="catalog.image.approve").reason,"Correct tomato image")
        page=self.client.get(url)
        self.client.post(url,{"action":"revoke","reviewed":"yes","reason":"Needs replacement","review_token":page.context["review_token"]})
        self.catalog.refresh_from_db();self.assertFalse(self.catalog.image_approved)
        self.product.refresh_from_db()
        self.assertEqual((self.product.price,self.product.discount_price,self.product.available_qty),(D("11"),D("10"),D("2.125")))
        self.assertTrue(self.catalog.active)

    def test_catalog_stale_or_invalid_candidate_rejected(self):
        self.catalog.image.save("tomato.webp",ContentFile(webp("red")))
        url=reverse("admin_catalog_detail",args=[self.catalog.pk])
        token=self.client.get(url).context["review_token"]
        with self.catalog.image.storage.open(self.catalog.image.name,"wb") as file:
            file.write(webp("blue"))
        self.client.post(url,{"action":"approve","reviewed":"yes","reason":"Stale","review_token":token})
        self.catalog.refresh_from_db();self.assertFalse(self.catalog.image_approved)
        self.catalog.image.save("invalid.webp",ContentFile(b"not a webp"))
        page=self.client.get(url)
        self.assertFalse(page.context["candidate_valid"])
        self.assertEqual(self.client.get(reverse("admin_catalog_preview",args=[self.catalog.pk])).status_code,404)
        self.client.post(url,{"action":"approve","reviewed":"yes","reason":"Invalid","review_token":page.context["review_token"]})
        self.assertFalse(AuditEvent.objects.filter(action="catalog.image.approve").exists())

    def test_support_case_transition_stale_and_final_notes(self):
        order=self.order("QA_PARTIAL")
        case=Dispute.objects.create(order=order,opened_by=self.buyer,category="Quality",details="Exception")
        url=reverse("admin_disputes")
        self.client.post(url,{"dispute_id":case.pk,"expected_status":"OPEN","status":"RESOLVED","resolution_notes":""})
        case.refresh_from_db();self.assertEqual(case.status,"OPEN")
        self.client.post(url,{"dispute_id":case.pk,"expected_status":"OPEN","status":"IN_REVIEW"})
        case.refresh_from_db();self.assertEqual(case.status,"IN_REVIEW")
        self.client.post(url,{"dispute_id":case.pk,"expected_status":"OPEN","status":"REJECTED","resolution_notes":"Stale"})
        case.refresh_from_db();self.assertEqual(case.status,"IN_REVIEW")
        self.client.post(url,{"dispute_id":case.pk,"expected_status":"IN_REVIEW","status":"RESOLVED","resolution_notes":"Reviewed with operations"})
        self.client.post(url,{"dispute_id":case.pk,"expected_status":"RESOLVED","status":"OPEN"})
        case.refresh_from_db();order.refresh_from_db()
        self.assertEqual((case.status,order.status,order.total),("RESOLVED","QA_PARTIAL",D("25")))
        self.assertEqual(AuditEvent.objects.filter(action="dispute.updated").count(),2)

    def test_ops_role_isolation_and_csrf(self):
        order=self.order()
        urls=[reverse("admin_dashboard"),reverse("admin_marketplace"),reverse("admin_user_list"),
              reverse("admin_audit"),reverse("admin_disputes"),reverse("admin_order_detail",args=[order.pk]),
              reverse("admin_catalog_detail",args=[self.catalog.pk]),reverse("admin_user_detail",args=[self.driver.pk])]
        for user in (self.buyer,self.vendor,self.qa,self.driver):
            self.client.force_login(user)
            for url in urls:
                self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(self.admin)
        strict=Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(reverse("admin_order_detail",args=[order.pk]),{"action":"cancel_order"}).status_code,403)

    def test_audit_read_only_and_cancel_guard(self):
        order=self.order()
        url=reverse("admin_order_detail",args=[order.pk])
        self.client.post(url,{"action":"cancel_order"})
        self.client.post(url,{"action":"cancel_order"})
        response=self.client.get(reverse("admin_audit"),{"q":"order.cancelled","target":"Order"})
        self.assertEqual(response.context["page"].paginator.count,1)
        self.assertContains(response,"order.cancelled")
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertEqual(self.client.post(reverse("admin_audit"),{"action":"delete"}).status_code,405)

    def test_order_status_snapshot_and_dispute_reason(self):
        order=self.order("QA_PENDING")
        url=reverse("admin_order_detail",args=[order.pk])
        self.client.post(url,{"action":"mark_disputed","expected_status":"CREATED","reason":"Stale form"})
        self.client.post(url,{"action":"mark_disputed","expected_status":"QA_PENDING"})
        order.refresh_from_db();self.assertEqual(order.status,"QA_PENDING")
        self.client.post(url,{"action":"mark_disputed","expected_status":"QA_PENDING","reason":"Inspection exception"})
        order.refresh_from_db();self.assertEqual(order.status,"DISPUTED")
        self.assertEqual(AuditEvent.objects.get(action="order.disputed").reason,"Inspection exception")


from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections, connections
from django.test import TransactionTestCase, skipUnlessDBFeature


class OperationsCaseConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_parallel_case_decisions_single_winner(self):
        staff=[OperationsWorkspaceTests.actor(f"ops-race-{i}","ADMIN_STAFF") for i in range(2)]
        buyer=User.objects.create_user(username="ops-race-buyer")
        order=Order.objects.create(buyer=buyer,status="QA_PARTIAL",total=D("20"))
        dispute=Dispute.objects.create(order=order,opened_by=buyer,category="Quality",details="Issue")
        barrier=Barrier(2)
        def decision(index):
            close_old_connections()
            try:
                client=Client()
                client.force_login(User.objects.get(pk=staff[index].pk))
                barrier.wait(timeout=10)
                return client.post(reverse("admin_disputes"),{"dispute_id":dispute.pk,"expected_status":"OPEN",
                    "status":["RESOLVED","REJECTED"][index],"resolution_notes":"Reviewed"}).status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(decision,range(2))),[302,302])
        dispute.refresh_from_db();order.refresh_from_db()
        self.assertIn(dispute.status,("RESOLVED","REJECTED"))
        self.assertEqual(order.status,"QA_PARTIAL")
        self.assertEqual(AuditEvent.objects.filter(action="dispute.updated").count(),1)
