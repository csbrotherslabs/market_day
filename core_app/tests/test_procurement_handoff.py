"""MD5.E focused synthetic custody, QA gate and packaging acceptance."""
from decimal import Decimal
from uuid import uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from core_app import procurement_handoff as handoff, procurement_spending as spending
from core_app.models import (Market, OperationalCapability, OrderLifecycleEvent, ProcurementHandoff, ProcurementHandoffLine,
    ProcurementTask, QAProfile, QAReport, RoleGrant, StockMovement)
from core_app.ordering import cancel_locked_order
from core_app.policies import qa_orders
from core_app.staff_mfa import SESSION
from core_app.tests.test_procurement_foundation import account, proof, worker, dispatcher, order_for, ready, run
from core_app.tests.test_procurement_spending import fixture, staff, authorize, commit, receipt, photo
from core_app.tests.test_seller_orders import multi_fixture


def values(task):
    return [(l.pk,l.order_item.unit_snapshot,str(l.order_item.qty_requested)) for l in task.lines.select_related("order_item")]


def verified(runner,task,approver,reviewer,color="red",review=True):
    auth=authorize(approver,task)
    c=commit(runner,task,auth)
    lines=[(*row,"4.00") for row in values(task)]
    amount=str(sum(Decimal(r[2])*Decimal(r[3]) for r in lines))
    r=receipt(runner,task,c,amount=amount,lines=lines,color=color)[0]
    if review:
        spending.review_receipt(reviewer,task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())
    return auth,r


def qa(name,market):
    user=account(name)
    QAProfile.objects.create(user=user)
    RoleGrant.objects.create(user=user,role="QA",scope="MARKET",source="APPROVED",market=market)
    proof(user)
    return user


class HandoffTests(TestCase):
    def setUp(self):
        self.buyer,self.runner,self.ops,self.approver,self.reviewer,self.order,self.task=fixture()
        self.receiver=staff("custody-receiver",self.order.market,handoff.RECEIVE)
        self.qa=qa("custody-qa",self.order.market)

    def login(self,user):
        self.client.force_login(user)
        s=self.client.session
        s[SESSION]=user._staff_mfa
        s.save()

    def submit(self,key=None,rows=None):
        return handoff.submit(self.runner,self.task.pk,values=rows if rows is not None else values(self.task),key=key or uuid4())

    def accept(self,key=None,actor=None,rows=None):
        return handoff.accept(actor or self.receiver,self.task.pk,values=rows if rows is not None else values(self.task),key=key or uuid4())

    def test_verified_exact_handoff_admits_and_replays_then_packs(self):
        financial=(self.order.total,self.order.subtotal,StockMovement.objects.count())
        self.assertFalse(qa_orders(self.qa).filter(pk=self.order.pk).exists())
        verified(self.runner,self.task,self.approver,self.reviewer)
        k1,k2=uuid4(),uuid4()
        h,created=self.submit(k1)
        self.assertTrue(created)
        self.assertEqual(self.submit(k1),(h,False))
        self.assertFalse(qa_orders(self.qa).filter(pk=self.order.pk).exists())
        a,created=self.accept(k2)
        self.assertTrue(created)
        self.assertEqual(self.accept(k2),(a,False))
        self.assertEqual(self.submit(k1),(h,False))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_PENDING")
        self.assertTrue(qa_orders(self.qa).filter(pk=self.order.pk).exists())
        self.assertEqual(OrderLifecycleEvent.objects.filter(order=self.order,action=handoff.ADMIT).count(),1)
        self.login(self.qa)
        url=reverse("qa_order_review",args=[self.order.pk])
        data={"result":"APPROVED","action":"inspect"}
        for line in self.order.items.all():
            data.update({f"approved_{line.pk}":str(line.qty_requested),f"condition_{line.pk}":"PASS"})
        self.assertEqual(self.client.post(url,data).status_code,302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_APPROVED")
        self.assertEqual(self.client.post(url,{"action":"pack","packed":"yes"}).status_code,302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"DRIVER_PENDING_ASSIGNMENT")
        self.assertIsNotNone(QAReport.objects.get(order=self.order).packed_at)
        self.assertEqual((self.order.total,self.order.subtotal,StockMovement.objects.count()),financial)

    def test_unverified_missing_and_wrong_observation_block(self):
        with self.assertRaises(ValidationError): self.submit()
        auth,r=verified(self.runner,self.task,self.approver,self.reviewer,review=False)
        with self.assertRaises(ValidationError): self.submit()
        spending.review_receipt(self.reviewer,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())
        line=values(self.task)[0]
        for rows in ([],[(line[0],"piece",line[2])],[(line[0],line[1],"0.500")],[line,line]):
            with self.assertRaises(ValidationError): self.submit(rows=rows)
        self.submit()
        with self.assertRaises(ValidationError): self.accept(rows=[(line[0],line[1],"0.500")])
        with self.assertRaises(ValidationError): commit(self.runner,self.task,auth,"1")
        self.assertFalse(handoff.admitted(self.order))

    def test_scope_independence_and_production_denial(self):
        verified(self.runner,self.task,self.approver,self.reviewer)
        self.submit()
        for actor in (self.approver,self.reviewer):
            OperationalCapability.objects.create(grant=actor.role_grants.get(role="ADMIN_STAFF"),code=handoff.RECEIVE)
        other=Market.objects.create(name="Other handoff market")
        foreign=staff("foreign-receiver",other,handoff.RECEIVE)
        for actor in (self.approver,self.reviewer,self.runner,self.buyer,self.ops,foreign):
            with self.assertRaises(PermissionDenied): self.accept(actor=actor)
        with override_settings(DJANGO_ENV="production"):
            with self.assertRaises(PermissionDenied): self.accept()
        self.accept()
        self.assertFalse(qa_orders(qa("foreign-qa",other)).filter(pk=self.order.pk).exists())

    def test_private_workspace_and_explicit_observation(self):
        verified(self.runner,self.task,self.approver,self.reviewer)
        self.login(self.runner)
        url=reverse("procurement_handoff_worker",args=[self.task.pk])
        self.assertContains(self.client.get(url),"Submit exact custody offer")
        self.assertNotContains(self.client.get(url),"Secret buyer address")
        data={"key":str(uuid4()),**{f"quantity_{row[0]}":row[2] for row in values(self.task)}}
        self.assertEqual(self.client.post(reverse("procurement_handoff_worker_action",args=[self.task.pk]),data).status_code,302)
        self.login(self.receiver)
        self.assertContains(self.client.get(reverse("procurement_handoff_dispatch",args=[self.task.pk])),"Confirm independent receipt")
        data["key"]=str(uuid4())
        self.assertEqual(self.client.post(reverse("procurement_handoff_dispatch_action",args=[self.task.pk]),data).status_code,302)
        self.assertTrue(handoff.admitted(self.order))

    def test_sql_immutability_and_premature_qa_rejected(self):
        if connection.vendor!="postgresql": self.skipTest("PostgreSQL structural guards")
        with self.assertRaises(IntegrityError),transaction.atomic():
            QAReport.objects.create(order=self.order,qa_user=self.qa,result="APPROVED")
        verified(self.runner,self.task,self.approver,self.reviewer)
        h,_=self.submit()
        with self.assertRaises(IntegrityError),transaction.atomic():
            ProcurementHandoffLine.objects.filter(handoff=h).update(quantity=Decimal("0.500"))
        with self.assertRaises(IntegrityError),transaction.atomic():
            ProcurementHandoff.objects.filter(pk=h.pk).delete()
        with self.assertRaises(IntegrityError),transaction.atomic():
            OrderLifecycleEvent.objects.create(order=self.order,revision=self.order.lifecycle_revision+1,
                action=handoff.ADMIT,from_status=self.order.status,to_status="QA_PENDING",actor_id_snapshot=self.receiver.pk)
        self.accept()

    def test_new_discrepancy_after_offer_holds_admission(self):
        from core_app import procurement_exceptions as exceptions
        verified(self.runner,self.task,self.approver,self.reviewer)
        self.submit()
        line=values(self.task)[0]
        exceptions.report(self.runner,self.task.pk,kind="DAMAGED",line_id=line[0],
            observed_quantity="0.250",observed_unit=line[1],key=uuid4())
        with self.assertRaises(ValidationError): self.accept()
        self.assertFalse(handoff.admitted(self.order))
        self.assertFalse(qa_orders(self.qa).filter(pk=self.order.pk).exists())

    def test_assigned_or_spent_order_cannot_cancel(self):
        canceller=staff("custody-cancel",self.order.market,"ORDER_READ","ORDER_CANCEL")
        with self.assertRaises(ValueError): cancel_locked_order(self.order,actor=canceller)
        verified(self.runner,self.task,self.approver,self.reviewer)
        with self.assertRaises(ValueError): cancel_locked_order(self.order,actor=canceller)
        self.assertFalse(handoff.admitted(self.order))


class MultiHandoffTests(TestCase):
    def test_all_sellers_required_and_no_spend_cancel_once(self):
        buyer,first,second,third=multi_fixture()
        market=first.store.market
        runner=worker("multi-handoff-worker",market)
        ops=dispatcher("multi-handoff-dispatch",market)
        approver=staff("multi-handoff-author",market,spending.AUTHORIZE)
        reviewer=staff("multi-handoff-review",market,spending.VERIFY)
        receiver=staff("multi-handoff-receive",market,handoff.RECEIVE)
        order,_,_=order_for(buyer,[first,second,third])
        ready(order,first.seller)
        ready(order,second.seller)
        tasks=list(ProcurementTask.objects.filter(seller_order__order=order).order_by("pk"))
        for task,color in zip(tasks,("red","blue")):
            run(ops,task,"ASSIGN",worker_id=runner.pk)
            run(runner,task,"ACCEPT")
            task.refresh_from_db()
            verified(runner,task,approver,reviewer,color=color)
            handoff.submit(runner,task.pk,values=values(task),key=uuid4())
            handoff.accept(receiver,task.pk,values=values(task),key=uuid4())
            order.refresh_from_db()
            self.assertEqual(order.status,"QA_PENDING" if task==tasks[-1] else "SELLER_CONFIRMED")
        self.assertEqual(order.lifecycle_events.filter(action=handoff.ADMIT).count(),1)
        other,_,_=order_for(buyer,[first])
        canceller=staff("multi-handoff-cancel",market,"ORDER_READ","ORDER_CANCEL")
        self.assertTrue(cancel_locked_order(other,actor=canceller))
        self.assertFalse(cancel_locked_order(other,actor=canceller))
        self.assertFalse(other.items.filter(reserved_qty__gt=0).exists())


from django.test import TransactionTestCase
from django.db import connections
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


class ConcurrentHandoffTests(TransactionTestCase):
    def test_parallel_seller_receipts_admit_once(self):
        if connection.vendor!="postgresql": self.skipTest("PostgreSQL row locks")
        buyer,first,second,_=multi_fixture()
        market=first.store.market
        order,_,_=order_for(buyer,[first,second])
        ready(order,first.seller)
        ready(order,second.seller)
        ops=dispatcher("parallel-dispatch",market)
        approver=staff("parallel-author",market,spending.AUTHORIZE)
        reviewer=staff("parallel-review",market,spending.VERIFY)
        pending=[]
        for task,color in zip(ProcurementTask.objects.filter(seller_order__order=order).order_by("pk"),("red","blue")):
            runner=worker("parallel-worker-"+color,market)
            receiver=staff("parallel-receiver-"+color,market,handoff.RECEIVE)
            run(ops,task,"ASSIGN",worker_id=runner.pk)
            run(runner,task,"ACCEPT")
            task.refresh_from_db()
            verified(runner,task,approver,reviewer,color=color)
            handoff.submit(runner,task.pk,values=values(task),key=uuid4())
            pending.append((receiver,task.pk,values(task)))
        barrier=Barrier(2)
        def receive(args):
            try:
                barrier.wait(timeout=10)
                actor,task_id,rows=args
                return handoff.accept(actor,task_id,values=rows,key=uuid4())[1]
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(receive,pending)),[True,True])
        order.refresh_from_db()
        self.assertEqual(order.status,"QA_PENDING")
        self.assertEqual(order.lifecycle_events.filter(action=handoff.ADMIT).count(),1)
