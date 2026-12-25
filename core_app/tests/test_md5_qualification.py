"""MD5 read-only qualification of retained evidence, including real PostgreSQL corruption probes."""
from datetime import timedelta
from io import StringIO
from uuid import uuid4
from django.core.management import call_command, CommandError
from django.db import connection, transaction
from django.test import TestCase
from django.utils import timezone
from core_app import procurement_handoff as handoff, procurement_exceptions as exc, procurement_spending as spending
from core_app.models import (ProcurementReceipt, ProcurementEvent, StockMovement, DeliveryAssignment,
    DeliveryEvidence, DriverProfile, RoleGrant, PersonnelApplication)
from core_app.tests.test_procurement_spending import fixture, staff, authorize
from core_app.tests.test_procurement_handoff import verified, values, qa
from core_app.tests.test_staff_authority import account
from core_app.tests.test_driver_workspace import photo
from core_app.tests.test_procurement_workspace import login
from core_app.tests.test_procurement_exceptions import setup, shortage
from django.urls import reverse


class ProcurementQualificationTests(TestCase):
    def report(self, *, fail=False, integrated=False):
        out = StringIO()
        command = "check_procurement_readiness" if integrated else "check_procurement_integrity"
        args = dict(stdout=out, require_postgresql=connection.vendor=="postgresql")
        if fail:
            with self.assertRaises(CommandError):
                call_command(command, **args)
        else:
            call_command(command, **args)
        result = out.getvalue()
        self.assertNotIn("Secret buyer address", result)
        self.assertNotIn("spend-worker", result)
        return result

    def test_retained_custody_packing_and_integrated_report_no_financial_mutation(self):
        buyer, runner, ops, approver, verifier, order, task = fixture()
        initial = (order.total, order.subtotal, list(StockMovement.objects.values_list("pk","kind")))
        receiver = staff("qualification-receiver",order.market,handoff.RECEIVE)
        auth, receipt = verified(runner,task,approver,verifier)
        handoff.submit(runner,task.pk,values=values(task),key=uuid4())
        self.assertIn("custody offers awaiting receipt: 1",self.report())
        handoff.accept(receiver,task.pk,values=values(task),key=uuid4())
        inspector = qa("qualification-inspector",order.market)
        login(self.client,inspector)
        url=reverse("qa_order_review",args=[order.pk])
        data={"result":"APPROVED","action":"inspect"}
        for line in order.items.all():
            data.update({f"approved_{line.pk}":str(line.qty_requested),f"condition_{line.pk}":"PASS"})
        self.assertEqual(self.client.post(url,data).status_code,302)
        self.assertEqual(self.client.post(url,{"action":"pack","packed":"yes"}).status_code,302)
        order.refresh_from_db()
        self.assertEqual(order.status,"DRIVER_PENDING_ASSIGNMENT")
        dispatch=staff("qualification-dispatch",order.market,"ORDER_READ","ORDER_DISPATCH")
        driver=account("qualification-driver")
        grant=RoleGrant.objects.create(user=driver,role="DRIVER",scope="ASSIGNED",source="APPROVED")
        PersonnelApplication.objects.create(user=driver,market=order.market,role="DRIVER",status="APPROVED",
            verification_at=timezone.now(),reviewed_at=timezone.now(),reviewed_by=dispatch,reason="CHECKS_PASSED",grant=grant)
        DriverProfile.objects.create(user=driver)
        login(self.client,dispatch)
        self.client.post(reverse("admin_order_detail",args=[order.pk]),{"action":"assign_driver","driver_id":driver.pk,
            "expected_status":order.status,"expected_revision":order.lifecycle_revision})
        assignment=DeliveryAssignment.objects.get(order=order)
        login(self.client,driver)
        url=reverse("driver_assignment_detail",args=[assignment.pk])
        for action,data in (("accept",{}),("pickup",{"package_verified":"yes"}),("out_for_delivery",{}),
            ("delivered",{"recipient":"BUYER","handoff_confirmed":"yes","proof_image":photo()})):
            self.assertEqual(self.client.post(url,{"action":action,"dispatch_version":assignment.dispatch_version,**data}).status_code,302)
        order.refresh_from_db()
        self.assertEqual(order.status,"DELIVERED")
        self.assertTrue(DeliveryEvidence.objects.filter(assignment=assignment).exists())
        self.assertIn("Integrated procurement integrity passed",self.report(integrated=True))
        self.assertEqual((order.total,order.subtotal,list(StockMovement.objects.values_list("pk","kind"))),initial)

    def test_nonbinding_consent_and_ops_report_remain_review_only(self):
        buyer,runner,ops,approver,verifier,order,task,reviewer,line,seller,offer=setup()
        case=shortage(runner,task,line)
        proposal=exc.propose(reviewer,task.pk,case.pk,offer_id=offer.pk,requested_quantity=line.order_item.qty_requested,
                             expires_at=timezone.now()+timedelta(hours=1),key=uuid4())[0]
        exc.respond(seller,proposal.pk,party="SELLER",accepted=True,key=uuid4())
        exc.respond(buyer,proposal.pk,party="BUYER",accepted=True,key=uuid4())
        exc.report(reviewer,task.pk,kind="OVER_BUDGET",observed_amount="1.00",operations=True,key=uuid4())
        self.assertIn("unresolved exceptions: 2",self.report())

    def test_revoked_and_expired_unused_authorization(self):
        buyer,runner,ops,approver,verifier,order,task=fixture()
        auth=authorize(approver,task)
        spending.revoke(approver,task.pk,auth.pk,key=uuid4())
        from core_app.tests.test_procurement_foundation import run
        run(ops,task,"WITHDRAW",reason="REQUESTED")
        self.assertIn("invalid authorization or budget: 0",self.report())

    def test_disabled_guard_and_receipt_payload_corruption_detected_without_repair(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL guard qualification")
        buyer,runner,ops,approver,verifier,order,task=fixture()
        auth,receipt=verified(runner,task,approver,verifier)
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                cursor.execute("ALTER TABLE core_app_procurementreceipt DISABLE TRIGGER md5c_immutable")
            ProcurementReceipt.objects.filter(pk=receipt.pk).update(payload_hash="0"*64)
            result=self.report(fail=True)
            self.assertIn("missing procurement guards: 1",result)
            self.assertIn("invalid receipt evidence: 1",result)
            self.assertEqual(ProcurementReceipt.objects.get(pk=receipt.pk).payload_hash,"0"*64)
            transaction.set_rollback(True)
        self.assertIn("invalid receipt evidence: 0",self.report())

    def test_assignment_hash_tamper_detected(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL guard qualification")
        _,_,_,_,_,_,task=fixture()
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                cursor.execute("ALTER TABLE core_app_procurementevent DISABLE TRIGGER md5_event")
            ProcurementEvent.objects.filter(task=task,revision=1).update(payload_hash="0"*64)
            self.assertIn("invalid assignment chains: 1",self.report(fail=True))
            transaction.set_rollback(True)
        self.assertIn("invalid assignment chains: 0",self.report())
