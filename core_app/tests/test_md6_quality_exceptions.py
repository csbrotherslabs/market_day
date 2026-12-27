"""MD6.C held discrepancies, private evidence, independent review and retained observations."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from core_app import qa_inspection as qa, quality_exceptions as ex
from core_app.models import (QualityException, QualityExceptionPhoto, QualityExceptionReview, QualityReinspection,
    QAReport, RoleGrant, StockMovement, OperationalCapability, Market)
from core_app.tests.test_md6_inspection import fixture, inspector, measured
from core_app.tests.test_procurement_spending import staff, photo
from core_app.tests.test_procurement_workspace import login


def assigned():
    order,plan,ops,worker=fixture()
    qa.command(ops,plan.pk,"ASSIGN",revision=0,key=uuid4(),worker_id=worker.pk)
    qa.command(worker,plan.pk,"ACCEPT",revision=1,key=uuid4())
    return order,plan,ops,worker


def make_reviewer(order,name="quality-reviewer"):
    reviewer=staff(name,order.market,"QA_READ",ex.REVIEW)
    OperationalCapability.objects.filter(grant__user=reviewer,code="PROCUREMENT_READ").delete()
    return reviewer


class QualityExceptionTests(TestCase):
    def setUp(self):
        self.order,self.plan,self.ops,self.worker=assigned()
        self.line=self.plan.lines.get()
        self.reviewer=make_reviewer(self.order)
        self.second=inspector("quality-second",self.order.market)

    def row(self,observed="0.5",accepted="0.5",condition="PARTIAL",identity=True,packaging=True):
        return (self.line.pk,self.line.unit,observed,accepted,condition,identity,packaging)

    def submit(self,row=None,**kwargs):
        return qa.submit(self.worker,self.plan.pk,revision=2,key=kwargs.pop("key",uuid4()),
                         rows=[row or self.row()],notes="Measured discrepancy",**kwargs)

    def case(self,**kwargs):
        self.submit(**kwargs)
        return QualityException.objects.get(observation__line=self.line)

    def test_excess_stays_partial_and_financially_unchanged(self):
        initial=(self.order.total,self.order.subtotal,StockMovement.objects.count())
        row=self.row("1.25","0.75")
        key=uuid4()
        first=self.submit(row,key=key)
        self.assertEqual(self.submit(row,key=key),(first[0],False))
        case=QualityException.objects.get()
        self.assertEqual(case.codes,["EXCESS"])
        self.assertEqual(str(case.observation.observed),"1.250")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_PARTIAL")
        self.assertEqual((self.order.total,self.order.subtotal,StockMovement.objects.count()),initial)
        self.assertEqual(str(self.order.items.get().qty_approved),"0.750")
        self.assertIsNone(QAReport.objects.get(order=self.order).packed_at)
        with self.assertRaises(ValidationError):
            self.submit(self.row("1.25","1.25"),key=key)

    def test_missing_and_identity_damage_reject(self):
        case=self.case(row=self.row("0","0","MISSING",False,False))
        self.assertEqual(case.codes,["MISSING","IDENTITY_MISMATCH","PACKAGING_DAMAGE"])
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_REJECTED")
        self.assertEqual(case.reason,"UNSPECIFIED")

    def test_suspected_contamination_must_accept_zero_and_photo_private(self):
        reason={self.line.pk:"SUSPECTED_CONTAMINATION"}
        with self.assertRaises(ValidationError):
            self.submit(self.row("0.75","0.5"),reasons=reason)
        with self.assertRaises(ValidationError):
            self.submit(self.row("0.75","0","FAIL"),reasons=reason,
                photos={self.line.pk:SimpleUploadedFile("bad.png",b"not a photo")})
        self.assertFalse(QualityException.objects.exists())
        key=uuid4()
        first=self.submit(self.row("0.75","0","FAIL"),reasons=reason,photos={self.line.pk:photo()},key=key)
        self.assertEqual(self.submit(self.row("0.75","0","FAIL"),reasons=reason,photos={self.line.pk:photo()},key=key),(first[0],False))
        with self.assertRaises(ValidationError):
            self.submit(self.row("0.75","0","FAIL"),reasons=reason,photos={self.line.pk:photo("blue")},key=key)
        case=QualityException.objects.get()

        evidence=QualityExceptionPhoto.objects.get(exception=case)
        self.assertEqual(case.reason,"SUSPECTED_CONTAMINATION")
        self.assertEqual(len(evidence.sha256),64)
        login(self.client,self.worker)
        url=reverse("qa_exception_photo",args=[case.pk])
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response["Content-Type"],"image/webp")
        self.assertIn("no-store",response["Cache-Control"])
        self.assertEqual(response["X-Content-Type-Options"],"nosniff")
        login(self.client,self.second)
        self.assertEqual(self.client.get(url).status_code,404)
        login(self.client,self.ops)
        self.assertEqual(self.client.get(reverse("qa_exception_ops_photo",args=[case.pk])).status_code,403)
        login(self.client,self.reviewer)
        self.assertEqual(self.client.get(reverse("qa_exception_ops_photo",args=[case.pk])).status_code,200)

    def test_independent_review_reinspection_does_not_release(self):
        case=self.case()
        with self.assertRaises(PermissionDenied):
            ex.review(self.ops,case.pk,decision="HOLD",notes="Hold",key=uuid4())
        with self.assertRaises(ValidationError):
            ex.review(self.reviewer,case.pk,decision="REINSPECT",notes="Verify",key=uuid4(),worker_id=self.worker.pk)
        key=uuid4()
        r,created=ex.review(self.reviewer,case.pk,decision="REINSPECT",notes="Verify",key=key,worker_id=self.second.pk)
        self.assertTrue(created)
        self.assertEqual(ex.review(self.reviewer,case.pk,decision="REINSPECT",notes="Verify",key=key,worker_id=self.second.pk),(r,False))
        with self.assertRaises(ValidationError):
            ex.review(self.reviewer,case.pk,decision="HOLD",notes="Different",key=key)
        with self.assertRaises(PermissionDenied):
            ex.reinspect(self.worker,case.pk,row=measured(self.plan)[0],reason="UNSPECIFIED",notes="Retest",key=uuid4())
        follow_key=uuid4()
        first=ex.reinspect(self.second,case.pk,row=measured(self.plan)[0],reason="UNSPECIFIED",notes="Retest",key=follow_key)
        self.assertEqual(ex.reinspect(self.second,case.pk,row=measured(self.plan)[0],reason="UNSPECIFIED",notes="Retest",key=follow_key),(first[0],False))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_PARTIAL")
        self.assertEqual(QAReport.objects.get(order=self.order).result,"PARTIAL")
        self.assertEqual(str(self.order.items.get().qty_approved),"0.500")
        self.assertEqual(first[0].condition,"PASS")
        self.assertTrue(ex.holding(self.order))
        login(self.client,self.second)
        self.assertContains(self.client.get(reverse("qa_exception_detail",args=[case.pk])),"Follow-up observation")
        self.assertNotContains(self.client.get(reverse("qa_exception_detail",args=[case.pk])),"Secret address")

    def test_http_upload_review_and_followup(self):
        login(self.client,self.worker)
        p=self.line.pk
        url=reverse("qa_inspection_detail",args=[self.plan.pk])
        self.assertEqual(self.client.post(url,{"action":"SUBMIT","revision":2,"key":str(uuid4()),
            f"observed_{p}":"0.75",f"accepted_{p}":"0",f"condition_{p}":"FAIL",f"identity_{p}":"yes",
            f"packaging_{p}":"yes",f"reason_{p}":"DAMAGE",f"photo_{p}":photo(),"notes":"Observed damage"}).status_code,302)
        case=QualityException.objects.get()
        self.assertTrue(QualityExceptionPhoto.objects.filter(exception=case).exists())
        login(self.client,self.reviewer)
        url=reverse("qa_exception_ops_detail",args=[case.pk])
        self.assertContains(self.client.get(url),"Record review")
        self.assertEqual(self.client.post(url,{"decision":"REINSPECT","worker":self.second.pk,"notes":"Check again","key":str(uuid4())}).status_code,302)
        login(self.client,self.second)
        url=reverse("qa_exception_detail",args=[case.pk])
        self.assertContains(self.client.get(url),"Record follow-up")
        self.assertEqual(self.client.post(url,{"condition":"PASS","observed":"0.75","accepted":"0.75","identity":"yes",
            "packaging":"yes","notes":"Follow-up only","key":str(uuid4())}).status_code,302)
        self.assertEqual(QualityReinspection.objects.count(),1)
        self.assertEqual(self.client.get(reverse("qa_order_review",args=[self.order.pk])).status_code,404)

    def test_visibility_revocation_and_production(self):
        case=self.case()
        foreign=staff("foreign-quality-review",Market.objects.create(name="Unrelated market"),"QA_READ",ex.REVIEW)
        with self.assertRaises(PermissionDenied):
            ex.review(foreign,case.pk,decision="HOLD",notes="Foreign",key=uuid4())
        with override_settings(DJANGO_ENV="production"):
            with self.assertRaises(PermissionDenied):
                ex.review(self.reviewer,case.pk,decision="HOLD",notes="Production",key=uuid4())
        ex.review(self.reviewer,case.pk,decision="REINSPECT",notes="Retest",key=uuid4(),worker_id=self.second.pk)
        RoleGrant.objects.filter(user=self.second,role="QA").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            ex.reinspect(self.second,case.pk,row=measured(self.plan)[0],reason="UNSPECIFIED",notes="Retest",key=uuid4())
        login(self.client,self.second)
        self.assertIn(self.client.get(reverse("qa_exception_detail",args=[case.pk])).status_code,(403,404))

    def test_database_guards_and_coverage(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL required")
        with self.assertRaises(IntegrityError), transaction.atomic():
            with patch("core_app.quality_exceptions.retain"):
                self.submit()
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS md6c_submission_coverage IMMEDIATE")
        case=self.case()
        with self.assertRaises(IntegrityError),transaction.atomic():
            QualityException.objects.filter(pk=case.pk).update(codes=["FORGED"])
        with self.assertRaises(IntegrityError),transaction.atomic():
            QualityExceptionReview.objects.create(exception=case,reviewer=self.ops,decision="HOLD",notes="Forged",key=uuid4())
        r,_=ex.review(self.reviewer,case.pk,decision="REINSPECT",notes="Verify",key=uuid4(),worker_id=self.second.pk)
        with self.assertRaises(IntegrityError),transaction.atomic():
            QualityReinspection.objects.create(review=r,inspector=self.second,observed="1",accepted="0.9",
                condition="PARTIAL",identity_ok=True,packaging_ok=True,notes="Forged",reason="UNSPECIFIED",
                codes=["EXCESS","CONDITION_REJECTED"],key=uuid4(),payload_hash="a"*64)


class QualityReviewConcurrencyTests(TransactionTestCase):
    def test_one_review_winner(self):
        order,plan,ops,worker=assigned()
        line=plan.lines.get()
        qa.submit(worker,plan.pk,revision=2,key=uuid4(),rows=[(line.pk,line.unit,"0.5","0.5","PARTIAL",True,True)],notes="Short")
        case=QualityException.objects.get()
        a=make_reviewer(order,"review-a");b=make_reviewer(order,"review-b")
        barrier=Barrier(2)
        def attempt(actor):
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                ex.review(actor,case.pk,decision="HOLD",notes="Continue hold",key=uuid4())
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt,[a,b])),[False,True])
        self.assertEqual(QualityExceptionReview.objects.count(),1)
