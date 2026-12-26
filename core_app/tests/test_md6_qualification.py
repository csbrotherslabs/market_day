"""MD6.G integrated reconciliation against real synthetic workflow evidence."""
from io import StringIO
from uuid import uuid4
from django.core.management import call_command, CommandError
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core_app import custody, packaging, quality_exceptions, qa_inspection
from core_app.models import CustodyReceipt, PackageManifest, QualityException
from core_app.order_tracking import set_order_status
from core_app.tests.test_md6_workspace import released_fixture
from core_app.tests.test_md6_packaging import multi, exact, seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_spending import photo
from core_app.tests.test_procurement_workspace import login
from core_app.tests.test_md6_inspection import inspector, measured
from core_app.tests.test_md6_quality_exceptions import assigned, make_reviewer


class FulfillmentQualificationTests(TestCase):
    def check_integrity(self):
        output = StringIO()
        call_command("check_fulfillment_integrity", stdout=output, require_postgresql=connection.vendor == "postgresql")
        result = output.getvalue()
        self.assertIn("Fulfillment structural integrity passed", result)
        self.assertNotIn("Secret address", result)
        self.assertNotIn("SEAL-001", result)
        return result

    def test_held_reinspection_and_photo_evidence(self):
        order, plan, ops, qa = assigned()
        line = plan.lines.get()
        qa_inspection.submit(qa, plan.pk, revision=2, key=uuid4(),
            rows=[(line.pk, line.unit, "0.5", "0.5", "PARTIAL", True, True)],
            notes="Observed shortage", photos={line.pk: photo()})
        case = QualityException.objects.get(observation__line=line)
        reviewer = make_reviewer(order)
        second = inspector("qualification-reinspection", order.market)
        quality_exceptions.review(reviewer, case.pk, decision="REINSPECT", notes="Verify independently", key=uuid4(), worker_id=second.pk)
        quality_exceptions.reinspect(second, case.pk, row=measured(plan)[0], reason="UNSPECIFIED",
                                    notes="Later observation", key=uuid4())
        result = self.check_integrity()
        self.assertIn("Observed versioned fulfillment orders checked: 1", result)
        self.assertIn("invalid quality exception: 0", result)

    def test_multi_seller_manifest_revisions_and_payload_tamper(self):
        order, plan, ops, qa = multi()
        packaging.draft(qa, plan.pk, revision=0, packages=exact(plan), key=uuid4())
        lines = list(plan.lines.order_by("pk"))
        packages = [("BOX", [(p.pk, p.unit, str(p.requested))]) for p in lines]
        manifest, _ = packaging.draft(qa, plan.pk, revision=1, packages=packages, key=uuid4())
        for p in manifest.packages.all():
            seal(qa, plan, manifest, p, code=f"QUAL-{p.position:03}")
        packaging.release(qa, plan.pk, revision=2, confirmed=True, key=uuid4())
        self.check_integrity()
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                cursor.execute("ALTER TABLE core_app_packagemanifest DISABLE TRIGGER md6d_immutable")
            PackageManifest.objects.filter(pk=manifest.pk).update(payload_hash="0"*64)
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_packagemanifest ENABLE TRIGGER md6d_immutable")
            output = StringIO()
            with self.assertRaises(CommandError):
                call_command("check_fulfillment_integrity", stdout=output, require_postgresql=True)
            self.assertIn("invalid package manifest: 1", output.getvalue())

    def test_decline_reassign_receipt_and_delivery(self):
        order, plan, qa, ops, worker, release = released_fixture()
        self.assertIn("released orders awaiting dispatch: 1", self.check_integrity())
        d, _ = custody.dispatch(ops, order.pk, driver_id=worker.pk, revision=order.lifecycle_revision, key=uuid4())
        custody.decide(worker, d.pk, version=1, accepted=False, reason="UNAVAILABLE", key=uuid4())
        self.check_integrity()
        second = driver("qualification-driver-two", order.market, ops)
        order.refresh_from_db()
        d, _ = custody.dispatch(ops, order.pk, driver_id=second.pk, revision=order.lifecycle_revision, key=uuid4())
        custody.decide(second, d.pk, version=2, accepted=True, key=uuid4())
        rows = custody.expected_rows(release)
        custody.handoff(qa, d.pk, version=2, rows=rows, key=uuid4())
        custody.handoff(second, d.pk, version=2, rows=rows, key=uuid4(), receive=True)
        self.check_integrity()
        order.refresh_from_db()
        set_order_status(order, "OUT_FOR_DELIVERY", action="DRIVER_OUT", actor=second)
        login(self.client, second)
        response = self.client.post(reverse("driver_assignment_detail", args=[d.assignment_id]), {
            "action": "delivered", "dispatch_version": 2, "recipient": "BUYER",
            "handoff_confirmed": "yes", "proof_image": photo()})
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "DELIVERED")
        self.check_integrity()
        output = StringIO()
        call_command("check_fulfillment_readiness", stdout=output, require_postgresql=connection.vendor == "postgresql")
        self.assertIn("Integrated fulfillment integrity passed", output.getvalue())

    def test_custody_issue_holds_released_order(self):
        order, plan, qa, ops, worker, release = released_fixture()
        d, _ = custody.dispatch(ops, order.pk, driver_id=worker.pk, revision=order.lifecycle_revision, key=uuid4())
        custody.decide(worker, d.pk, version=1, accepted=True, key=uuid4())
        custody.handoff(qa, d.pk, version=1, rows=custody.expected_rows(release), key=uuid4())
        custody.issue(worker, d.pk, version=1, reason="SEAL", notes="Observed mismatch", key=uuid4())
        self.check_integrity()

    def test_missing_guard_detected_without_orders(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL guards")
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE core_app_custodyreceipt DISABLE TRIGGER md6e_immutable")
        output = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_fulfillment_integrity", stdout=output, require_postgresql=True)
        self.assertIn("missing fulfillment guards: 1", output.getvalue())

    def test_tampered_receipt_detected_even_after_guard_restored(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL guards")
        order, plan, qa, ops, worker, release = released_fixture()
        d, _ = custody.dispatch(ops, order.pk, driver_id=worker.pk, revision=order.lifecycle_revision, key=uuid4())
        custody.decide(worker, d.pk, version=1, accepted=True, key=uuid4())
        rows = custody.expected_rows(release)
        custody.handoff(qa, d.pk, version=1, rows=rows, key=uuid4())
        receipt, _ = custody.handoff(worker, d.pk, version=1, rows=rows, key=uuid4(), receive=True)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("ALTER TABLE core_app_custodyreceipt DISABLE TRIGGER md6e_immutable")
        # Simulate an offline integrity violation; restore guard before qualification.
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE core_app_custodyreceipt DISABLE TRIGGER md6e_projection")
        CustodyReceipt.objects.filter(pk=receipt.pk).update(observations=[])
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE core_app_custodyreceipt ENABLE TRIGGER md6e_immutable")
            cursor.execute("ALTER TABLE core_app_custodyreceipt ENABLE TRIGGER md6e_projection")
        output = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_fulfillment_integrity", stdout=output, require_postgresql=True)
        self.assertIn("invalid custody dispatch: 1", output.getvalue())
        self.assertIn("missing fulfillment guards: 0", output.getvalue())


class FulfillmentMigrationQualificationTests(TransactionTestCase):
    def test_prior_orders_preserved_and_retained_custody_blocks_downgrade(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL migration guards")
        from django.db.migrations.executor import MigrationExecutor
        from core_app.models import Order, InspectionPlan, CustodyDispatch
        prior = ("core_app", "0030_procurement_handoff")
        executor = MigrationExecutor(connection)
        executor.migrate([prior])
        try:
            historical = MigrationExecutor(connection).loader.project_state([prior]).apps
            buyer = historical.get_model("auth", "User").objects.create(username="md6-legacy-buyer")
            legacy = historical.get_model("core_app", "Order").objects.create(
                buyer_id=buyer.pk, status="QA_PARTIAL", total="8.23")
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            migrated = Order.objects.get(pk=legacy.pk)
            self.assertEqual((migrated.fulfillment_version, migrated.status, str(migrated.total)), (0, "QA_PARTIAL", "8.23"))
            self.assertFalse(InspectionPlan.objects.filter(order=migrated).exists())
            order, plan, qa, ops, worker, release = released_fixture()
            dispatch, _ = custody.dispatch(ops, order.pk, driver_id=worker.pk, revision=order.lifecycle_revision, key=uuid4())
            with self.assertRaisesMessage(RuntimeError, "Retained custody evidence prevents downgrade"):
                MigrationExecutor(connection).migrate([("core_app", "0033_package_manifests")])
            self.assertTrue(CustodyDispatch.objects.filter(pk=dispatch.pk).exists())
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
