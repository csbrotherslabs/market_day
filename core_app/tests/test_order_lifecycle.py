"""MD4.E lifecycle policy, cancellation and exception evidence regressions."""
from decimal import Decimal as D
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core_app.models import Dispute, Order, OrderItem, OrderLifecycleEvent, OrderExceptionReview, StockMovement, QAProfile
from core_app.order_tracking import set_order_status, acknowledge_exception
from core_app.ordering import cancel_locked_order, seller_transition
from core_app.tests.role_fixtures import fixture_role
from core_app.tests.test_seller_orders import multi_fixture, order_for
from buyers_app.purchases import CANCELLATION


class OrderLifecycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.first, cls.second, cls.third = multi_fixture()
        cls.admin = User.objects.create_user("lifecycle-ops")
        fixture_role(cls.admin, "ADMIN_STAFF")
        cls.qa = User.objects.create_user("lifecycle-qa")
        fixture_role(cls.qa, "QA")
        QAProfile.objects.create(user=cls.qa, region="Greater Accra")

    def order(self):
        return order_for(self.buyer, [self.first, self.second])

    def ready(self, order):
        for seller in (self.first.seller, self.second.seller):
            seller_transition(order, seller, "confirm")
            seller_transition(order, seller, "qa_pending")

    def ops(self, order, action, **data):
        self.client.force_login(self.admin)
        return self.client.post(reverse("admin_order_detail", args=[order.pk]), {
            "action": action, "expected_status": order.status,
            "expected_revision": str(order.lifecycle_revision), **data})

    def test_created_and_cancelled_evidence_exact_once(self):
        order = self.order()
        total = order.total
        self.assertEqual(order.lifecycle_version, 1)
        self.assertTrue(cancel_locked_order(order, actor=self.admin))
        self.assertFalse(cancel_locked_order(order, actor=self.admin))
        self.assertEqual(list(order.lifecycle_events.values_list("revision", "action", "from_status", "to_status")),
                         [(0, "CREATE", "", "CREATED"), (1, "CANCEL", "CREATED", "CANCELLED")])
        self.assertEqual(order.total, total)
        self.assertEqual(StockMovement.objects.filter(order_item__order=order, kind="RELEASE").count(), 2)
        self.assertFalse(order.items.filter(reserved_qty__gt=0).exists())

    def test_invalid_jump_stale_instance_and_terminal_reopen(self):
        order = self.order()
        stale = Order.objects.get(pk=order.pk)
        with self.assertRaisesMessage(ValueError, "Invalid order lifecycle"):
            set_order_status(order, "DELIVERED", action="DRIVER_DELIVER", actor=self.admin)
        cancel_locked_order(order, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "Order changed"):
            set_order_status(stale, "DISPUTED", action="OPS_DISPUTE", actor=self.admin)
        with self.assertRaises(ValueError):
            set_order_status(order, "DISPUTED", action="OPS_DISPUTE", actor=self.admin)
        self.assertEqual(order.lifecycle_events.count(), 2)

    def test_qa_handoff_requires_evidence_and_blocks_cancel(self):
        order = self.order()
        self.ready(order)
        with self.assertRaisesMessage(ValueError, "evidence"):
            set_order_status(order, "QA_APPROVED", action="QA_INSPECT", actor=self.qa)
        with self.assertRaisesMessage(ValueError, "After QA"):
            cancel_locked_order(order, actor=self.admin)
        self.assertEqual(order.status, "QA_PENDING")
        self.assertEqual(StockMovement.objects.filter(order_item__order=order, kind="RELEASE").count(), 0)

    def test_real_partial_inspection_is_exception_not_cancellation(self):
        order = self.order()
        self.ready(order)
        total = order.total
        data = {"result": "PARTIAL", "notes": "Short quantity"}
        for index, item in enumerate(order.items.order_by("pk")):
            data[f"approved_{item.pk}"] = "0.25" if index == 0 else "0.75"
            data[f"condition_{item.pk}"] = "PARTIAL" if index == 0 else "PASS"
        self.client.force_login(self.qa)
        self.client.post(reverse("qa_order_review", args=[order.pk]), data)
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_PARTIAL")
        event = order.lifecycle_events.get(to_status="QA_PARTIAL")
        self.assertEqual(event.actor_id_snapshot, self.qa.pk)
        self.ops(order, "review_exception", event_id=event.pk, notes="Operational follow-up")
        self.assertTrue(OrderExceptionReview.objects.filter(event=event).exists())
        self.assertEqual(order.total, total)
        self.assertEqual(StockMovement.objects.filter(order_item__order=order, kind="RELEASE").count(), 0)

    def test_review_is_private_idempotent_and_has_no_commercial_effect(self):
        order = self.order()
        total = order.total
        self.ops(order, "mark_disputed", reason="Inspection follow-up")
        order.refresh_from_db()
        event = order.lifecycle_events.get(to_status="DISPUTED")
        other = self.order()
        with self.assertRaises(ValueError):
            acknowledge_exception(other, event.pk, self.admin, "Not this order")
        self.assertEqual(self.ops(order, "review_exception", event_id=event.pk, notes="Private operational review").status_code, 302)
        self.ops(order, "review_exception", event_id=event.pk, notes="Attempted replacement")
        review = OrderExceptionReview.objects.get(event=event)
        self.assertEqual(review.notes, "Private operational review")
        order.refresh_from_db()
        self.assertEqual((order.status, order.total, order.lifecycle_revision), ("DISPUTED", total, 1))
        self.assertEqual(StockMovement.objects.filter(order_item__order=order, kind="RELEASE").count(), 0)
        self.client.force_login(self.buyer)
        self.assertNotContains(self.client.get(reverse("buyer_order_detail", args=[order.pk])), review.notes)
        self.client.post(reverse("admin_order_detail", args=[order.pk]), {"action": "review_exception", "event_id": event.pk, "notes": "Buyer override"})
        self.assertEqual(OrderExceptionReview.objects.count(), 1)

    def test_cancellation_case_requires_actual_authorized_cancellation(self):
        order = self.order()
        case = Dispute.objects.create(order=order, opened_by=self.buyer, category=CANCELLATION, details="Request")
        self.client.force_login(self.admin)
        url = reverse("admin_disputes")
        data = {"dispute_id": case.pk, "expected_status": "OPEN", "status": "RESOLVED", "resolution_notes": "Reviewed"}
        self.client.post(url, data)
        case.refresh_from_db()
        self.assertEqual(case.status, "OPEN")
        self.ops(order, "cancel_order")
        self.client.post(url, data)
        case.refresh_from_db()
        self.assertEqual(case.status, "RESOLVED")
        order.refresh_from_db()
        self.assertEqual(order.status, "CANCELLED")

    def test_revision_prevents_stale_operator_form(self):
        order = self.order()
        response = self.ops(order, "mark_disputed", expected_revision="99", reason="Stale")
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
        self.assertEqual(order.lifecycle_events.count(), 1)

    def test_legacy_no_fabrication_then_observed_transition(self):
        order = Order.objects.create(buyer=self.buyer, status="DELIVERED", total=D("10"))
        self.assertFalse(order.lifecycle_events.exists())
        set_order_status(order, "DISPUTED", action="OPS_DISPUTE", actor=self.admin)
        event = order.lifecycle_events.get()
        self.assertEqual((order.lifecycle_version, event.revision, event.from_status, event.to_status),
                         (0, 1, "DELIVERED", "DISPUTED"))
        self.assertEqual(order.tracking_events.count(), 1)

    def test_missing_projection_is_blocking_and_diagnostic_contains_no_identity(self):
        order = self.order()
        order.tracking_events.all().delete()
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_order_integrity", stdout=out)
        self.assertIn("inconsistent observed tracking projections: 1", out.getvalue())
        self.assertNotIn(self.buyer.username, out.getvalue())

    def test_postgresql_guards_protect_transition_and_financial_evidence(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigger qualification")
        order = self.order()
        event = order.lifecycle_events.get()
        for mutate in (
                lambda: Order.objects.filter(pk=order.pk).update(status="DELIVERED"),
                lambda: Order.objects.filter(pk=order.pk).update(total=1),
                lambda: OrderItem.objects.filter(order=order).update(line_total=1),
                lambda: OrderLifecycleEvent.objects.filter(pk=event.pk).update(action="CANCEL"),
                lambda: OrderLifecycleEvent.objects.create(order=order, revision=9, from_status="CREATED",
                                                           to_status="DELIVERED", action="DRIVER_DELIVER")):
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutate()


class LifecycleMigrationTests(TransactionTestCase):
    def test_historical_order_preserved_and_reverse_refuses_observed_history(self):
        from django.db.migrations.executor import MigrationExecutor
        before = ("core_app", "0025_seller_orders")
        after = ("core_app", "0026_order_lifecycle")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        buyer = old.get_model("auth", "User").objects.create(username="pre-lifecycle-history")
        saved = old.get_model("core_app", "Order").objects.create(buyer_id=buyer.pk, status="QA_PARTIAL", total=D("22.52"))
        try:
            MigrationExecutor(connection).migrate([after])
            migrated = MigrationExecutor(connection)
            historical = migrated.loader.project_state([after]).apps.get_model("core_app", "Order")
            current = historical.objects.get(pk=saved.pk)
            self.assertEqual((current.lifecycle_version, current.lifecycle_revision, current.status, current.total),
                             (0, 0, "QA_PARTIAL", D("22.52")))
            self.assertFalse(current.lifecycle_events.exists())
            migrated.migrate(migrated.loader.graph.leaf_nodes())
            current = Order.objects.get(pk=saved.pk)
            set_order_status(current, "DISPUTED", action="OPS_DISPUTE", actor=User.objects.get(pk=buyer.pk))
            with self.assertRaisesMessage(RuntimeError, "preserve it"):
                MigrationExecutor(connection).migrate([before])
            self.assertEqual(historical.objects.get(pk=saved.pk).lifecycle_events.count(), 1)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
