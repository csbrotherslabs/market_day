"""Focused MD9.E synthetic funding, evidence, holds and immutable transfer checks."""
from uuid import uuid4
from unittest.mock import patch
from io import StringIO
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import connection, IntegrityError, transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from core_app import custody, packaging
from core_app.models import SettlementBatch, SettlementLine, SettlementPolicy, MockDisbursement, LedgerJournal, ProcurementAuthorization
from core_app.ordering import place_order
from core_app.order_tracking import set_order_status
from core_app.payments import checkout, settlements as s, adjustments
from core_app.payments.config import PaymentConfig
from core_app.payments.ledger import Approvals
from core_app.payments.mock import PaymentDenied
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff, photo
from core_app.tests.test_md6_packaging import single, exact, seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_workspace import login


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
class SettlementTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL settlement guards required")

    def fund(self,order):
        self.approvals=Approvals(*[staff("e-"+duty,order.market,"FINANCE_READ","FINANCE_"+duty) for duty in ("PREPARE","REVIEW","AUTHORIZE")])
        intent=order.payment_intents.get()
        checkout.submit(order.buyer,order.pk,intent.pk,"MTN")
        checkout.verify(order.buyer,order.pk,intent.pk)
        checkout.post_verified(intent.pk,self.approvals)
        self.policy=s.register_policy(order.market_id,self.approvals,commission_bps=250,errand_minor=0,driver_minor=0)
        return order

    def funded(self,*args,**kwargs):
        order,created=place_order(*args,**kwargs)
        self.fund(order)
        return order,created

    def approve(self,batch):
        s.review(self.approvals.reviewer,batch.pk)
        return s.authorize(self.approvals.authorizer,batch.pk)

    def test_policy_and_ineligible_order(self):
        buyer,product,*_=multi_fixture()
        cart,token=quote_order(buyer,[product])
        order=self.fund(place_order(buyer,cart,token,"Synthetic address","","123")[0])
        with self.assertRaises(PaymentDenied):
            s.prepare(self.approvals.preparer,order.pk,self.policy.pk,key=uuid4())
        with self.assertRaises(PermissionDenied):
            s.register_destination(buyer,order.market_id,product.seller.user_id,"seller")
        dest=s.register_destination(self.approvals.reviewer,order.market_id,product.seller.user_id,"seller")
        self.assertEqual(s.register_destination(self.approvals.reviewer,order.market_id,product.seller.user_id,"seller"),dest)
        s.revoke_destination(self.approvals.reviewer,dest.pk)
        dest.refresh_from_db()
        self.assertIsNotNone(dest.revoked_at)
        with self.assertRaises(IntegrityError),transaction.atomic():
            SettlementPolicy.objects.filter(pk=self.policy.pk).update(commission_bps=9999)
        with self.assertRaises(PermissionDenied):
            s.register_policy(order.market_id,Approvals(self.approvals.preparer,self.approvals.preparer,self.approvals.authorizer),commission_bps=0,errand_minor=0,driver_minor=0)

    def test_full_procurement_to_reimbursement_and_payout(self):
        with patch("core_app.tests.test_md6_inspection.place_order",side_effect=self.funded):
            order,plan,_,qa=single()
        ops=staff("e-dispatch",order.market,"ORDER_READ","ORDER_DISPATCH")
        courier=driver("e-driver",order.market,ops)
        manifest,_=packaging.draft(qa,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        seal(qa,plan,manifest,manifest.packages.get())
        release,_=packaging.release(qa,plan.pk,revision=1,confirmed=True,key=uuid4())
        order.refresh_from_db()
        d,_=custody.dispatch(ops,order.pk,driver_id=courier.pk,revision=order.lifecycle_revision,key=uuid4())
        custody.decide(courier,d.pk,version=d.version,accepted=True,reason="",key=uuid4())
        for actor,receive in ((qa,False),(courier,True)):
            custody.handoff(actor,d.pk,version=d.version,rows=custody.expected_rows(release),key=uuid4(),receive=receive)
        order.refresh_from_db()
        set_order_status(order,"OUT_FOR_DELIVERY",action="DRIVER_OUT",actor=courier)
        login(self.client,courier)
        self.assertEqual(self.client.post(reverse("driver_assignment_detail",args=[d.assignment_id]),{
            "action":"delivered","dispatch_version":d.version,"recipient":"BUYER","handoff_confirmed":"yes","proof_image":photo()}).status_code,302)
        order.refresh_from_db()
        self.assertEqual(order.status,"DELIVERED")
        auth=ProcurementAuthorization.objects.get(assignment__task__seller_order__order=order)
        s.register_destination(self.approvals.reviewer,order.market_id,auth.assignment.worker_id,"errand")
        key=uuid4()
        b=s.prepare(self.approvals.preparer,order.pk,self.policy.pk,key=key)
        self.assertEqual(s.prepare(self.approvals.preparer,order.pk,self.policy.pk,key=key).pk,b.pk)
        line=b.lines.get()
        self.assertEqual(line.kind,"reimbursement")
        self.assertEqual(line.amount_minor,s._receipts(auth))
        with self.assertRaises(IntegrityError),transaction.atomic():
            SettlementLine.objects.filter(pk=line.pk).update(amount_minor=1)
        with self.assertRaises(PermissionDenied):
            s.review(self.approvals.preparer,b.pk)
        self.approve(b)
        b=s.post(b.pk,self.approvals)
        self.assertEqual(s.post(b.pk,self.approvals).journal_id,b.journal_id)
        self.assertFalse(adjustments.financial_hold(order))
        self.assertFalse(s.refund_available(b.intent,1))
        transfer=s.submit(line.pk,self.approvals,scenario="unknown")
        self.assertIsNone(s.verify(line.pk,self.approvals).journal_id)
        self.assertEqual(s.submit(line.pk,self.approvals).reference,transfer.reference)
        s.resolve_mock(line.pk,"succeeded")
        transfer=s.verify(line.pk,self.approvals)
        self.assertEqual(s.verify(line.pk,self.approvals).journal_id,transfer.journal_id)
        self.assertEqual(LedgerJournal.objects.count(),3)
        with self.assertRaises(IntegrityError),transaction.atomic():
            MockDisbursement.objects.filter(line=line).update(amount_minor=1)
        call_command("check_ledger_integrity",stdout=StringIO())

    def test_verified_advance_return_and_exclusive_reimbursement_offset(self):
        from core_app import procurement_spending as spending
        from core_app.tests.test_procurement_spending import authorize, commit, receipt
        from core_app.tests.test_procurement_handoff import values
        def purchase(runner,task,approver,reviewer):
            auth=authorize(approver,task)
            s.register_destination(self.approvals.reviewer,task.seller_order.order.market_id,runner.pk,"errand")
            batch=s.prepare(self.approvals.preparer,task.seller_order.order_id,self.policy.pk,key=uuid4(),
                purpose="advance",authorization_id=auth.pk,amount_minor=400)
            self.approve(batch)
            line=batch.lines.get()
            s.submit(line.pk,self.approvals)
            self.assertEqual(s.verify(line.pk,self.approvals).journal.kind,"advance")
            c=commit(runner,task,auth)
            receipt_row=receipt(runner,task,c,amount="3.00",lines=[(*row,"4.00") for row in values(task)])[0]
            spending.review_receipt(reviewer,task.pk,receipt_row.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())
            return auth,receipt_row
        with patch("core_app.tests.test_md6_inspection.place_order",side_effect=self.funded), patch(
                "core_app.tests.test_md6_inspection.verified",side_effect=purchase):
            order,_,_,_=single()
        auth=ProcurementAuthorization.objects.get(assignment__task__seller_order__order=order)
        batch=s.prepare(self.approvals.preparer,order.pk,self.policy.pk,key=uuid4(),purpose="return",authorization_id=auth.pk)
        self.assertEqual(batch.total_minor,100)
        self.approve(batch)
        line=batch.lines.get()
        s.submit(line.pk,self.approvals)
        self.assertEqual(s.verify(line.pk,self.approvals).journal.kind,"return")
        call_command("check_ledger_integrity",stdout=StringIO())
        call_command("check_settlement_integrity",stdout=StringIO())

    def test_direct_seller_fee_and_driver_obligations(self):
        self.direct_seller_obligations()

    def test_multi_seller_delivery_and_reconciled_payouts(self):
        from datetime import timedelta
        from django.utils import timezone
        from core_app.payments import reconciliation as rec
        start=timezone.now()-timedelta(days=1)
        order=self.direct_seller_obligations(multi=True)
        actor=staff("g-multi-reconcile",order.market,"FINANCE_READ","FINANCE_RECONCILE")
        run=rec.capture(actor,order.market_id,start,timezone.now(),key=uuid4())
        self.assertEqual(len(run.results),4)
        self.assertEqual({row["result"] for row in run.results},{"matched"})
        self.assertEqual(rec.decide(self.approvals.reviewer,run.pk,close=True).decision,"closed")
        call_command("check_financial_integrity",stdout=StringIO())

    def direct_seller_obligations(self, multi=False):
        from core_app.models import QAProfile, DeliveryAssignment
        from django.contrib.auth.models import User
        from django.utils import timezone
        from core_app.tests.role_fixtures import fixture_role
        from core_app.ordering import seller_transition
        buyer,product,second,third=multi_fixture()
        cart,token=quote_order(buyer,[product,second,third] if multi else [product])
        order=self.fund(place_order(buyer,cart,token,"Synthetic address","","123")[0])
        policy=s.register_policy(order.market_id,self.approvals,commission_bps=250,errand_minor=0,driver_minor=100)
        for seller in ([product.seller,second.seller] if multi else [product.seller]):
            seller_transition(order,seller,"confirm")
        for seller in ([product.seller,second.seller] if multi else [product.seller]):
            seller_transition(order,seller,"qa_pending")
        qa=User.objects.create_user("e-direct-qa")
        fixture_role(qa,"QA")
        QAProfile.objects.create(user=qa,region="Greater Accra")
        self.client.force_login(qa)
        url=reverse("qa_order_review",args=[order.pk])
        inspection={"result":"APPROVED","action":"inspect"}
        for item in order.items.all():
            inspection.update({f"approved_{item.pk}":str(item.qty_requested),f"condition_{item.pk}":"PASS"})
        self.assertEqual(self.client.post(url,inspection).status_code,302)
        self.assertEqual(self.client.post(url,{"action":"pack","packed":"yes"}).status_code,302)
        order.refresh_from_db()
        self.assertEqual(order.status,"DRIVER_PENDING_ASSIGNMENT")
        ops=staff("e-direct-dispatch",order.market,"ORDER_READ","ORDER_DISPATCH")
        courier=driver("e-direct-driver",order.market,ops)
        login(self.client,ops)
        self.assertEqual(self.client.post(reverse("admin_order_detail",args=[order.pk]),{
            "action":"assign_driver","driver_id":courier.pk}).status_code,302)
        a=DeliveryAssignment.objects.get(order=order)
        login(self.client,courier)
        url=reverse("driver_assignment_detail",args=[a.pk])
        for action,extra in (("accept",{}),("pickup",{"package_verified":"yes"}),("out_for_delivery",{}),
                ("delivered",{"recipient":"BUYER","handoff_confirmed":"yes","proof_image":photo()})):
            self.assertEqual(self.client.post(url,{"action":action,"dispatch_version":a.dispatch_version,**extra}).status_code,302)
        order.refresh_from_db()
        self.assertEqual(order.status,"DELIVERED")
        s.register_destination(self.approvals.reviewer,order.market_id,product.seller.user_id,"seller")
        if multi:
            s.register_destination(self.approvals.reviewer,order.market_id,second.seller.user_id,"seller")
        s.register_destination(self.approvals.reviewer,order.market_id,courier.pk,"driver")
        batch=s.prepare(self.approvals.preparer,order.pk,policy.pk,key=uuid4())
        if multi:
            self.assertEqual(sorted(batch.lines.values_list("kind","amount_minor")),
                [("driver",100),("fee",15),("fee",26),("seller",586),("seller",1028)])
        else:
            self.assertEqual(dict(batch.lines.values_list("kind","amount_minor")),{"seller":733,"fee":19,"driver":100})
        self.approve(batch)
        s.post(batch.pk,self.approvals)
        for line in batch.lines.exclude(kind="fee"):
            s.submit(line.pk,self.approvals)
            s.verify(line.pk,self.approvals)
        call_command("check_ledger_integrity",stdout=StringIO())
        call_command("check_settlement_integrity",stdout=StringIO())
        return order
