"""MD5.B synthetic preparation only, including real PostgreSQL contention."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from core_app import procurement, personnel
from core_app.models import (ErrandProfile, Market, RoleGrant, OperationalCapability, Order,
    ProcurementEvent, ProcurementTask, ProcurementAssignment, ProcurementLine, StockMovement)
from core_app.ordering import place_order, seller_transition, cancel_locked_order
from core_app.order_tracking import set_order_status
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_staff_authority import account, proof
from core_app.grants import provision_development_grant
from core_app.staff_mfa import SESSION


def worker(name, market):
    user = account(name)
    RoleGrant.objects.create(user=user, role="ERRAND", scope="MARKET", source="APPROVED", market=market)
    ErrandProfile.objects.create(user=user)
    proof(user)
    return user


def dispatcher(name, market, *, assign=True):
    user = account(name)
    grant = RoleGrant.objects.create(user=user, role="ADMIN_STAFF", scope="MARKET", source="APPROVED", market=market)
    OperationalCapability.objects.create(grant=grant, code="PROCUREMENT_READ")
    if assign:
        OperationalCapability.objects.create(grant=grant, code="PROCUREMENT_ASSIGN")
    proof(user)
    return user


def order_for(buyer, products, version=1):
    cart, token = quote_order(buyer, products)
    order, _ = place_order(buyer, cart, token, "Secret buyer address", "Secret landmark", "99887766",
                          procurement_version=version)
    return order, cart, token


def ready(order, seller):
    seller_transition(order, seller, "confirm")
    seller_transition(order, seller, "qa_pending")
    order.refresh_from_db()


def run(actor, task, action, **kwargs):
    task.refresh_from_db()
    return procurement.command(actor, task.pk, action, revision=task.revision, key=uuid4(), **kwargs)


class ProcurementFoundationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.first, cls.second, cls.third = multi_fixture()
        cls.market = cls.first.store.market
        cls.other = Market.objects.create(name="Other market", city="Tema", region="Greater Accra")
        cls.runner = worker("errand-one", cls.market)
        cls.next_runner = worker("errand-two", cls.market)
        cls.foreign_runner = worker("errand-other", cls.other)
        cls.ops = dispatcher("proc-dispatch", cls.market)
        cls.foreign_ops = dispatcher("proc-foreign", cls.other)
        cls.read_only = dispatcher("proc-read-only", cls.market, assign=False)

    def task(self):
        order, _, _ = order_for(self.buyer, [self.first, self.second, self.third])
        ready(order, self.first.seller)
        ready(order, self.second.seller)
        return order, ProcurementTask.objects.get(seller_order__order=order, seller_order__seller=self.first.seller)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s[SESSION] = user._staff_mfa
        s.save()

    def test_checkout_task_materialization_exact_once_and_original_snapshots(self):
        order, cart, token = order_for(self.buyer, [self.first, self.second, self.third])
        self.assertEqual(ProcurementTask.objects.count(), 2)
        self.assertEqual(ProcurementLine.objects.count(), 3)
        self.assertEqual(StockMovement.objects.filter(kind="RESERVE").count(), 3)
        self.assertEqual(len(procurement.materialize_locked(order)), 2)
        replay, created = place_order(self.buyer, cart, token, "x", "", "1", procurement_version=1)
        self.assertFalse(created)
        self.assertEqual(replay.pk, order.pk)
        self.assertEqual(ProcurementTask.objects.count(), 2)
        self.assertEqual(ProcurementLine.objects.count(), 3)
        self.assertEqual(StockMovement.objects.count(), 3)
        with self.assertRaises(ValueError):
            place_order(self.buyer, cart, token, "x", "", "1")

    def test_v0_checkout_and_qa_flow_unchanged(self):
        order, _, _ = order_for(self.buyer, [self.first], version=0)
        ready(order, self.first.seller)
        self.assertEqual(order.status, "QA_PENDING")
        self.assertFalse(ProcurementTask.objects.exists())

    def test_synthetic_v1_blocks_qa_and_cancellation_without_stock_change(self):
        order, task = self.task()
        self.assertEqual(order.status, "SELLER_CONFIRMED")
        with self.assertRaises(ValueError):
            cancel_locked_order(order, actor=self.ops)
        with self.assertRaises(ValueError):
            set_order_status(order, "QA_PENDING", action="SELLER_PREPARE", actor=self.ops)
        order.refresh_from_db()
        self.assertEqual(order.status, "SELLER_CONFIRMED")
        self.assertEqual(StockMovement.objects.count(), 3)
        self.assertEqual(order.total, order.subtotal + order.delivery_fee)

    def test_materialization_failure_rolls_back_checkout(self):
        with patch("core_app.procurement.ProcurementLine.objects.bulk_create", side_effect=ValueError("injected")):
            with self.assertRaises(ValueError):
                order_for(self.buyer, [self.first, self.second])
        self.assertFalse(Order.objects.exists())
        self.assertFalse(ProcurementTask.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_assign_accept_reassign_decline_withdraw_and_replay(self):
        order, task = self.task()
        key = uuid4()
        first, created = procurement.command(self.ops, task.pk, "ASSIGN", revision=0, key=key, worker_id=self.runner.pk)
        replay, created2 = procurement.command(self.ops, task.pk, "ASSIGN", revision=0, key=key, worker_id=self.runner.pk)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(first.pk, replay.pk)
        with self.assertRaises(ValidationError):
            procurement.command(self.ops, task.pk, "ASSIGN", revision=0, key=key, worker_id=self.next_runner.pk)
        run(self.runner, task, "ACCEPT")
        run(self.ops, task, "REASSIGN", worker_id=self.next_runner.pk, reason="SCHEDULING")
        with self.assertRaises(PermissionDenied):
            run(self.runner, task, "ACCEPT")
        run(self.next_runner, task, "DECLINE", reason="UNAVAILABLE")
        run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        run(self.ops, task, "WITHDRAW", reason="REQUESTED")
        task.refresh_from_db()
        self.assertEqual((task.status, task.revision), ("PENDING", 6))
        self.assertEqual(list(task.assignments.order_by("pk").values_list("status", flat=True)),
                         ["WITHDRAWN", "DECLINED", "WITHDRAWN"])
        self.assertEqual(task.events.count(), 6)
        self.assertEqual(StockMovement.objects.count(), 3)

    def test_scope_mfa_and_revocation(self):
        _, task = self.task()
        for actor in (self.foreign_ops, self.read_only, self.buyer):
            with self.assertRaises(PermissionDenied):
                run(actor, task, "ASSIGN", worker_id=self.runner.pk)
        with self.assertRaises(ValidationError):
            run(self.ops, task, "ASSIGN", worker_id=self.foreign_runner.pk)
        self.ops._staff_mfa = None
        with self.assertRaises(PermissionDenied):
            run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        # Class fixture staff proof restored by TestCase deep copies across methods.
        self.ops.refresh_from_db()

    def test_failed_command_rolls_back_attempt_event_and_revision(self):
        _, task = self.task()
        with patch("core_app.procurement.record_audit", side_effect=ValueError("injected failure")):
            with self.assertRaises(ValueError):
                run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        task.refresh_from_db()
        self.assertEqual((task.status, task.revision), ("PENDING", 0))
        self.assertFalse(task.assignments.exists())
        self.assertFalse(task.events.exists())
        run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        with self.assertRaises(ValidationError):
            procurement.command(self.ops, task.pk, "REASSIGN", revision=0, key=uuid4(),
                                worker_id=self.next_runner.pk, reason="SAFETY")

    def test_worker_revoked_and_wrong_assignment(self):
        _, task = self.task()
        run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        with self.assertRaises(PermissionDenied):
            run(self.next_runner, task, "ACCEPT")
        RoleGrant.objects.filter(user=self.runner, role="ERRAND").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            run(self.runner, task, "ACCEPT")
        run(self.ops, task, "REASSIGN", worker_id=self.next_runner.pk, reason="SAFETY")
        self.assertEqual(ProcurementAssignment.objects.filter(task=task, closed_at__isnull=True).get().worker_id, self.next_runner.pk)

    def test_invited_role_independent_review_and_no_self_service(self):
        candidate = account("new-errand")
        reviewer = account("errand-inviter")
        second = account("errand-reviewer")
        for person in (reviewer, second):
            RoleGrant.objects.create(user=person, role="PERSONNEL_REVIEWER", scope="MARKET", source="APPROVED", market=self.market)
            proof(person)
        with self.assertRaises(PermissionDenied):
            personnel.submit(candidate, "ERRAND", self.market.pk)
        app = personnel.invite(reviewer, candidate.pk, "ERRAND", self.market.pk)
        personnel.candidate_action(candidate, app.pk, "accept")
        with self.assertRaises(PermissionDenied):
            personnel.review(reviewer, app.pk, "approve", "CHECKS_PASSED")
        app = personnel.review(second, app.pk, "approve", "CHECKS_PASSED")
        self.assertEqual((app.grant.role, app.grant.scope, app.grant.market_id, app.grant.source),
                         ("ERRAND", "MARKET", self.market.pk, "APPROVED"))
        self.assertTrue(ErrandProfile.objects.filter(user=candidate, active=True).exists())
        self.assertFalse(procurement.worker_markets(candidate).exists())
        proof(candidate)
        self.assertTrue(procurement.worker_markets(candidate).exists())
        personnel.lifecycle(second, app.pk, "suspend", "SAFETY")
        self.assertFalse(procurement.worker_markets(candidate).exists())

    def test_legacy_operations_cannot_access(self):
        fake = account("legacy-proc")
        provision_development_grant(fake, "ADMIN_STAFF")
        _, task = self.task()
        with self.assertRaises(PermissionDenied):
            run(fake, task, "ASSIGN", worker_id=self.runner.pk)

    def test_minimal_workspace_scope_no_contact_no_mutation_get_and_csrf(self):
        order, task = self.task()
        run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        self.login(self.runner)
        response = self.client.get(reverse("procurement_task", args=[task.pk]))
        self.assertContains(response, "Own second item")
        self.assertNotContains(response, "Secret buyer address")
        self.assertNotContains(response, "99887766")
        self.assertNotContains(response, "Rival secret produce")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(self.client.get(reverse("procurement_task_action", args=[task.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse("procurement_dispatch")).status_code, 403)
        from django.test import Client
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.runner)
        s = csrf.session
        s[SESSION] = self.runner._staff_mfa; s.save()
        self.assertEqual(csrf.post(reverse("procurement_task_action", args=[task.pk]),
            {"action":"ACCEPT","key":str(uuid4()),"revision":1}).status_code, 403)
        self.login(self.next_runner)
        self.assertEqual(self.client.get(reverse("procurement_task", args=[task.pk])).status_code, 404)
        self.login(self.ops)
        self.assertContains(self.client.get(reverse("procurement_dispatch_task", args=[task.pk])), "Current assignment")

    def test_production_internal_checkout_and_command_disabled(self):
        _, task = self.task()
        with override_settings(DJANGO_ENV="production"):
            with self.assertRaises(PermissionDenied):
                run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
            with self.assertRaises(ValueError):
                place_order(self.buyer, {}, "", "", "", "", procurement_version=1)

    def test_postgresql_identity_event_and_task_guards(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL guards")
        order, task = self.task()
        event, _ = run(self.ops, task, "ASSIGN", worker_id=self.runner.pk)
        for mutate in (
            lambda: Order.objects.filter(pk=order.pk).update(procurement_version=0),
            lambda: ProcurementTask.objects.filter(pk=task.pk).update(status="ACCEPTED", revision=2),
            lambda: ProcurementEvent.objects.filter(pk=event.pk).update(reason="OTHER"),
            lambda: ProcurementAssignment.objects.filter(task=task).update(worker=self.next_runner),
            lambda: ProcurementLine.objects.filter(task=task).delete(),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutate()


class ProcurementConcurrencyTests(TransactionTestCase):
    def test_concurrent_assignment_one_winner_and_replay(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL locking")
        buyer, first, second, third = multi_fixture()
        ops = dispatcher("race-ops", first.store.market)
        second_ops = dispatcher("race-ops-other", first.store.market)
        a = worker("race-one", first.store.market)
        b = worker("race-two", first.store.market)
        order, _, _ = order_for(buyer, [first])
        ready(order, first.seller)
        task = ProcurementTask.objects.get(seller_order__order=order)
        barrier = Barrier(2)
        def assign(pair):
            operator, worker_id = pair
            key = uuid4()
            try:
                actor = User.objects.get(pk=operator.pk)
                actor._staff_mfa = operator._staff_mfa
                barrier.wait(timeout=10)
                procurement.command(actor, task.pk, "ASSIGN", revision=0, key=key, worker_id=worker_id)
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(assign, [(ops, a.pk), (second_ops, b.pk)]))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(task.events.count(), 1)
        self.assertEqual(task.assignments.filter(closed_at__isnull=True).count(), 1)

    def test_migration_preserves_v0_and_refuses_destroying_observed_tasks(self):
        from django.db.migrations.executor import MigrationExecutor
        executor = MigrationExecutor(connection)
        before = ("core_app", "0026_order_lifecycle")
        after = ("core_app", "0027_procurement_foundation")
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        buyer = old.get_model("auth", "User").objects.create(username="proc-old-buyer")
        saved = old.get_model("core_app", "Order").objects.create(buyer=buyer, status="QA_PARTIAL", total="8.23")
        try:
            executor = MigrationExecutor(connection)
            executor.migrate([after])
            historical = MigrationExecutor(connection).loader.project_state([after]).apps
            historical_orders = historical.get_model("core_app", "Order")
            historical_tasks = historical.get_model("core_app", "ProcurementTask")
            legacy = historical_orders.objects.get(pk=saved.pk)
            self.assertEqual((legacy.procurement_version, str(legacy.total), legacy.status), (0, "8.23", "QA_PARTIAL"))
            self.assertFalse(historical_tasks.objects.exists())
            # Current service fixtures require the current schema (including MD6).
            # Return to the exact historical schema before exercising MD5 reversal.
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            user, first, second, third = multi_fixture()
            order_for(user, [first])
            MigrationExecutor(connection).migrate([after])
            with self.assertRaisesMessage(RuntimeError, "blocks reversal"):
                MigrationExecutor(connection).migrate([before])
            self.assertEqual(historical_tasks.objects.count(), 1)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
