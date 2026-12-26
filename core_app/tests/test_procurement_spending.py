"""Synthetic MD5.C spending tests, including PostgreSQL database and concurrency gates."""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from PIL import Image
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core_app import procurement_spending as spending
from core_app.models import (Market, OperationalCapability, ProcurementAuthorization, ProcurementCommitment,
    ProcurementReceipt, ProcurementReceiptLine, ProcurementReceiptReview, ProcurementTask, StockMovement)
from core_app.tests.test_procurement_foundation import dispatcher, worker, order_for, ready, run
from core_app.tests.test_seller_orders import multi_fixture
from core_app.staff_mfa import SESSION


def staff(name, market, *codes):
    user = dispatcher(name, market, assign=False)
    for code in codes:
        OperationalCapability.objects.create(grant=user.role_grants.get(role="ADMIN_STAFF"), code=code)
    return user


def photo(color="red"):
    b = BytesIO()
    Image.new("RGB", (32, 24), color).save(b, "PNG")
    return SimpleUploadedFile("receipt.png", b.getvalue(), content_type="image/png")


def fixture():
    buyer, first, second, third = multi_fixture()
    market = first.store.market
    runner = worker("spend-worker", market)
    ops = dispatcher("spend-dispatch", market)
    authorizer = staff("spend-authorize", market, spending.AUTHORIZE, spending.VERIFY)
    reviewer = staff("spend-reviewer", market, spending.VERIFY)
    order, _, _ = order_for(buyer, [first])
    ready(order, first.seller)
    task = ProcurementTask.objects.get(seller_order__order=order)
    run(ops, task, "ASSIGN", worker_id=runner.pk)
    run(runner, task, "ACCEPT")
    task.refresh_from_db()
    return buyer, runner, ops, authorizer, reviewer, order, task


def authorize(authorizer, task, ceiling="20.00", key=None, expires=None):
    return spending.authorize(authorizer, task.pk, ceiling=ceiling, revision=task.revision,
        expires_at=expires or timezone.now()+timedelta(hours=1), key=key or uuid4())[0]


def commit(runner, task, auth, amount="10.00", key=None):
    return spending.commit(runner, task.pk, auth.pk, amount=amount, key=key or uuid4())[0]


def receipt(runner, task, commitment, *, reference="T-001", color="red", key=None, **kwargs):
    line = task.lines.select_related("order_item").first()
    options = dict(reference=reference, amount="2.00", lines=[(line.pk,line.order_item.unit_snapshot,"0.5","4.00")], upload=photo(color), key=key or uuid4())
    options.update(kwargs)
    return spending.submit_receipt(runner, task.pk, commitment.pk, **options)


class SpendingTests(TestCase):
    def setUp(self):
        self.buyer, self.runner, self.ops, self.authorizer, self.reviewer, self.order, self.task = fixture()

    def authorization(self, ceiling="20.00"):
        return authorize(self.authorizer,self.task,ceiling)

    def receipt(self, **kwargs):
        auth = self.authorization()
        commitment = commit(self.runner,self.task,auth)
        return auth, commitment, receipt(self.runner,self.task,commitment,**kwargs)[0]

    def login(self, user):
        self.client.force_login(user)
        session = self.client.session
        session[SESSION] = getattr(user,"_staff_mfa",None)
        session.save()

    def test_explicit_ceiling_replay_precision_and_no_self_authorization(self):
        key, expiration = uuid4(), timezone.now()+timedelta(hours=1)
        auth = authorize(self.authorizer,self.task,"20.00",key,expiration)
        replay = authorize(self.authorizer,self.task,"20.00",key,expiration)
        self.assertEqual(auth.pk,replay.pk)
        with self.assertRaises(ValidationError):
            authorize(self.authorizer,self.task,"21.00",key,expiration)
        with self.assertRaises(ValidationError):
            self.authorization("21.00")
        for invalid in ("0","1.001","NaN",1.2):
            with self.assertRaises(ValidationError):
                self.authorization(invalid)
        for actor in (self.ops,self.runner,self.reviewer,self.buyer):
            with self.assertRaises(PermissionDenied):
                authorize(actor,self.task)

    def test_commitment_cap_replay_expiry_and_assignment_hold(self):
        auth = self.authorization()
        key = uuid4()
        c = commit(self.runner,self.task,auth,"12",key)
        self.assertEqual(commit(self.runner,self.task,auth,"12",key).pk,c.pk)
        with self.assertRaises(ValidationError):
            commit(self.runner,self.task,auth,"12.01",key)
        with self.assertRaises(ValidationError):
            commit(self.runner,self.task,auth,"8.01")
        with self.assertRaises(ValidationError):
            spending.revoke(self.authorizer,self.task.pk,auth.pk,key=uuid4())
        with self.assertRaises(ValidationError):
            run(self.ops,self.task,"WITHDRAW",reason="REQUESTED")
        with patch("core_app.procurement_spending.timezone") as clock:
            clock.now.return_value=auth.expires_at+timedelta(seconds=1)
            with self.assertRaises(ValidationError):
                commit(self.runner,self.task,auth,"1")

    def test_revoke_unused_allows_withdrawal_and_rejects_commit(self):
        auth = self.authorization()
        key=uuid4()
        a,created = spending.revoke(self.authorizer,self.task.pk,auth.pk,key=key)
        b,created2 = spending.revoke(self.authorizer,self.task.pk,auth.pk,key=key)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(a.pk,b.pk)
        with self.assertRaises(ValidationError):
            commit(self.runner,self.task,auth)
        run(self.ops,self.task,"WITHDRAW",reason="REQUESTED")

    def test_actual_plus_outstanding_before_and_after_independent_review(self):
        original = (self.order.total,self.order.subtotal,StockMovement.objects.count())
        auth,c,r = self.receipt()
        self.assertEqual(spending.budget(auth),dict(used=Decimal("10"),observed=Decimal("2"),outstanding=Decimal("8"),remaining=Decimal("10")))
        for actor in (self.authorizer,self.runner,self.ops):
            with self.assertRaises(PermissionDenied):
                spending.review_receipt(actor,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())
        key = uuid4()
        v, created = spending.review_receipt(self.reviewer,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=key)
        replay, created2 = spending.review_receipt(self.reviewer,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=key)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(v.pk,replay.pk)
        self.assertEqual(spending.budget(auth),dict(used=Decimal("2"),observed=Decimal("2"),outstanding=Decimal("0"),remaining=Decimal("18")))
        commit(self.runner,self.task,auth,"18")
        self.order.refresh_from_db()
        self.assertEqual((self.order.total,self.order.subtotal,StockMovement.objects.count()),original)

    def test_rejected_receipt_retains_commitment_and_blocks_more(self):
        auth,c,r = self.receipt()
        spending.review_receipt(self.reviewer,self.task.pk,r.pk,decision="REJECTED",reason="MISMATCH",key=uuid4())
        self.assertEqual(spending.budget(auth)["used"],Decimal("10"))
        with self.assertRaises(ValidationError):
            commit(self.runner,self.task,auth,"1")
        with self.assertRaises(ValidationError):
            spending.review_receipt(self.reviewer,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())

    def test_receipt_exact_rounding_plan_duplicate_and_replay(self):
        auth=self.authorization()
        c=commit(self.runner,self.task,auth)
        line=self.task.lines.select_related("order_item").first()
        key=uuid4()
        values=[(line.pk,line.order_item.unit_snapshot,"0.25","2.02")]
        r,created=receipt(self.runner,self.task,c,key=key,amount="0.51",lines=values)
        replay,created2=receipt(self.runner,self.task,c,key=key,amount="0.51",lines=values)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(r.pk,replay.pk)
        self.assertEqual(r.lines.get().amount,Decimal("0.51"))
        c2=commit(self.runner,self.task,auth)
        for kwargs in (dict(reference="T-001",color="blue"),dict(reference="T-002",color="red"),
            dict(reference="T-003",color="blue",amount="0.50",lines=values),
            dict(reference="T-004",color="blue",amount="21",lines=[(line.pk,line.order_item.unit_snapshot,"0.5","42")]),
            dict(reference="T-005",color="blue",lines=[(line.pk,"piece","0.5","4")]),
            dict(reference="T-006",color="blue",amount="3.00",lines=[(line.pk,line.order_item.unit_snapshot,str(line.order_item.qty_requested),"4")])):
            with self.assertRaises(ValidationError):
                receipt(self.runner,self.task,c2,**kwargs)
        self.assertEqual(ProcurementReceipt.objects.count(),1)

    def test_invalid_upload_and_rollback(self):
        auth=self.authorization()
        c=commit(self.runner,self.task,auth)
        with self.assertRaises(ValidationError):
            receipt(self.runner,self.task,c,upload=SimpleUploadedFile("fake.png",b"not an image"))
        with patch("core_app.procurement_spending.record_audit",side_effect=ValueError("injected")):
            with self.assertRaises(ValueError):
                receipt(self.runner,self.task,c)
        self.assertFalse(ProcurementReceipt.objects.exists())
        self.assertFalse(ProcurementReceiptLine.objects.exists())
        self.assertEqual(spending.budget(auth)["remaining"],Decimal("10"))

    def test_private_receipt_http_permissions_and_render(self):
        auth,c,r=self.receipt()
        detail=reverse("procurement_spending_dispatch",args=[self.task.pk])
        image=reverse("procurement_receipt_photo_dispatch",args=[self.task.pk,r.pk])
        worker_image=reverse("procurement_receipt_photo_worker",args=[self.task.pk,r.pk])
        self.login(self.reviewer)
        response=self.client.get(detail)
        self.assertContains(response,"View private receipt photo")
        self.assertNotContains(response,"Secret buyer address")
        response=self.client.get(image)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response["Content-Type"],"image/webp")
        self.assertIn("no-store",response["Cache-Control"])
        self.assertEqual(response["X-Content-Type-Options"],"nosniff")
        self.login(self.ops)
        self.assertEqual(self.client.get(image).status_code,404)
        self.login(self.runner)
        self.assertEqual(self.client.get(worker_image).status_code,200)
        self.assertContains(self.client.get(reverse("procurement_spending_worker",args=[self.task.pk])),"Receipt")
        self.login(self.buyer)
        self.assertEqual(self.client.get(worker_image).status_code,404)

    def test_production_disabled_and_current_mfa_required(self):
        with override_settings(DJANGO_ENV="production"), self.assertRaises(PermissionDenied):
            self.authorization()
        self.authorizer._staff_mfa=None
        with self.assertRaises(PermissionDenied):
            self.authorization()

    def test_wrong_market_and_revoked_authority_denied(self):
        other=Market.objects.create(name="Foreign market",city="Tema",region="Greater Accra")
        outsider=staff("foreign-authorizer",other,spending.AUTHORIZE,spending.VERIFY)
        with self.assertRaises(PermissionDenied):
            authorize(outsider,self.task)
        auth,c,r=self.receipt()
        with self.assertRaises(PermissionDenied):
            spending.review_receipt(outsider,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())
        self.login(outsider)
        self.assertEqual(self.client.get(reverse("procurement_receipt_photo_dispatch",args=[self.task.pk,r.pk])).status_code,404)
        self.reviewer.role_grants.filter(role="ADMIN_STAFF").update(status="REVOKED",revoked_at=timezone.now())
        with self.assertRaises(PermissionDenied):
            spending.review_receipt(self.reviewer,self.task.pk,r.pk,decision="VERIFIED",reason="MATCHED",key=uuid4())

    def test_expired_authorization_still_retains_prior_receipt_evidence(self):
        auth=self.authorization()
        c=commit(self.runner,self.task,auth)
        with patch("core_app.procurement_spending.timezone") as clock:
            clock.now.return_value=auth.expires_at+timedelta(seconds=1)
            # Existing commitment can be reconciled, but no new authorization is inferred.
            with self.assertRaises(ValidationError):
                commit(self.runner,self.task,auth,"1")
            r,_=receipt(self.runner,self.task,c)
        self.assertEqual(r.amount,Decimal("2"))

    def test_database_immutable_and_structural_guard(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL triggers")
        auth,c,r=self.receipt()
        for mutate in (lambda: ProcurementAuthorization.objects.filter(pk=auth.pk).update(ceiling=99),
            lambda: ProcurementCommitment.objects.create(authorization=auth,worker=self.runner,amount=99,key=uuid4()),
            lambda: ProcurementReceipt.objects.filter(pk=r.pk).update(amount=1),
            lambda: ProcurementReceiptLine.objects.filter(receipt=r).update(quantity=1),
            lambda: ProcurementReceiptReview.objects.create(receipt=r,reviewer=self.authorizer,decision="VERIFIED",reason="MATCHED",key=uuid4())):
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutate()


class SpendingConcurrencyTests(TransactionTestCase):
    def test_cap_contention_and_deferred_receipt_projection(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL locks and constraints")
        buyer, runner, ops, approver, reviewer, order, task=fixture()
        auth=authorize(approver,task,"10")
        barrier=Barrier(2)
        def reserve(_):
            try:
                actor=User.objects.get(pk=runner.pk)
                actor._staff_mfa=runner._staff_mfa
                barrier.wait(timeout=10)
                commit(actor,task,auth,"6")
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(reserve,range(2))),[False,True])
        c=auth.commitments.get()
        # Structurally missing receipt lines fail at the transaction boundary.
        from core_app.utils.private_evidence import sanitize_photo
        data=sanitize_photo(photo("green"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProcurementReceipt.objects.create(commitment=c,task=task,submitted_by=runner,reference="FAKE",amount=1,
                key=uuid4(),line_count=1,image_webp=data,image_sha256=hashlib.sha256(data).hexdigest(),payload_hash="b"*64)
        self.assertFalse(ProcurementReceipt.objects.exists())
        receipt(runner,task,c)
        self.assertEqual(ProcurementReceipt.objects.count(),1)
