"""MD4.D: exact seller decomposition, ownership, orchestration and PostgreSQL contention."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from core_app.tests.order_fixtures import synthetic_order_drift
from django.core.exceptions import PermissionDenied
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core_app.models import AuditEvent, Order, OrderItem, OrderTrackingEvent, Product, QAProfile, QAReport, SellerOrder, SellerProfile, SellerStore, StockMovement
from core_app.ordering import cart_lines, issue_quote, place_order, cancel_locked_order, seller_transition
from core_app.seller_orders import groups_consistent
from core_app.tests.role_fixtures import fixture_role
from core_app.tests.test_cart_governance import fixtures


def multi_fixture():
    buyer, product = fixtures()
    fixture_role(product.seller.user, "SELLER")
    vendor = User.objects.create_user("second-seller")
    fixture_role(vendor, "SELLER")
    seller = SellerProfile.objects.create(user=vendor)
    market = product.store.market
    store2 = SellerStore.objects.create(seller=seller, market=market, name="Private rival grocery")
    own_store2 = SellerStore.objects.create(seller=product.seller, market=market, name="Own second store")
    second = Product.objects.create(seller=seller, store=store2, name="Rival secret produce", unit="kg",
        price=D("8.01"), available_qty=4)
    third = Product.objects.create(seller=product.seller, store=own_store2, name="Own second item", unit="kg",
        price=D("4.02"), available_qty=4)
    return buyer, product, second, third


def quote_order(buyer, products):
    cart = {str(product.pk): "0.75" for product in products}
    items, _, _, total = cart_lines(cart)
    return cart, issue_quote(buyer, items, total)


def order_for(buyer, products):
    cart, token = quote_order(buyer, products)
    return place_order(buyer, cart, token, "Synthetic private delivery", "", "123")[0]


class SellerOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.first, cls.second, cls.third = multi_fixture()

    def order(self):
        return order_for(self.buyer, [self.first, self.second, self.third])

    def test_one_group_per_seller_exact_totals_and_store_identity(self):
        order = self.order()
        self.assertEqual(order.seller_decomposition_version, 1)
        groups = {group.seller_id: group for group in order.seller_orders.all()}
        self.assertEqual(len(groups), 2)
        own = groups[self.first.seller_id]
        rival = groups[self.second.seller_id]
        self.assertEqual((own.subtotal, rival.subtotal, order.subtotal, order.total),
                         (D("10.54"), D("6.01"), D("16.55"), D("31.55")))
        self.assertEqual(own.items.count(), 2)
        self.assertEqual(rival.items.count(), 1)
        self.assertEqual({item.store_id_snapshot for item in own.items.all()}, {self.first.store_id, self.third.store_id})
        self.assertTrue(groups_consistent(order, list(groups.values()), list(order.items.all())))
        self.assertEqual(StockMovement.objects.filter(kind="RESERVE").count(), 3)

    def test_replay_and_rollback_never_duplicate_groups(self):
        cart, token = quote_order(self.buyer, [self.first, self.second, self.third])
        with patch("core_app.ordering.reserve_item", side_effect=ValueError("synthetic reserve failure")):
            with self.assertRaisesMessage(ValueError, "synthetic reserve failure"):
                place_order(self.buyer, cart, token, "Synthetic", "", "123")
        self.assertFalse(Order.objects.exists())
        self.assertFalse(SellerOrder.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        order, created = place_order(self.buyer, cart, token, "Synthetic", "", "123")
        self.assertTrue(created)
        replay, created = place_order(self.buyer, cart, token, "Synthetic", "", "123")
        self.assertFalse(created)
        self.assertEqual(replay.pk, order.pk)
        self.assertEqual(SellerOrder.objects.count(), 2)
        self.assertEqual(StockMovement.objects.filter(kind="RESERVE").count(), 3)

    def test_independent_readiness_and_single_master_handoff(self):
        order = self.order()
        own, rival = self.first.seller, self.second.seller
        with self.assertRaisesMessage(ValueError, "Confirm"):
            seller_transition(order, own, "qa_pending")
        seller_transition(order, own, "confirm")
        seller_transition(order, own, "qa_pending")
        self.assertEqual(order.status, "CREATED")
        self.assertEqual(order.seller_orders.get(seller=own).stage, "READY")
        self.assertEqual(order.seller_orders.get(seller=rival).stage, "PENDING")
        self.assertFalse(seller_transition(order, own, "qa_pending"))
        seller_transition(order, rival, "confirm")
        self.assertEqual(order.status, "SELLER_CONFIRMED")
        seller_transition(order, rival, "qa_pending")
        self.assertEqual(order.status, "QA_PENDING")
        self.assertFalse(seller_transition(order, rival, "qa_pending"))
        self.assertEqual(set(order.items.values_list("seller_stage", flat=True)), {"READY"})
        self.assertEqual(OrderTrackingEvent.objects.filter(order=order, status="QA_PENDING").count(), 1)
        self.assertEqual(AuditEvent.objects.filter(target_type="SellerOrder", action="order.seller.ready").count(), 2)
        for group in order.seller_orders.all():
            self.assertIsNotNone(group.confirmed_at)
            self.assertIsNotNone(group.ready_at)

    def test_scoped_seller_and_buyer_views_use_purchase_identity(self):
        order = self.order()
        own = order.seller_orders.get(seller=self.first.seller)
        rival = order.seller_orders.get(seller=self.second.seller)
        with self.assertRaises(PermissionDenied):
            seller_transition(order, self.first.seller, "confirm", actor=self.second.seller.user)
        Product.objects.filter(pk=self.first.pk).update(name="Current changed product name")
        SellerStore.objects.filter(pk=self.third.store_id).update(name="Current changed store name")
        self.client.force_login(self.first.seller.user)
        detail = self.client.get(reverse("seller_order_detail", args=[order.pk]))
        self.assertContains(detail, f"Seller order #{own.pk}")
        self.assertContains(detail, "Own second store")
        self.assertNotContains(detail, "Current changed store name")
        self.assertNotContains(detail, "Rival secret produce")
        self.assertNotContains(detail, f"Seller order #{rival.pk}")
        self.assertNotContains(detail, "Synthetic private delivery")
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.assertContains(page, f"Seller order #{own.pk}")
        self.assertContains(page, f"Seller order #{rival.pk}")
        self.assertContains(page, "Own second store")
        self.assertNotContains(page, "Current changed product name")
        self.assertContains(page, "31.55")

    def test_master_cancel_restores_only_actual_reservations_and_groups_once(self):
        order = self.order()
        seller_transition(order, self.first.seller, "confirm")
        with self.assertRaisesMessage(ValueError, "multi-seller"):
            seller_transition(order, self.first.seller, "cancel")
        cancel_locked_order(order, actor=self.buyer)
        cancel_locked_order(order, actor=self.buyer)
        self.assertEqual(order.status, "CANCELLED")
        self.assertEqual(set(order.seller_orders.values_list("stage", flat=True)), {"CANCELLED"})
        self.assertEqual(StockMovement.objects.filter(kind="RELEASE").count(), 3)
        self.assertEqual(AuditEvent.objects.filter(target_type="SellerOrder", action="order.seller.cancelled").count(), 2)
        self.assertFalse(order.items.filter(reserved_qty__gt=0).exists())
        self.assertTrue(groups_consistent(order, list(order.seller_orders.all()), list(order.items.all())))

    def test_single_seller_multi_store_cancellation_preserves_policy(self):
        order = order_for(self.buyer, [self.first, self.third])
        self.assertEqual(order.seller_orders.count(), 1)
        seller_transition(order, self.first.seller, "cancel")
        self.assertEqual(order.seller_orders.get().stage, "CANCELLED")

    def test_inconsistent_group_fails_closed_and_diagnostic_detects_drift(self):
        order = self.order()
        OrderItem.objects.filter(order=order, product=self.first).update(seller_stage="READY")
        with self.assertRaisesMessage(ValueError, "inconsistent"):
            seller_transition(order, self.first.seller, "confirm")
        self.assertEqual(order.seller_orders.get(seller=self.first.seller).stage, "PENDING")
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_order_integrity", stdout=out)
        self.assertIn("inconsistent decomposed seller orders: 1", out.getvalue())
        self.assertNotIn("Synthetic private delivery", out.getvalue())

    def test_postgresql_guards_cross_group_reassignment_and_totals(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL decomposition guards")
        order = self.order()
        group = order.seller_orders.get(seller=self.first.seller)
        other = order.seller_orders.get(seller=self.second.seller)
        line = group.items.first()
        for update in (lambda: OrderItem.objects.filter(pk=line.pk).update(seller_order=other),
                       lambda: SellerOrder.objects.filter(pk=group.pk).update(subtotal=1),
                       lambda: Order.objects.filter(pk=order.pk).update(seller_decomposition_version=0),
                       lambda: OrderItem.objects.filter(pk=line.pk).update(store_id_snapshot=None)):
            with self.assertRaises(IntegrityError), transaction.atomic():
                update()

    def test_qa_cannot_enter_before_all_groups_ready_even_if_master_drifted(self):
        from core_app.policies import qa_orders
        qa = User.objects.create_user("decomposition-qa")
        QAProfile.objects.create(user=qa, region="Greater Accra")
        fixture_role(qa, "QA")
        order = self.order()
        with synthetic_order_drift("order"):
            Order.objects.filter(pk=order.pk).update(status="QA_PENDING")
        self.assertFalse(qa_orders(qa).filter(pk=order.pk).exists())
        self.client.force_login(qa)
        self.assertEqual(self.client.get(reverse("qa_order_review", args=[order.pk])).status_code, 404)
        self.assertFalse(QAReport.objects.filter(order=order).exists())

    def test_legacy_order_remains_ungrouped_and_operable(self):
        old = Order.objects.create(buyer=self.buyer, market=self.first.store.market, subtotal=6, total=21)
        OrderItem.objects.create(order=old, seller=self.first.seller, product=self.first,
            qty_requested=1, unit_price=6, line_total=6, unit_snapshot="kg")
        seller_transition(old, self.first.seller, "confirm")
        seller_transition(old, self.first.seller, "qa_pending")
        self.assertEqual(old.status, "QA_PENDING")
        self.assertFalse(old.seller_orders.exists())
        self.assertEqual(old.seller_decomposition_version, 0)


class SellerOrderConcurrencyTests(TransactionTestCase):
    def test_concurrent_sellers_confirm_and_ready_exactly_once(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row lock qualification")
        buyer, first, second, third = multi_fixture()
        order = order_for(buyer, [first, second, third])
        seller_ids = (first.seller_id, second.seller_id)

        def race(action):
            barrier = Barrier(2)
            def run(seller_id):
                try:
                    seller = SellerProfile.objects.select_related("user").get(pk=seller_id)
                    current = Order.objects.get(pk=order.pk)
                    barrier.wait(timeout=10)
                    return seller_transition(current, seller, action)
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(run, seller_id) for seller_id in seller_ids]
                return [future.result(timeout=20) for future in futures]

        self.assertEqual(race("confirm"), [True, True])
        self.assertEqual(race("qa_pending"), [True, True])
        self.assertEqual(race("qa_pending"), [False, False])
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_PENDING")
        self.assertEqual(OrderTrackingEvent.objects.filter(order=order, status="QA_PENDING").count(), 1)
        self.assertEqual(OrderTrackingEvent.objects.filter(order=order, status="SELLER_CONFIRMED").count(), 1)
        self.assertEqual(StockMovement.objects.filter(kind="RESERVE").count(), 3)


class SellerOrderMigrationTests(TransactionTestCase):
    def test_no_historical_backfill_and_refuse_group_history_loss(self):
        from django.db.migrations.executor import MigrationExecutor
        from uuid import uuid4
        before = ("core_app", "0024_checkout_quotes")
        after = ("core_app", "0025_seller_orders")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        buyer = old.get_model("auth", "User").objects.create(username="old-before-decomposition")
        key = uuid4()
        legacy = old.get_model("core_app", "Order").objects.create(buyer_id=buyer.pk,
            checkout_key=key, status="SELLER_CONFIRMED", subtotal=D("7.52"), delivery_fee=15, total=D("22.52"))
        try:
            MigrationExecutor(connection).migrate([after])
            historical = MigrationExecutor(connection).loader.project_state([after]).apps
            saved = historical.get_model("core_app", "Order").objects.get(pk=legacy.pk)
            self.assertEqual((saved.seller_decomposition_version, saved.checkout_key, saved.total, saved.status),
                             (0, key, D("22.52"), "SELLER_CONFIRMED"))
            self.assertFalse(saved.seller_orders.exists())
            current = historical.get_model("core_app", "Order").objects.create(buyer_id=buyer.pk, seller_decomposition_version=1)
            for suffix in ("one", "two"):
                vendor = historical.get_model("auth", "User").objects.create(username="historical-group-"+suffix)
                seller = historical.get_model("core_app", "SellerProfile").objects.create(user_id=vendor.pk)
                historical.get_model("core_app", "SellerOrder").objects.create(order_id=current.pk, seller_id=seller.pk, subtotal=3)
            with self.assertRaisesMessage(RuntimeError, "preserve it"):
                MigrationExecutor(connection).migrate([before])
            self.assertEqual(current.seller_orders.count(), 2)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
