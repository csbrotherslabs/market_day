"""Targeted versioned custody acceptance before milestone qualification."""
from uuid import uuid4
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import connection, connections, transaction, IntegrityError
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from django.urls import reverse
from core_app import custody, packaging
from core_app.models import (RoleGrant, DriverProfile, PersonnelApplication, StockMovement,
    CustodyDispatch, CustodyOffer, CustodyReceipt, DeliveryAssignment)
from core_app.order_tracking import set_order_status, LifecycleError
from core_app.tests.test_md6_packaging import single, exact, seal
from core_app.tests.test_procurement_foundation import account
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login
from drivers_app.workspace import available_actions, visible_contact
from core_app.tests.test_procurement_spending import photo
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


def driver(name,market,reviewer):
    user=account(name)
    grant=RoleGrant.objects.create(user=user,role="DRIVER",scope="ASSIGNED",source="APPROVED")
    DriverProfile.objects.create(user=user)
    PersonnelApplication.objects.create(user=user,market=market,role="DRIVER",status="APPROVED",
        verification_at=timezone.now(),reviewed_at=timezone.now(),reviewed_by=reviewer,reason="CHECKS_PASSED",grant=grant)
    return user


class CustodyTests(TestCase):
    def setUp(self):
        self.order,self.plan,_,self.qa=single()
        self.ops=staff("custody-ops",self.order.market,"ORDER_READ","ORDER_DISPATCH")
        self.driver=driver("custody-driver",self.order.market,self.ops)
        self.other=driver("custody-other",self.order.market,self.ops)
        self.manifest,_=packaging.draft(self.qa,self.plan.pk,revision=0,packages=exact(self.plan),key=uuid4())
        seal(self.qa,self.plan,self.manifest,self.manifest.packages.get())
        self.release,_=packaging.release(self.qa,self.plan.pk,revision=1,confirmed=True,key=uuid4())

    def dispatch(self,user=None,key=None):
        self.order.refresh_from_db()
        return custody.dispatch(self.ops,self.order.pk,driver_id=(user or self.driver).pk,revision=self.order.lifecycle_revision,key=key or uuid4())[0]

    def decision(self,d,accepted=True):
        return custody.decide(self.driver,d.pk,version=d.version,accepted=accepted,reason="" if accepted else "UNAVAILABLE",key=uuid4())

    def handoff(self,d,receive=False,rows=None,key=None):
        return custody.handoff(self.driver if receive else self.qa,d.pk,version=d.version,
            rows=rows if rows is not None else custody.expected_rows(self.release),key=key or uuid4(),receive=receive)

    def test_exact_two_sided_receipt_and_activation(self):
        total=self.order.total; movements=StockMovement.objects.count()
        self.order.refresh_from_db();revision=self.order.lifecycle_revision
        key=uuid4();d=self.dispatch(key=key)
        self.assertEqual(custody.dispatch(self.ops,self.order.pk,driver_id=self.driver.pk,revision=revision,key=key),(d,False))
        a=DeliveryAssignment.objects.get(pk=d.assignment_id)
        self.assertEqual(available_actions(a),());self.assertFalse(visible_contact(a))
        self.decision(d)
        with self.assertRaises(ValidationError):self.handoff(d,True)
        with self.assertRaises(ValidationError):self.handoff(d,rows=[[str(uuid4()),"SEAL-001",True]])
        self.handoff(d)
        rows=custody.expected_rows(self.release); rows[0][2]=False
        with self.assertRaises(ValidationError):self.handoff(d,True,rows=rows)
        self.order.refresh_from_db()
        with self.assertRaises(LifecycleError):set_order_status(self.order,"OUT_FOR_DELIVERY",action="DRIVER_OUT",actor=self.driver)
        key=uuid4();receipt,_=self.handoff(d,True,key=key)
        self.assertEqual(self.handoff(d,True,key=key),(receipt,False))
        a.refresh_from_db();self.assertEqual(a.picked_up_at,receipt.created_at)
        self.assertTrue(visible_contact(a));self.assertEqual(available_actions(a),("out_for_delivery",))
        set_order_status(self.order,"OUT_FOR_DELIVERY",action="DRIVER_OUT",actor=self.driver)
        login(self.client,self.driver)
        url=reverse("driver_assignment_detail",args=[a.pk])
        self.assertEqual(self.client.post(url,{"action":"delivered","dispatch_version":d.version,"recipient":"BUYER",
            "handoff_confirmed":"yes","proof_image":photo()}).status_code,302)
        self.order.refresh_from_db();self.assertEqual(self.order.status,"DELIVERED")
        self.assertEqual(self.order.total,total);self.assertEqual(StockMovement.objects.count(),movements)
        if connection.vendor=="postgresql":
            with connection.cursor() as cur:cur.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_decline_and_stale_version(self):
        first=self.dispatch();self.decision(first,False)
        second=self.dispatch(self.other)
        self.assertEqual(second.version,2);self.assertEqual(CustodyDispatch.objects.count(),2)
        with self.assertRaises(ValidationError):self.decision(first)
        with self.assertRaises(PermissionDenied):custody.decide(self.driver,second.pk,version=2,accepted=True,key=uuid4())
        if connection.vendor=="postgresql":
            with connection.cursor() as cur:cur.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_discrepancy_blocks_pickup_and_reassignment(self):
        d=self.dispatch();self.decision(d);self.handoff(d)
        custody.issue(self.driver,d.pk,version=d.version,reason="DAMAGED",notes="Broken seal",key=uuid4())
        self.order.refresh_from_db();self.assertEqual(self.order.status,"DISPUTED")
        with self.assertRaises(ValidationError):self.handoff(d,True)
        with self.assertRaises(ValidationError):self.dispatch(self.other)
        self.assertFalse(CustodyReceipt.objects.exists())
        if connection.vendor=="postgresql":
            with connection.cursor() as cur:cur.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_scope_and_http(self):
        d=self.dispatch()
        url=reverse("custody_driver",args=[self.order.pk])
        login(self.client,self.other);self.assertEqual(self.client.get(url).status_code,403)
        login(self.client,self.driver);response=self.client.get(url)
        self.assertContains(response,"Accept assignment")
        self.assertNotContains(response,"Secret address")
        self.assertIn("no-store",response["Cache-Control"])
        self.assertEqual(self.client.post(url,{"action":"accept","version":d.version,"key":uuid4()}).status_code,302)
        login(self.client,self.qa);self.assertContains(self.client.get(reverse("custody_qa",args=[self.order.pk])),"Offer sealed packages")
        self.handoff(d)
        login(self.client,self.driver);self.assertContains(self.client.get(url),"Verify physical receipt")

    def test_driver_revocation_blocks_versioned_access(self):
        d=self.dispatch()
        self.driver.role_grants.filter(role="DRIVER").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):self.decision(d)
        login(self.client,self.driver)
        self.assertEqual(self.client.get(reverse("custody_driver",args=[self.order.pk])).status_code,403)
        self.assertFalse(CustodyReceipt.objects.exists())

    def test_db_tamper(self):
        if connection.vendor!="postgresql":self.skipTest("PostgreSQL guards")
        d=self.dispatch();self.decision(d);offer,_=self.handoff(d)
        with self.assertRaises(IntegrityError),transaction.atomic():
            CustodyOffer.objects.filter(pk=offer.pk).update(observations=[])
        with self.assertRaises(IntegrityError),transaction.atomic():
            CustodyReceipt.objects.create(dispatch=d,offer=offer,actor=self.driver,observations=[],key=uuid4())
        with self.assertRaises(IntegrityError),transaction.atomic():
            DeliveryAssignment.objects.filter(pk=d.assignment_id).update(picked_up_at=timezone.now())
            with connection.cursor() as cur:cur.execute("SET CONSTRAINTS ALL IMMEDIATE")


class CustodyConcurrencyTests(TransactionTestCase):
    def test_concurrent_receipt_one_winner(self):
        if connection.vendor!="postgresql": self.skipTest("PostgreSQL row locking")
        order,plan,_,actor=single()
        ops=staff("custody-race-ops",order.market,"ORDER_READ","ORDER_DISPATCH")
        worker=driver("custody-race-driver",order.market,ops)
        manifest,_=packaging.draft(actor,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        seal(actor,plan,manifest,manifest.packages.get())
        release,_=packaging.release(actor,plan.pk,revision=1,confirmed=True,key=uuid4())
        order.refresh_from_db()
        d,_=custody.dispatch(ops,order.pk,driver_id=worker.pk,revision=order.lifecycle_revision,key=uuid4())
        custody.decide(worker,d.pk,version=1,accepted=True,key=uuid4())
        rows=custody.expected_rows(release)
        custody.handoff(actor,d.pk,version=1,rows=rows,key=uuid4())
        barrier=Barrier(2)
        def pickup(_):
            try:
                barrier.wait(timeout=10)
                custody.handoff(worker,d.pk,version=1,rows=rows,key=uuid4(),receive=True)
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(pickup,range(2))),[False,True])
        self.assertEqual(CustodyReceipt.objects.count(),1)
        self.assertEqual(DeliveryAssignment.objects.get(pk=d.assignment_id).picked_up_at,CustodyReceipt.objects.get().created_at)
