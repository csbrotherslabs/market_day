"""MD9.D synthetic independent approval, refund and exception regression."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import StringIO
from threading import Barrier
from uuid import uuid4
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import connection, connections, IntegrityError, transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from core_app.models import FinancialAdjustment as Case, LedgerJournal, MockRefund, Order, RoleGrant
from core_app.ordering import place_order, seller_transition
from core_app.payments import checkout, adjustments as adj
from core_app.payments.config import PaymentConfig
from core_app.payments.ledger import Approvals, reverse_mock_journal
from core_app.payments.mock import PaymentDenied
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
class FinancialAdjustmentTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL adjustment guards required")
        self.buyer,self.product,_,_=multi_fixture()
        cart,token=quote_order(self.buyer,[self.product])
        self.order=place_order(self.buyer,cart,token,"Synthetic delivery","","123")[0]
        self.intent=self.order.payment_intents.get()
        self.approvals=self.fund(self.order,"d")

    def fund(self,order,prefix):
        a=Approvals(*[staff(prefix+"-"+cap,order.market,"FINANCE_READ","FINANCE_"+cap)
                   for cap in ("PREPARE","REVIEW","AUTHORIZE")])
        intent=order.payment_intents.get()
        checkout.submit(order.buyer,order.pk,intent.pk,"MTN")
        checkout.verify(order.buyer,order.pk,intent.pk)
        checkout.post_verified(intent.pk,a)
        return a

    def request(self,kind="cancellation",source=None,key=None):
        return adj.request_case(self.buyer,self.order.pk,kind,key=key or uuid4(),source=source)

    def approve(self,c,approval=None):
        a=approval or self.approvals
        adj.prepare(a.preparer,c.pk)
        adj.review(a.reviewer,c.pk,approve=True)
        return adj.authorize(a.authorizer,c.pk,approve=True)

    def test_full_refund_immutable_collection_and_existing_cancellation(self):
        key=uuid4()
        c=self.request(key=key)
        self.assertEqual(self.request(key=key).pk,c.pk)
        self.assertEqual(c.amount_minor,self.intent.amount_minor)
        self.assertTrue(adj.financial_hold(self.order))
        with self.assertRaises(ValueError):
            seller_transition(self.order,self.product.seller,"confirm")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.order.items.update(seller_stage="CONFIRMED")
        with self.assertRaises(ValueError):
            checkout.require_cancellable(self.order)
        self.approve(c)
        self.assertEqual(adj.submit(c.pk,self.approvals).state,"submitted")
        self.assertEqual(adj.submit(c.pk,self.approvals).state,"submitted")
        c=adj.verify(c.pk,self.approvals)
        self.assertEqual(c.state,"confirmed")
        self.assertEqual(adj.verify(c.pk,self.approvals).journal_id,c.journal_id)
        self.assertEqual(LedgerJournal.objects.count(),2)
        self.assertEqual(c.journal.kind,"refund")
        self.assertEqual(c.journal.total_minor,self.intent.amount_minor)
        self.assertTrue(checkout.funded(self.order))
        with self.assertRaises(PaymentDenied):
            reverse_mock_journal(market_id=self.order.market_id,approvals=self.approvals,
                journal_id=c.journal_id,key=uuid4(),evidence=uuid4())
        self.assertTrue(seller_transition(self.order,self.product.seller,"cancel"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"CANCELLED")
        self.assertFalse(self.order.items.filter(reserved_qty__gt=0).exists())
        for name in ("check_adjustment_integrity","check_payment_integrity","check_ledger_integrity"):
            out=StringIO()
            call_command(name,stdout=out)
            self.assertIn("0",out.getvalue())

    def test_unknown_and_failure_no_posting_or_duplicate(self):
        c=self.approve(self.request())
        self.assertEqual(adj.submit(c.pk,self.approvals,scenario="unknown").state,"uncertain")
        self.assertEqual(adj.verify(c.pk,self.approvals).state,"uncertain")
        with self.assertRaises(PaymentDenied):
            self.request()
        with self.assertRaises(PaymentDenied):
            adj.close_failed(self.approvals.authorizer,c.pk)
        adj.resolve_mock(c.pk,"failed")
        self.assertEqual(adj.verify(c.pk,self.approvals).state,"failed")
        self.assertTrue(adj.financial_hold(self.order))
        self.assertEqual(LedgerJournal.objects.count(),1)
        self.assertEqual(adj.close_failed(self.approvals.authorizer,c.pk).state,"closed")
        self.assertNotEqual(self.request().pk,c.pk)

    def test_distinct_scope_and_no_direct_mutations(self):
        c=self.request()
        with self.assertRaises(PermissionDenied):
            adj.prepare(self.buyer,c.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Case.objects.filter(pk=c.pk).update(amount_minor=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Case.objects.filter(pk=c.pk).update(state="approved")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Case.objects.filter(pk=c.pk).delete()
        adj.prepare(self.approvals.preparer,c.pk)
        with self.assertRaises(PermissionDenied):
            adj.review(self.approvals.preparer,c.pk,approve=True)
        adj.review(self.approvals.reviewer,c.pk,approve=True)
        adj.authorize(self.approvals.authorizer,c.pk,approve=True)
        RoleGrant.objects.filter(user=self.approvals.reviewer,role="ADMIN_STAFF").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            adj.submit(c.pk,self.approvals)
        self.assertFalse(MockRefund.objects.exists())

    def test_review_only_dispute_and_disabled(self):
        c=self.approve(self.request("dispute"))
        self.assertEqual(c.state,"closed")
        self.assertEqual(c.amount_minor,0)
        with self.assertRaises(PaymentDenied):
            adj.submit(c.pk,self.approvals)
        self.assertEqual(LedgerJournal.objects.count(),1)
        with override_settings(MD9_PAYMENT=PaymentConfig("test")):
            with self.assertRaises(PaymentDenied):
                self.request()

    def test_buyer_private_page_and_amount_tampering(self):
        url=reverse("buyer_payment",args=[self.order.pk])
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(url),"Refunds &amp; financial exceptions",html=False)
        self.assertEqual(self.client.post(url,{"action":"adjustment","kind":"cancellation","amount":"0.01","key":uuid4()}).status_code,302)
        self.assertEqual(Case.objects.get().amount_minor,self.intent.amount_minor)
        self.assertContains(self.client.get(url),"Proposed refund")
        outsider=User.objects.create_user("unrelated-adjustment")
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(url).status_code,404)

    def test_concurrent_requests_only_one_active_case(self):
        barrier=Barrier(2)
        def attempt():
            try:
                actor=User.objects.get(pk=self.buyer.pk)
                barrier.wait(timeout=10)
                return adj.request_case(actor,self.order.pk,"cancellation",key=uuid4()).pk
            except PaymentDenied:
                return None
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(lambda _: attempt(),range(2)))
        self.assertEqual(sum(x is not None for x in results),1)
        self.assertEqual(Case.objects.count(),1)

    def test_invalid_evidence_and_provider_raw_mutation(self):
        with self.assertRaises(PaymentDenied):
            self.request("qa",source=999999)
        with self.assertRaises(PermissionDenied):
            self.request("substitution",source=999999)
        c=self.approve(self.request())
        adj.submit(c.pk,self.approvals,scenario="pending")
        with self.assertRaises(IntegrityError), transaction.atomic():
            MockRefund.objects.filter(adjustment=c).update(amount_minor=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Case.objects.filter(pk=c.pk).update(state="confirmed")
        self.assertEqual(adj.verify(c.pk,self.approvals).state,"submitted")
        adj.resolve_mock(c.pk,"succeeded")
        self.assertEqual(adj.verify(c.pk,self.approvals).state,"confirmed")


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
class AdjustmentEvidenceTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL adjustment guards required")

    def funded_ready(self,order,seller):
        from core_app.tests.test_procurement_foundation import ready
        self.approvals=FinancialAdjustmentTests.fund(self,order,"evidence")
        ready(order,seller)

    def finish(self,c):
        a=self.approvals
        adj.prepare(a.preparer,c.pk)
        adj.review(a.reviewer,c.pk,approve=True)
        return adj.authorize(a.authorizer,c.pk,approve=True)

    def test_partial_qa_refund_original_snapshot_and_no_double_refund(self):
        from unittest.mock import patch
        from core_app import qa_inspection as qa
        from core_app.tests import test_md6_inspection as qa_fixture
        from core_app.models import InspectionObservation, StockMovement
        from core_app.payments.money import to_minor_units, round_calculation
        with patch.object(qa_fixture,"ready",self.funded_ready):
            order,plan,ops,worker=qa_fixture.fixture()
        qa.command(ops,plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=worker.pk)
        qa.command(worker,plan.pk,"ACCEPT",revision=1,key=uuid4())
        line=plan.lines.get()
        qa.submit(worker,plan.pk,revision=2,key=uuid4(),rows=[(line.pk,line.unit,"0.5","0.5","PARTIAL",True,True)],notes="Synthetic measured shortage")
        order.refresh_from_db()
        item=order.items.get()
        obs=InspectionObservation.objects.get(line=line)
        original=(order.total,item.line_total,item.unit_price,StockMovement.objects.count())
        c=adj.request_case(order.buyer,order.pk,"qa",key=uuid4(),source=obs.pk)
        self.assertEqual(c.amount_minor,to_minor_units(item.line_total)-to_minor_units(round_calculation(item.unit_price*Decimal("0.5"))))
        self.assertLess(c.amount_minor,order.payment_intents.get().amount_minor)
        self.finish(c)
        adj.submit(c.pk,self.approvals)
        self.assertEqual(adj.verify(c.pk,self.approvals).state,"confirmed")
        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(original,(order.total,item.line_total,item.unit_price,StockMovement.objects.count()))
        self.assertEqual(order.status,"QA_PARTIAL")
        with self.assertRaises(PaymentDenied):
            adj.request_case(order.buyer,order.pk,"qa",key=uuid4(),source=obs.pk)

    def test_price_variance_and_consented_substitution_are_review_only(self):
        from unittest.mock import patch
        from datetime import timedelta
        from django.utils import timezone
        from core_app import procurement_exceptions as exc
        from core_app.tests import test_procurement_spending as spend_fixture
        from core_app.tests.test_procurement_exceptions import setup, shortage
        with patch.object(spend_fixture,"ready",self.funded_ready):
            buyer,runner,ops,approver,verifier,order,task,reviewer,line,seller,offer=setup()
        initial=order.total
        current=line.order_item.unit_price
        variance=exc.report(runner,task.pk,kind="PRICE_VARIANCE",line_id=line.pk,observed_amount=current+Decimal("1"),key=uuid4())[0]
        case=adj.request_case(self.approvals.preparer,order.pk,"price_variance",key=uuid4(),source=variance.pk)
        self.assertEqual((case.amount_minor,case.indicative_delta_minor),(0,100))
        self.assertEqual(self.finish(case).state,"closed")
        exc.decide(reviewer,task.pk,variance.pk,outcome="RESUME_ORIGINAL",key=uuid4())
        source=shortage(runner,task,line)
        proposal=exc.propose(reviewer,task.pk,source.pk,offer_id=offer.pk,requested_quantity=line.order_item.qty_requested,
            expires_at=timezone.now()+timedelta(hours=1),key=uuid4())[0]
        with self.assertRaises(PaymentDenied):
            adj.request_case(self.approvals.preparer,order.pk,"substitution",key=uuid4(),source=proposal.pk)
        exc.respond(seller,proposal.pk,party="SELLER",accepted=True,key=uuid4())
        exc.respond(buyer,proposal.pk,party="BUYER",accepted=True,key=uuid4())
        case=adj.request_case(self.approvals.preparer,order.pk,"substitution",key=uuid4(),source=proposal.pk)
        self.assertEqual(case.amount_minor,0)
        self.assertLess(case.indicative_delta_minor,0)
        self.assertEqual(self.finish(case).state,"closed")
        self.assertEqual(LedgerJournal.objects.count(),1)
        order.refresh_from_db()
        self.assertEqual(order.total,initial)
        self.assertTrue(exc.holding(task))

    def test_rejected_qa_refund_excludes_delivery_and_preserves_hold(self):
        from unittest.mock import patch
        from core_app import qa_inspection as qa
        from core_app.tests import test_md6_inspection as qa_fixture
        from core_app.models import InspectionObservation
        from core_app.payments.money import to_minor_units
        with patch.object(qa_fixture,"ready",self.funded_ready):
            order,plan,ops,worker=qa_fixture.fixture()
        qa.command(ops,plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=worker.pk)
        qa.command(worker,plan.pk,"ACCEPT",revision=1,key=uuid4())
        line=plan.lines.get()
        qa.submit(worker,plan.pk,revision=2,key=uuid4(),rows=[(line.pk,line.unit,"0","0","MISSING",False,False)],notes="Synthetic missing original quantity")
        order.refresh_from_db()
        self.assertEqual(order.status,"QA_REJECTED")
        obs=InspectionObservation.objects.get(line=line)
        c=adj.request_case(order.buyer,order.pk,"qa",key=uuid4(),source=obs.pk)
        self.assertEqual(c.amount_minor,to_minor_units(order.items.get().line_total))
        self.assertEqual(c.amount_minor+to_minor_units(order.delivery_fee),order.payment_intents.get().amount_minor)
        self.finish(c)
        adj.submit(c.pk,self.approvals)
        self.assertEqual(adj.verify(c.pk,self.approvals).state,"confirmed")
        order.refresh_from_db()
        self.assertEqual(order.status,"QA_REJECTED")
