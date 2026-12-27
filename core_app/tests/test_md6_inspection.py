"""Targeted synthetic MD6.B workflow, forbidden legacy packing and SQL guards."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, transaction, IntegrityError
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from core_app import qa_inspection as qa, procurement_handoff as handoff
from core_app.models import (CatalogProduct, Category, InspectionPlan, InspectionAssignmentEvent, InspectionObservation,
    QAReport, ProcurementTask, Market, StockMovement, RoleGrant)
from core_app.ordering import place_order
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_foundation import worker, dispatcher, ready, run
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_handoff import verified, values, qa as inspector
from core_app.tests.test_procurement_workspace import login


def fixture(*,geographic=False):
    buyer, product, _, _ = multi_fixture()
    cat=Category.objects.create(name="Inspection category")
    catalog=CatalogProduct.objects.create(code="inspection-tomato",name="Inspection tomato",category=cat,unit="kg",active=True)
    product.catalog=catalog;product.category=cat;product.save(update_fields=["catalog","category"])
    if geographic:
        from core_app.models import DeliveryZone
        from core_app.location_service import confirm_location
        from core_app.geo import Coordinate
        from core_app.ordering import cart_lines,prepare_quote
        from core_app.quotations import quote_token
        market=product.store.market
        DeliveryZone.objects.create(market=market,label="Synthetic coverage",latitude="5.7",longitude="-0.1",
            radius_m=5000,max_accuracy_m=100,updated_by=buyer)
        address=confirm_location(buyer,coordinate=Coordinate("5.7","-0.1"),country_code="GH",label="Synthetic home",
            source="PIN",confirmed=True,address="Secret address")
        cart={str(product.pk):"0.75"}
        items,_,_,total=cart_lines(cart)
        token=quote_token(prepare_quote(buyer,items,total,destination_id=address.pk))
        order,_=place_order(buyer,cart,token,"Secret address","", "123",procurement_version=1,fulfillment_version=1,destination_id=address.pk)
    else:
        cart,token=quote_order(buyer,[product])
        order,_=place_order(buyer,cart,token,"Secret address","", "123",procurement_version=1,fulfillment_version=1)
    market=order.market
    collector=worker("md6-collector",market)
    dispatch=dispatcher("md6-proc-dispatch",market)
    authorizer=staff("md6-spend",market,"PROCUREMENT_AUTHORIZE")
    reviewer=staff("md6-receipt",market,"PROCUREMENT_VERIFY")
    receiver=staff("md6-receiver",market,handoff.RECEIVE)
    ops=staff("md6-ops",market,"QA_READ","QA_ASSIGN")
    worker1=inspector("md6-qa",market)
    ready(order,product.seller)
    task=ProcurementTask.objects.get(seller_order__order=order)
    run(dispatch,task,"ASSIGN",worker_id=collector.pk)
    run(collector,task,"ACCEPT")
    task.refresh_from_db()
    verified(collector,task,authorizer,reviewer)
    handoff.submit(collector,task.pk,values=values(task),key=uuid4())
    handoff.accept(receiver,task.pk,values=values(task),key=uuid4())
    order.refresh_from_db()
    return order,order.inspection_plan,ops,worker1


def measured(plan):
    return [(p.pk,p.unit,str(p.requested),str(p.requested),"PASS",True,True) for p in plan.lines.all()]


class InspectionTests(TestCase):
    def setUp(self):
        self.order,self.plan,self.ops,self.inspector=fixture()

    def accepted(self):
        qa.command(self.ops,self.plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=self.inspector.pk)
        qa.command(self.inspector,self.plan.pk,"ACCEPT",revision=1,key=uuid4())

    def test_exact_inspection_replay_and_pack_blocked(self):
        self.accepted()
        initial=(self.order.total,self.order.subtotal,StockMovement.objects.count())
        key=uuid4();rows=measured(self.plan)
        first,created=qa.submit(self.inspector,self.plan.pk,revision=2,key=key,rows=rows)
        self.assertTrue(created)
        self.assertEqual(qa.submit(self.inspector,self.plan.pk,revision=2,key=key,rows=rows),(first,False))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_APPROVED")
        self.assertEqual((self.order.total,self.order.subtotal,StockMovement.objects.count()),initial)
        login(self.client,self.inspector)
        self.assertEqual(self.client.post(reverse("qa_order_review",args=[self.order.pk]),{"action":"pack","packed":"yes"}).status_code,404)
        self.assertIsNone(QAReport.objects.get(order=self.order).packed_at)

    def test_scope_revoke_and_production_denied(self):
        other=inspector("md6-other",self.order.market)
        foreign=staff("md6-foreign",Market.objects.create(name="Foreign QA"),"QA_READ","QA_ASSIGN")
        with self.assertRaises(PermissionDenied):
            qa.command(foreign,self.plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=self.inspector.pk)
        self.accepted()
        with self.assertRaises(PermissionDenied):
            qa.submit(other,self.plan.pk,revision=2,key=uuid4(),rows=measured(self.plan))
        with override_settings(DJANGO_ENV="production"):
            with self.assertRaises(PermissionDenied):
                qa.submit(self.inspector,self.plan.pk,revision=2,key=uuid4(),rows=measured(self.plan))
        RoleGrant.objects.filter(user=self.inspector,role="QA").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            qa.submit(self.inspector,self.plan.pk,revision=2,key=uuid4(),rows=measured(self.plan))

    def test_scope_http_form_and_immutable_policy(self):
        login(self.client,self.ops)
        url=reverse("qa_inspection_ops_detail",args=[self.plan.pk])
        self.assertContains(self.client.get(url),"Assign inspector")
        self.assertNotContains(self.client.get(url),"Secret address")
        login(self.client,self.inspector)
        url=reverse("qa_inspection_detail",args=[self.plan.pk])
        self.assertEqual(self.client.get(url).status_code,404)
        self.accepted()
        self.assertContains(self.client.get(url),"Finalize inspection")
        self.assertNotContains(self.client.get(url),"Secret address")
        p=self.plan.lines.get()
        p.order_item.product.catalog.code="changed-live-code"
        p.order_item.product.catalog.save(update_fields=["code"])
        self.assertEqual(p.catalog_code,"inspection-tomato")
        self.assertContains(self.client.get(url),"inspection-tomato")
        self.assertEqual(self.client.post(url,{"action":"SUBMIT","revision":"2","key":str(uuid4()),
            f"observed_{p.pk}":"0.75",f"accepted_{p.pk}":"0.75",
            f"condition_{p.pk}":"PASS",f"identity_{p.pk}":"yes",f"packaging_{p.pk}":"yes"}).status_code,302)
        self.assertContains(self.client.get(url),"Recorded result")
        self.assertEqual(QAReport.objects.get(order=self.order).result,"APPROVED")

    def test_invalid_measurements_no_mutation_and_partial(self):
        self.accepted()
        p=self.plan.lines.get()
        for rows in ([], measured(self.plan)*2, [(p.pk,"piece","1","1","PASS",True,True)],
                     [(p.pk,p.unit,"0.75","0.75","PASS",False,True)],[(p.pk,p.unit,"NaN","0","MISSING",False,False)]):
            with self.assertRaises(ValidationError):
                qa.submit(self.inspector,self.plan.pk,revision=2,key=uuid4(),rows=rows)
        self.assertFalse(QAReport.objects.filter(order=self.order).exists())
        qa.submit(self.inspector,self.plan.pk,revision=2,key=uuid4(),
            rows=[(p.pk,p.unit,"0.75","0.5","PARTIAL",True,True)],notes="Synthetic condition issue")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_PARTIAL")

    def test_withdrawal_and_new_assignment(self):
        key=uuid4()
        first=qa.command(self.ops,self.plan.pk,"ASSIGN",revision=0,key=key,worker_id=self.inspector.pk)
        self.assertEqual(qa.command(self.ops,self.plan.pk,"ASSIGN",revision=0,key=key,worker_id=self.inspector.pk),(first[0],False))
        qa.command(self.ops,self.plan.pk,"WITHDRAW",revision=1,key=uuid4())
        with self.assertRaises(ValidationError):
            qa.command(self.inspector,self.plan.pk,"ACCEPT",revision=1,key=uuid4())
        qa.command(self.ops,self.plan.pk,"ASSIGN",revision=2,key=uuid4(),worker_id=self.inspector.pk)
        self.assertEqual(self.plan.events.count(),3)

    def test_database_guards(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL required")
        with self.assertRaises(IntegrityError), transaction.atomic():
            InspectionPlan.objects.filter(pk=self.plan.pk).update(policy_version="tampered")
        self.accepted()
        with self.assertRaises(IntegrityError), transaction.atomic():
            QAReport.objects.create(order=self.order,qa_user=self.inspector,result="APPROVED")
        qa.submit(self.inspector,self.plan.pk,revision=2,key=uuid4(),rows=measured(self.plan))
        with self.assertRaises(IntegrityError), transaction.atomic():
            InspectionObservation.objects.filter(submission__plan=self.plan).update(accepted=0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            type(self.order).objects.filter(pk=self.order.pk).update(fulfillment_version=0)


class InspectionConcurrencyTests(TransactionTestCase):
    def test_two_assignment_commands_one_winner(self):
        order,plan,ops,worker=fixture()
        other=inspector("md6-rival",order.market)
        barrier=Barrier(2)
        def attempt(uid):
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                qa.command(ops,plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=uid)
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt,[worker.pk,other.pk])),[False,True])
        self.assertEqual(InspectionAssignmentEvent.objects.filter(plan=plan).count(),1)
