"""Targeted F verification; reuse genuine MD6 fulfillment and E GPS fixture."""
from uuid import uuid4
from django.test import TestCase, override_settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction, IntegrityError
from django.urls import reverse
from core_app import logistics, delivery_tracking as tracking, custody
from core_app.models import DeliveryCommunication, Market, Order
from core_app.tests import test_md7_tracking as e
from core_app.tests.test_procurement_workspace import login
from core_app.tests.test_procurement_spending import staff


@override_settings(MD7_TRACKING_REDIS_URL="redis://synthetic.invalid/0")
class LogisticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        e.TrackingTests.setUpTestData.__func__(cls)

    def setUp(self):
        e.TrackingTests.setUp(self)
        e.TrackingTests.depart(self)

    def send(self, actor, role, code, key=None, **kwargs):
        return logistics.send_message(actor,self.order.pk,role=role,code=code,key=key or uuid4(),
            version=kwargs.get("version",self.dispatch.version),dispatch_id=kwargs.get("dispatch_id",self.dispatch.pk))

    def test_message_scope_replay_rate_and_immutability(self):
        buyer=self.order.buyer
        key=uuid4()
        msg,created=self.send(buyer,"BUYER","READY",key)
        self.assertTrue(created)
        self.assertEqual(self.send(buyer,"BUYER","READY",key),(msg,False))
        for code in ("ON_WAY","CONTACT_SUPPORT","free text"):
            with self.assertRaises(ValidationError):
                self.send(buyer,"BUYER",code)
        with self.assertRaises(PermissionDenied):
            self.send(self.other,"DRIVER","ON_WAY")
        with self.assertRaises(ValidationError):
            self.send(self.driver,"DRIVER","ON_WAY",version=99)
        driver_msg,_=self.send(self.driver,"DRIVER","ON_WAY")
        self.assertEqual(logistics.communication_panel(buyer,self.order,"BUYER")["messages"].count(),2)
        if connection.vendor=="postgresql":
            with self.assertRaises(IntegrityError),transaction.atomic():
                DeliveryCommunication.objects.filter(pk=driver_msg.pk).update(code="CONTACT_SUPPORT")
            with self.assertRaises(IntegrityError),transaction.atomic():
                DeliveryCommunication.objects.create(dispatch=self.dispatch,sender=self.other,role="DRIVER",code="ON_WAY",key=uuid4())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"OUT_FOR_DELIVERY")

    def test_buyer_and_driver_pages_and_hold(self):
        buyer=self.order.buyer
        login(self.client,buyer)
        url=reverse("buyer_live_tracking",args=[self.order.pk])
        response=self.client.get(url)
        self.assertContains(response,"md7-destination")
        self.assertContains(response,"Order journey")
        self.assertContains(response,"Delivery coordination")
        self.assertIn("no-store",response["Cache-Control"])
        msgurl=reverse("delivery_communication",args=[self.order.pk,"BUYER"])
        result=self.client.post(msgurl,{"csrfmiddlewaretoken":"unused","key":uuid4(),"version":self.dispatch.version,
            "dispatch_id":self.dispatch.pk,"code":"READY"})
        self.assertEqual(result.status_code,302)
        self.assertEqual(DeliveryCommunication.objects.count(),1)
        login(self.client,self.other)
        self.assertEqual(self.client.get(url).status_code,403)
        login(self.client,self.driver)
        response=self.client.get(reverse("driver_navigation",args=[self.order.pk]))
        self.assertContains(response,"tracking-ops-consent")
        self.assertContains(response,"I am ready to receive the order")
        custody.issue(self.driver,self.dispatch.pk,version=self.dispatch.version,reason="DAMAGED",key=uuid4())
        with self.assertRaises(PermissionDenied):
            self.send(self.driver,"DRIVER","ON_WAY")
        login(self.client,buyer)
        self.assertNotContains(self.client.get(url),"Delivery coordination")

    def test_fleet_requires_separate_consent(self):
        nonce=tracking.start(self.driver,self.order.pk,"browser",True)["session"]
        tracking.ingest(self.driver,self.order.pk,"browser",e.TrackingTests.sample(self,nonce))
        row=logistics.fleet(self.order.market)[0]
        self.assertEqual(row["state"],"NOT_SHARING")
        self.assertNotIn("coarse_position",row)
        tracking.stop(self.driver,self.order.pk,"browser",nonce)
        nonce=tracking.start(self.driver,self.order.pk,"browser",True,True)["session"]
        tracking.ingest(self.driver,self.order.pk,"browser",e.TrackingTests.sample(self,nonce))
        row=logistics.fleet(self.order.market)[0]
        self.assertEqual(row["state"],"NEARBY")
        self.assertEqual(row["coarse_position"],[5.7,-0.1])
        self.assertNotIn("accuracy_m",row)
        self.assertNotIn("latitude",row)
        tracking.stop(self.driver,self.order.pk,"browser",nonce)
        self.assertNotIn("coarse_position",logistics.fleet(self.order.market)[0])

    def test_market_scope_summary_and_private_command(self):
        other=Market.objects.create(name="Other market",city="Other",region="Other",country_ref_id="GH")
        foreign=staff("foreign-logistics",other,"ORDER_READ","ORDER_DISPATCH")
        login(self.client,self.ops)
        url=reverse("logistics_command")
        response=self.client.get(url,{"market":self.order.market_id})
        self.assertContains(response,"Logistics command center")
        self.assertContains(response,"Out for delivery")
        self.assertNotContains(response,"Secret address")
        self.assertIn("no-store",response["Cache-Control"])
        stats=logistics.summary(self.order.market,7)
        self.assertEqual(stats["total"],1);self.assertEqual(stats["underway"],1)
        self.assertEqual(stats["geographic"],1);self.assertEqual(stats["duration_count"],0)
        self.assertEqual(self.client.get(url,{"market":other.pk}).status_code,403)
        login(self.client,foreign)
        self.assertEqual(self.client.get(reverse("logistics_fleet"),{"market":self.order.market_id}).status_code,403)
        login(self.client,self.order.buyer)
        self.assertEqual(self.client.get(url).status_code,403)
