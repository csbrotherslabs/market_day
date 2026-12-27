"""MD5.D synthetic exception/consent lifecycle, finite holds and PostgreSQL guards."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app import procurement_exceptions as exc, procurement_spending as spending
from core_app.models import (CatalogProduct, Category, Product, ProcurementException, ProcurementExceptionDecision,
    ProcurementSubstitutionProposal, ProcurementSubstitutionResponse, ProcurementCommitment, ProcurementTask, Market, StockMovement)
from core_app.tests.test_procurement_spending import fixture, staff, authorize, commit, receipt
from core_app.tests.test_procurement_foundation import run
from core_app.staff_mfa import SESSION


def setup():
    buyer,runner,ops,approver,verifier,order,task=fixture()
    reviewer=staff("exception-reviewer",order.market,exc.EXCEPTION)
    line=task.lines.select_related("order_item__product__seller__user").first()
    seller=line.order_item.product.seller.user
    category=Category.objects.create(name="Alternative category")
    catalog=CatalogProduct.objects.create(name="Synthetic alternative", code="synthetic-alternative",category=category,unit=line.order_item.unit_snapshot,active=True)
    offer=Product.objects.create(name=catalog.name,catalog=catalog,category=category,unit=catalog.unit,
        seller=line.order_item.seller,store_id=line.order_item.store_id_snapshot,price=Decimal("2"),available_qty=Decimal("5"))
    return buyer,runner,ops,approver,verifier,order,task,reviewer,line,seller,offer


def shortage(runner,task,line,key=None):
    return exc.report(runner,task.pk,kind="SHORTAGE",line_id=line.pk,observed_quantity="0",
        observed_unit=line.order_item.unit_snapshot,key=key or uuid4())[0]


class ExceptionTests(TestCase):
    def setUp(self):
        (self.buyer,self.runner,self.ops,self.approver,self.verifier,self.order,self.task,
         self.reviewer,self.line,self.seller,self.offer)=setup()

    def case(self):
        return shortage(self.runner,self.task,self.line)

    def proposal(self,case=None,key=None,expiry=None):
        case=case or self.case()
        return exc.propose(self.reviewer,self.task.pk,case.pk,offer_id=self.offer.pk,
            requested_quantity=self.line.order_item.qty_requested,expires_at=expiry or timezone.now()+timedelta(hours=1),key=key or uuid4())[0]

    def login(self,user):
        self.client.force_login(user)
        session=self.client.session
        session[SESSION]=getattr(user,"_staff_mfa",None)
        session.save()

    def test_record_hold_replay_and_independent_resume(self):
        key=uuid4()
        case=shortage(self.runner,self.task,self.line,key)
        self.assertEqual(shortage(self.runner,self.task,self.line,key).pk,case.pk)
        self.assertTrue(exc.holding(self.task))
        with self.assertRaises(ValidationError):
            self.case()
        with self.assertRaises(ValidationError):
            authorize(self.approver,self.task)
        with self.assertRaises(ValidationError):
            run(self.ops,self.task,"WITHDRAW",reason="REQUESTED")
        with self.assertRaises(PermissionDenied):
            exc.decide(self.runner,self.task.pk,case.pk,outcome="RESUME_ORIGINAL",key=uuid4())
        key=uuid4()
        first,created=exc.decide(self.reviewer,self.task.pk,case.pk,outcome="RESUME_ORIGINAL",key=key)
        replay,created2=exc.decide(self.reviewer,self.task.pk,case.pk,outcome="RESUME_ORIGINAL",key=key)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(first.pk,replay.pk)
        self.assertFalse(exc.holding(self.task))
        authorize(self.approver,self.task)

    def test_type_quantity_and_amount_validation(self):
        unit=self.line.order_item.unit_snapshot
        for kwargs in (dict(kind="SHORTAGE",observed_quantity="999",observed_unit=unit),
            dict(kind="UNAVAILABLE",observed_quantity="1",observed_unit=unit),
            dict(kind="EXCESS",observed_quantity="0",observed_unit=unit),
            dict(kind="WRONG_UNIT",observed_quantity="1",observed_unit=unit),
            dict(kind="DAMAGED",observed_quantity="-1",observed_unit=unit),
            dict(kind="PRICE_VARIANCE",observed_amount=self.line.order_item.unit_price)):
            with self.assertRaises(ValidationError):
                exc.report(self.runner,self.task.pk,line_id=self.line.pk,key=uuid4(),**kwargs)
        self.assertFalse(ProcurementException.objects.exists())
        e,_=exc.report(self.runner,self.task.pk,kind="WRONG_UNIT",line_id=self.line.pk,observed_quantity="1",
            observed_unit="piece" if unit!="piece" else "kg",key=uuid4())
        self.assertTrue(exc.holding(self.task))
        with self.assertRaises(ValidationError):
            exc.decide(self.reviewer,self.task.pk,e.pk,outcome="RESUME_ORIGINAL",key=uuid4())

    def test_post_commitment_hold_preserves_receipt_and_budget(self):
        auth=authorize(self.approver,self.task)
        c=commit(self.runner,self.task,auth)
        e,_=exc.report(self.runner,self.task.pk,kind="MISSING_RECEIPT",commitment_id=c.pk,key=uuid4())
        with self.assertRaises(ValidationError):
            commit(self.runner,self.task,auth,"1")
        with self.assertRaises(ValidationError):
            exc.decide(self.reviewer,self.task.pk,e.pk,outcome="RESUME_ORIGINAL",key=uuid4())
        r,_=receipt(self.runner,self.task,c)
        spending.review_receipt(self.verifier,self.task.pk,r.pk,decision="REJECTED",reason="MISMATCH",key=uuid4())
        rejected,_=exc.report(self.runner,self.task.pk,kind="REJECTED_RECEIPT",commitment_id=c.pk,key=uuid4())
        exc.decide(self.reviewer,self.task.pk,rejected.pk,outcome="ESCALATE",key=uuid4())
        self.assertEqual(spending.budget(auth)["used"],Decimal("10"))
        self.assertTrue(exc.holding(self.task))
        summary=exc.line_summary(self.task)[0]
        self.assertEqual(summary["observed"],Decimal("0.5"))
        self.assertEqual(summary["verified"],0)

    def test_budget_and_price_signal_without_commercial_mutation(self):
        before=(self.order.total,self.order.subtotal,StockMovement.objects.count())
        auth=authorize(self.approver,self.task,"5")
        with self.assertRaises(ValidationError):
            exc.report(self.runner,self.task.pk,kind="OVER_BUDGET",observed_amount="4",key=uuid4())
        c=commit(self.runner,self.task,auth,"5")
        receipt(self.runner,self.task,c)
        self.assertTrue(exc.line_summary(self.task)[0]["price_variance"])
        exc.report(self.runner,self.task.pk,kind="OVER_BUDGET",observed_amount="1",key=uuid4())
        self.order.refresh_from_db()
        self.assertEqual((self.order.total,self.order.subtotal,StockMovement.objects.count()),before)

    def test_substitution_seller_then_buyer_no_execution_or_resume(self):
        before=(self.order.total,self.line.order_item.qty_requested,self.offer.available_qty,StockMovement.objects.count())
        p=self.proposal()
        self.assertFalse(exc.party_proposals(self.buyer,"BUYER").exists())
        with self.assertRaises(PermissionDenied):
            exc.respond(self.buyer,p.pk,party="BUYER",accepted=True,key=uuid4())
        key=uuid4()
        s,created=exc.respond(self.seller,p.pk,party="SELLER",accepted=True,key=key)
        s2,created2=exc.respond(self.seller,p.pk,party="SELLER",accepted=True,key=key)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(s.pk,s2.pk)
        b,_=exc.respond(self.buyer,p.pk,party="BUYER",accepted=True,key=uuid4())
        self.assertTrue(b.accepted)
        self.assertTrue(exc.holding(self.task))
        with self.assertRaises(ValidationError):
            exc.decide(self.reviewer,self.task.pk,p.case_id,outcome="RESUME_ORIGINAL",key=uuid4())
        with self.assertRaises(ValidationError):
            exc.respond(self.buyer,p.pk,party="BUYER",accepted=False,key=uuid4())
        self.order.refresh_from_db()
        self.offer.refresh_from_db()
        self.line.order_item.refresh_from_db()
        self.assertEqual((self.order.total,self.line.order_item.qty_requested,self.offer.available_qty,StockMovement.objects.count()),before)

    def test_declined_stale_and_wrong_scope_proposals(self):
        case=self.case()
        with self.assertRaises(ValidationError):
            self.proposal(case,expiry=timezone.now()-timedelta(seconds=1))
        with self.assertRaises(ValidationError):
            exc.propose(self.reviewer,self.task.pk,case.pk,offer_id=self.offer.pk,requested_quantity="999",
                expires_at=timezone.now()+timedelta(hours=1),key=uuid4())
        p=self.proposal(case)
        Product.objects.filter(pk=self.offer.pk).update(active=False)
        with self.assertRaises(ValidationError):
            exc.respond(self.seller,p.pk,party="SELLER",accepted=True,key=uuid4())
        exc.respond(self.seller,p.pk,party="SELLER",accepted=False,key=uuid4())
        self.assertFalse(exc.party_proposals(self.buyer,"BUYER").exists())
        self.assertTrue(exc.holding(self.task))

    def test_reporter_scope_mfa_and_case_isolation(self):
        foreign=staff("other-exception-reviewer",Market.objects.create(name="Other market",city="Tema",region="Accra"),exc.EXCEPTION)
        case=self.case()
        for actor in (foreign,self.ops,self.verifier):
            with self.assertRaises(PermissionDenied):
                exc.decide(actor,self.task.pk,case.pk,outcome="ESCALATE",key=uuid4())
        self.reviewer._staff_mfa=None
        with self.assertRaises(PermissionDenied):
            exc.decide(self.reviewer,self.task.pk,case.pk,outcome="ESCALATE",key=uuid4())
        with override_settings(DJANGO_ENV="production"), self.assertRaises(PermissionDenied):
            self.case()

    def test_expired_and_closed_alternative_cannot_be_accepted(self):
        p=self.proposal()
        exc.respond(self.seller,p.pk,party="SELLER",accepted=True,key=uuid4())
        with patch("core_app.procurement_exceptions.timezone") as clock:
            clock.now.return_value=p.expires_at+timedelta(seconds=1)
            with self.assertRaises(ValidationError):
                exc.respond(self.buyer,p.pk,party="BUYER",accepted=True,key=uuid4())
        exc.decide(self.reviewer,self.task.pk,p.case_id,outcome="ESCALATE",key=uuid4())
        with self.assertRaises(ValidationError):
            exc.respond(self.buyer,p.pk,party="BUYER",accepted=True,key=uuid4())

    def test_database_hold_blocks_direct_commitment(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL hold guard")
        auth=authorize(self.approver,self.task)
        self.case()
        with self.assertRaises(IntegrityError),transaction.atomic():
            ProcurementCommitment.objects.create(authorization=auth,worker=self.runner,amount=Decimal("1"),key=uuid4())
        self.assertFalse(auth.commitments.exists())

    def test_private_workspace_seller_buyer_scope_and_get_only(self):
        authorize(self.approver,self.task)
        p=self.proposal()
        worker_url=reverse("procurement_exceptions_worker",args=[self.task.pk])
        ops_url=reverse("procurement_exceptions_dispatch",args=[self.task.pk])
        buyer_url=reverse("procurement_buyer_proposals",args=[self.order.pk])
        seller_url=reverse("procurement_seller_proposals",args=[self.order.pk])
        self.login(self.runner)
        self.assertContains(self.client.get(worker_url),"Quantity reconciliation")
        self.assertContains(self.client.get(reverse("procurement_task",args=[self.task.pk])),"Procurement exception hold")
        spending_page=self.client.get(reverse("procurement_spending_worker",args=[self.task.pk]))
        self.assertContains(spending_page,"Procurement exception hold")
        self.assertNotContains(spending_page,"Record commitment")
        self.login(self.reviewer)
        self.assertContains(self.client.get(ops_url),"Independent decision")
        self.login(self.buyer)
        self.assertEqual(self.client.get(worker_url).status_code,404)
        self.assertContains(self.client.get(buyer_url),"No alternative proposals")
        self.login(self.seller)
        self.assertContains(self.client.get(seller_url),"Accept proposed terms")
        self.assertEqual(self.client.get(reverse("procurement_seller_response",args=[p.pk])).status_code,405)
        r=self.client.post(reverse("procurement_seller_response",args=[p.pk]),{"key":uuid4(),"response":"accept"})
        self.assertEqual(r.status_code,302)
        self.login(self.buyer)
        self.assertContains(self.client.get(buyer_url),"Accept proposed terms")
        self.assertNotContains(self.client.get(buyer_url),"receipt cost")
        self.assertIn("no-store",self.client.get(buyer_url)["Cache-Control"])

    def test_rollback_and_database_immutability(self):
        with patch("core_app.procurement_exceptions.record_audit",side_effect=ValueError("injected")):
            with self.assertRaises(ValueError):
                self.case()
        self.assertFalse(ProcurementException.objects.exists())
        case=self.case()
        if connection.vendor!="postgresql":
            return
        for mutation in (
            lambda:ProcurementException.objects.filter(pk=case.pk).update(kind="WRONG_ITEM"),
            lambda:ProcurementExceptionDecision.objects.create(case=case,reviewer=self.runner,outcome="RESUME_ORIGINAL",key=uuid4()),
        ):
            with self.assertRaises(IntegrityError),transaction.atomic():
                mutation()
        p=self.proposal(case)
        with self.assertRaises(IntegrityError),transaction.atomic():
            ProcurementSubstitutionResponse.objects.create(proposal=p,actor=self.buyer,party="BUYER",accepted=True,key=uuid4())
        with self.assertRaises(IntegrityError),transaction.atomic():
            ProcurementSubstitutionProposal.objects.filter(pk=p.pk).update(quantity=Decimal("1"))


class ExceptionConcurrencyTests(TransactionTestCase):
    def test_migration_refuses_erasing_exception_evidence(self):
        from django.db.migrations.executor import MigrationExecutor
        buyer,runner,ops,approver,verifier,order,task,reviewer,line,seller,offer=setup()
        case=shortage(runner,task,line)
        try:
            with self.assertRaisesMessage(RuntimeError,"Retained exception evidence"):
                MigrationExecutor(connection).migrate([("core_app","0028_procurement_spending")])
            self.assertTrue(ProcurementException.objects.filter(pk=case.pk).exists())
        finally:
            executor=MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

    def test_hold_vs_commitment_serializes(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL locking")
        buyer,runner,ops,approver,verifier,order,task,reviewer,line,seller,offer=setup()
        auth=authorize(approver,task)
        barrier=Barrier(2)
        def attempt(kind):
            try:
                actor=User.objects.get(pk=runner.pk)
                actor._staff_mfa=runner._staff_mfa
                barrier.wait(timeout=10)
                if kind=="report":
                    shortage(actor,task,line)
                else:
                    commit(actor,task,auth)
                return kind,True
            except ValidationError:
                return kind,False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=dict(pool.map(attempt,("report","commit")))
        self.assertTrue(result["report"])
        self.assertTrue(exc.holding(task))
        self.assertEqual(ProcurementCommitment.objects.count(),int(result["commit"]))
        with self.assertRaises(ValidationError):
            commit(runner,task,auth,"1")
