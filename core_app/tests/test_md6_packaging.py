"""MD6.D exact multi-seller allocation, independent custody boundary and immutable seal/release."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, transaction, IntegrityError
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from core_app import qa_inspection as qa, packaging as pack, procurement_handoff as handoff
from core_app.models import (CatalogProduct, Category, PackageManifest, FulfillmentPackage, PackageAllocation,
    PackageRelease, PackageSeal, QAReport, StockMovement, DeliveryAssignment, ProcurementTask, RoleGrant)
from core_app.ordering import place_order
from core_app.order_tracking import set_order_status, LifecycleError
from core_app.tests.test_md6_inspection import fixture, inspector, measured
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_foundation import worker, dispatcher, ready, run
from core_app.tests.test_procurement_handoff import verified, values
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login


def approve(order,plan,ops,actor,partial=False):
    qa.command(ops,plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=actor.pk)
    qa.command(actor,plan.pk,"ACCEPT",revision=1,key=uuid4())
    rows=measured(plan)
    if partial:
        p=plan.lines.get()
        rows=[(p.pk,p.unit,"0.5","0.5","PARTIAL",True,True)]
    qa.submit(actor,plan.pk,revision=2,key=uuid4(),rows=rows,notes="Short" if partial else "")
    order.refresh_from_db()


def single(approved=True):
    order,plan,ops,actor=fixture()
    approve(order,plan,ops,actor,partial=not approved)
    return order,plan,ops,actor


def multi():
    buyer,first,second,_=multi_fixture()
    cat=Category.objects.create(name="Packaging category")
    for i,p in enumerate((first,second)):
        p.catalog=CatalogProduct.objects.create(code=f"pack-product-{i}",name=f"Pack product {i}",category=cat,unit="kg",active=True)
        p.category=cat;p.save(update_fields=["catalog","category"])
    cart,token=quote_order(buyer,[first,second])
    order,_=place_order(buyer,cart,token,"Secret package address","","123",procurement_version=1,fulfillment_version=1)
    market=order.market
    dispatch=dispatcher("pack-dispatch",market)
    authorizer=staff("pack-spend",market,"PROCUREMENT_AUTHORIZE")
    reviewer=staff("pack-receipt",market,"PROCUREMENT_VERIFY")
    receiver=staff("pack-receiver",market,handoff.RECEIVE)
    ops=staff("pack-ops",market,"QA_READ","QA_ASSIGN")
    actor=inspector("pack-inspector",market)
    ready(order,first.seller);ready(order,second.seller)
    for i,task in enumerate(ProcurementTask.objects.filter(seller_order__order=order).order_by("pk")):
        collector=worker(f"pack-collector-{i}",market)
        run(dispatch,task,"ASSIGN",worker_id=collector.pk);run(collector,task,"ACCEPT");task.refresh_from_db()
        verified(collector,task,authorizer,reviewer,color=("red","blue")[i])
        handoff.submit(collector,task.pk,values=values(task),key=uuid4())
        handoff.accept(receiver,task.pk,values=values(task),key=uuid4())
    order.refresh_from_db();plan=order.inspection_plan
    approve(order,plan,ops,actor)
    return order,plan,ops,actor


def exact(plan):
    return [("BOX",[(l.pk,l.unit,str(l.requested)) for l in plan.lines.all()])]


def seal(actor,plan,manifest,package,code="SEAL-001",key=None):
    return pack.seal(actor,plan.pk,revision=manifest.revision,package_id=package.pk,seal_code=code,
                    contents_verified=True,condition_verified=True,sealed=True,key=key or uuid4())


class PackagingTests(TestCase):
    def setUp(self):
        self.order,self.plan,self.ops,self.actor=single()

    def draft(self,revision=0,packages=None,key=None):
        return pack.draft(self.actor,self.plan.pk,revision=revision,packages=packages or exact(self.plan),key=key or uuid4())

    def test_full_release_idempotent_and_dispatch_block(self):
        initial=(self.order.total,self.order.subtotal,StockMovement.objects.count())
        key=uuid4();m,created=self.draft(key=key)
        self.assertTrue(created);self.assertEqual(self.draft(key=key),(m,False))
        p=m.packages.get()
        with self.assertRaises(ValidationError):
            pack.release(self.actor,self.plan.pk,revision=1,confirmed=True,key=uuid4())
        s_key=uuid4();z=seal(self.actor,self.plan,m,p,key=s_key)
        self.assertEqual(seal(self.actor,self.plan,m,p,key=s_key),(z[0],False))
        r_key=uuid4();r=pack.release(self.actor,self.plan.pk,revision=1,confirmed=True,key=r_key)
        self.assertEqual(pack.release(self.actor,self.plan.pk,revision=1,confirmed=True,key=r_key),(r[0],False))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"DRIVER_PENDING_ASSIGNMENT")
        self.assertTrue(pack.released(self.order))
        self.assertEqual(QAReport.objects.get(order=self.order).packed_at,r[0].created_at)
        self.assertEqual((self.order.total,self.order.subtotal,StockMovement.objects.count()),initial)
        self.assertEqual(self.order.lifecycle_events.filter(action="QA_PACK").count(),1)
        with self.assertRaises(LifecycleError):
            set_order_status(self.order,"DRIVER_ASSIGNED",action="DISPATCH",actor=self.ops)
        self.assertFalse(DeliveryAssignment.objects.filter(order=self.order).exists())
        dispatcher_user=staff("pack-order-ops",self.order.market,"ORDER_READ","ORDER_DISPATCH")
        login(self.client,dispatcher_user)
        url=reverse("admin_order_detail",args=[self.order.pk])
        self.assertContains(self.client.get(url),"Versioned driver assignment awaits chain-of-custody integration")
        self.assertEqual(self.client.post(url,{"action":"assign_driver","driver_id":self.actor.pk}).status_code,302)
        self.assertFalse(DeliveryAssignment.objects.filter(order=self.order).exists())

    def test_validation_under_over_duplicate_unit_and_foreign(self):
        l=self.plan.lines.get()
        for rows in ([(l.pk,l.unit,"0.5")],[(l.pk,l.unit,"1")],[(l.pk,"piece","0.75")],
                     [(l.pk,l.unit,"0.375"),(l.pk,l.unit,"0.375")],[(l.pk,l.unit,"NaN")],[(l.pk+400,l.unit,"0.75")]):
            with self.assertRaises(ValidationError):
                self.draft(packages=[("BOX",rows)])
        with self.assertRaises(ValidationError):
            self.draft(packages=[("WRONG",[(l.pk,l.unit,"0.75")])])
        self.assertFalse(PackageManifest.objects.exists())

    def test_draft_revision_stale_seal_and_sealed_frozen(self):
        m,_=self.draft()
        n,_=self.draft(revision=1)
        self.assertEqual(n.revision,2)
        self.assertNotEqual(n.packages.get().identifier,m.packages.get().identifier)
        with self.assertRaises(ValidationError):
            seal(self.actor,self.plan,m,m.packages.get())
        with self.assertRaises(ValidationError):
            pack.seal(self.actor,self.plan.pk,revision=2,package_id=n.packages.get().pk,seal_code="SEAL-003",
                      contents_verified=True,condition_verified=False,sealed=True,key=uuid4())
        seal(self.actor,self.plan,n,n.packages.get())
        with self.assertRaises(ValidationError):
            self.draft(revision=2)
        with self.assertRaises(ValidationError):
            pack.release(self.actor,self.plan.pk,revision=1,confirmed=True,key=uuid4())

    def test_scope_revoke_production_and_http(self):
        other=inspector("pack-other",self.order.market)
        with self.assertRaises(PermissionDenied):
            pack.draft(other,self.plan.pk,revision=0,packages=exact(self.plan),key=uuid4())
        with override_settings(DJANGO_ENV="production"):
            with self.assertRaises(PermissionDenied):
                self.draft()
        login(self.client,self.actor)
        url=reverse("qa_package_detail",args=[self.plan.pk])
        self.assertContains(self.client.get(url),"Record complete allocation")
        l=self.plan.lines.get()
        self.assertEqual(self.client.post(url,{"action":"DRAFT","count":1,"revision":0,"key":str(uuid4()),
            "kind_1":"BOX","lines_1":f"{l.pk},0.75"}).status_code,302)
        m=PackageManifest.objects.get();p=m.packages.get()
        self.assertEqual(self.client.post(url,{"action":"SEAL","revision":1,"key":str(uuid4()),"package":p.pk,
            "seal":"HTTP-001","contents":"yes","condition":"yes","sealed":"yes"}).status_code,302)
        label=reverse("qa_package_label",args=[self.plan.pk,p.pk])
        self.assertContains(self.client.get(label),str(p.identifier))
        self.assertNotContains(self.client.get(label),"Secret address")
        login(self.client,other)
        self.assertEqual(self.client.get(label).status_code,404)
        login(self.client,self.ops)
        opsurl=reverse("qa_package_ops_detail",args=[self.plan.pk])
        self.assertContains(self.client.get(opsurl),"Manifest revision")
        self.assertEqual(self.client.post(opsurl,{"action":"RELEASE"}).status_code,403)
        login(self.client,self.actor)
        RoleGrant.objects.filter(user=self.actor,role="QA").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            pack.release(self.actor,self.plan.pk,revision=1,confirmed=True,key=uuid4())

    def test_database_guard_and_deferred_coverage(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL required")
        with self.assertRaises(IntegrityError),transaction.atomic():
            PackageManifest.objects.create(submission=self.plan.submission,revision=1,created_by=self.actor,key=uuid4(),payload_hash="a"*64)
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS md6d_coverage IMMEDIATE")
        m,_=self.draft();p=m.packages.get()
        with self.assertRaises(IntegrityError),transaction.atomic():
            PackageAllocation.objects.filter(package=p).update(quantity="0.1")
        with self.assertRaises(IntegrityError),transaction.atomic():
            PackageRelease.objects.create(submission=self.plan.submission,manifest=m,actor=self.actor,key=uuid4())
        with self.assertRaises(IntegrityError),transaction.atomic():
            QAReport.objects.filter(order=self.order).update(packed_by=self.actor,packed_at=m.created_at)
        with self.assertRaises(IntegrityError),transaction.atomic():
            DeliveryAssignment.objects.create(order=self.order,driver=self.actor)
        seal(self.actor,self.plan,m,p)
        with self.assertRaises(IntegrityError),transaction.atomic():
            PackageSeal.objects.filter(package=p).update(seal_code="ALTERED")
        with self.assertRaises(IntegrityError),transaction.atomic():
            PackageRelease.objects.create(submission=self.plan.submission,manifest=m,actor=self.actor,key=uuid4())
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS md6d_release_projection IMMEDIATE")


class HeldPackagingTests(TestCase):
    def test_partial_held(self):
        order,plan,ops,actor=single(approved=False)
        with self.assertRaises((ValidationError,PermissionDenied)):
            pack.draft(actor,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        self.assertFalse(PackageManifest.objects.exists())


class MultiSellerPackagingTests(TransactionTestCase):
    def test_split_and_consolidate_original_sellers(self):
        order,plan,ops,actor=multi()
        a,b=plan.lines.order_by("pk")
        self.assertNotEqual(a.order_item.seller_order_id,b.order_item.seller_order_id)
        m,_=pack.draft(actor,plan.pk,revision=0,key=uuid4(),packages=[
            ("BAG",[(a.pk,a.unit,"0.25"),(b.pk,b.unit,"0.75")]),("BOX",[(a.pk,a.unit,"0.5")])])
        self.assertEqual(m.packages.count(),2)
        self.assertTrue(pack.consistent(m))
        first,second=m.packages.order_by("position")
        seal(actor,plan,m,first,"MULTI-001")
        with self.assertRaises(ValidationError):
            pack.release(actor,plan.pk,revision=1,confirmed=True,key=uuid4())
        with self.assertRaises(ValidationError):
            seal(actor,plan,m,second,"MULTI-001")
        seal(actor,plan,m,second,"MULTI-002")
        pack.release(actor,plan.pk,revision=1,confirmed=True,key=uuid4())
        order.refresh_from_db()
        self.assertEqual(order.status,"DRIVER_PENDING_ASSIGNMENT")
        self.assertEqual(m.packages.get(position=1).allocations.count(),2)
        self.assertEqual(PackageAllocation.objects.count(),3)

    def test_concurrent_release_one_winner(self):
        order,plan,ops,actor=single()
        m,_=pack.draft(actor,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        seal(actor,plan,m,m.packages.get())
        barrier=Barrier(2)
        def attempt():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                pack.release(actor,plan.pk,revision=1,confirmed=True,key=uuid4())
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _:attempt(),range(2))),[False,True])
        self.assertEqual(PackageRelease.objects.count(),1)
