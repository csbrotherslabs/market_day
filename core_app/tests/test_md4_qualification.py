"""Cross-workspace acceptance of real synthetic, versioned order transactions."""
from decimal import Decimal as D
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import TestCase
from django.urls import reverse

from core_app.models import DeliveryAssignment, DeliveryEvidence, DriverProfile, QAProfile, QAReport, StockMovement
from core_app.ordering import place_order, seller_transition, cancel_locked_order
from core_app.tests.role_fixtures import fixture_role
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_driver_workspace import photo


class MD4QualificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.first, cls.second, cls.third = multi_fixture()
        cls.qa = User.objects.create_user("md4-qualification-qa")
        cls.ops = User.objects.create_user("md4-qualification-ops")
        cls.driver = User.objects.create_user("md4-qualification-driver")
        fixture_role(cls.qa, "QA")
        fixture_role(cls.ops, "ADMIN_STAFF")
        fixture_role(cls.driver, "DRIVER")
        QAProfile.objects.create(user=cls.qa, region="Greater Accra")
        DriverProfile.objects.create(user=cls.driver)

    def report(self, fail=False, **kwargs):
        out = StringIO()
        if fail:
            with self.assertRaises(CommandError):
                call_command("check_order_readiness", stdout=out, **kwargs)
        else:
            call_command("check_order_readiness", stdout=out, **kwargs)
        self.assertNotIn(self.buyer.username, out.getvalue())
        self.assertNotIn("Private synthetic address", out.getvalue())
        return out.getvalue()

    def place(self):
        cart, token = quote_order(self.buyer, [self.first, self.second, self.third])
        order, created = place_order(self.buyer, cart, token, "Private synthetic address", "", "123")
        self.assertTrue(created)
        replay, created = place_order(self.buyer, cart, token, "Changed", "", "456")
        self.assertFalse(created)
        self.assertEqual(replay.pk, order.pk)
        return order

    def deliver(self):
        order = self.place()
        for seller in (self.first.seller, self.second.seller):
            seller_transition(order, seller, "confirm")
            seller_transition(order, seller, "qa_pending")
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_PENDING")
        self.client.force_login(self.qa)
        url = reverse("qa_order_review", args=[order.pk])
        data = {"result": "APPROVED"}
        for item in order.items.all():
            data[f"approved_{item.pk}"] = "0.75"
            data[f"condition_{item.pk}"] = "PASS"
        self.client.post(url, data)
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_APPROVED")
        self.client.post(url, {"action": "pack", "packed": "yes"})
        order.refresh_from_db()
        self.assertEqual(order.status, "DRIVER_PENDING_ASSIGNMENT")
        self.client.force_login(self.ops)
        ops_url = reverse("admin_order_detail", args=[order.pk])
        def dispatch():
            order.refresh_from_db()
            self.client.force_login(self.ops)
            self.client.post(ops_url, {"action": "assign_driver", "driver_id": self.driver.pk,
                "expected_status": order.status, "expected_revision": order.lifecycle_revision})
            return DeliveryAssignment.objects.get(order=order)
        assignment = dispatch()
        url = reverse("driver_assignment_detail", args=[assignment.pk])
        self.client.force_login(self.driver)
        self.client.post(url, {"action": "decline", "reason": "UNAVAILABLE", "dispatch_version": assignment.dispatch_version})
        order.refresh_from_db()
        self.assertEqual(order.status, "DRIVER_PENDING_ASSIGNMENT")
        assignment = dispatch()
        self.assertEqual(assignment.dispatch_version, 2)
        self.client.force_login(self.driver)
        for action, data in (("accept", {}), ("pickup", {"package_verified": "yes"}),
                             ("out_for_delivery", {}), ("delivered", {"recipient": "BUYER",
                              "handoff_confirmed": "yes", "proof_image": photo()})):
            self.client.post(url, {"action": action, "dispatch_version": assignment.dispatch_version, **data})
        order.refresh_from_db()
        self.assertEqual(order.status, "DELIVERED")
        return order

    def test_full_multiseller_delivery_and_reassignment(self):
        order = self.deliver()
        self.assertEqual((order.total, order.subtotal), (D("31.55"), D("16.55")))
        self.assertEqual(order.seller_orders.count(), 2)
        self.assertEqual(StockMovement.objects.filter(order_item__order=order, kind="RESERVE").count(), 3)
        self.assertEqual(DeliveryEvidence.objects.count(), 1)
        self.assertIn("Integrated order integrity passed", self.report(require_postgresql=connection.vendor == "postgresql"))
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(reverse("buyer_order_detail", args=[order.pk])), "Delivered")

    def test_retained_evidence_loss_detected_and_not_repaired(self):
        order = self.deliver()
        DeliveryEvidence.objects.filter(assignment__order=order).delete()
        self.assertIn("missing or inconsistent retained fulfillment evidence: 1", self.report(fail=True))
        self.assertFalse(DeliveryEvidence.objects.exists())
        self.assertEqual(QAReport.objects.get(order=order).result, "APPROVED")
        order.refresh_from_db()
        self.assertEqual(order.status, "DELIVERED")

    def test_cancellation_integrated_report_read_only(self):
        order = self.place()
        cancel_locked_order(order, actor=self.ops)
        cancel_locked_order(order, actor=self.ops)
        before = list(StockMovement.objects.values_list("pk", "kind"))
        self.assertEqual(len([p for p in before if p[1] == "RELEASE"]), 3)
        self.assertIn("Integrated order integrity passed", self.report())
        self.assertEqual(before, list(StockMovement.objects.values_list("pk", "kind")))
        self.assertFalse(order.items.filter(reserved_qty__gt=0).exists())

    def test_disabled_guard_blocks_release(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL guard qualification")
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_order DISABLE TRIGGER md4_order_lifecycle")
            self.assertIn("missing lifecycle guards: 1", self.report(fail=True, require_postgresql=True))
            transaction.set_rollback(True)
        self.assertIn("missing lifecycle guards: 0", self.report(require_postgresql=True))
