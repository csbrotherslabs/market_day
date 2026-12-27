"""MD4.F: bounded scoped read models and premium transaction UX."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from buyers_app.purchases import CANCELLATION, history_query
from core_app.models import Dispute, Order, OrderItem, OrderTrackingEvent, Product, SellerStore
from core_app.ordering import cancel_locked_order, seller_transition
from core_app.order_tracking import set_order_status
from core_app.tests.test_seller_orders import multi_fixture, order_for
from sellers_app.workspace import orders_for, search_seller_orders, seller_order_filters, seller_order_previews


class OrderExperienceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.first, cls.second, cls.third = multi_fixture()
        cls.outsider = User.objects.create_user("outside-order-experience")

    def order(self):
        return order_for(self.buyer, [self.first, self.second, self.third])

    def test_buyer_search_and_cards_use_observed_identity(self):
        order = self.order()
        old_name = self.first.name
        old_store = self.first.store.name
        Product.objects.filter(pk=self.first.pk).update(name="Renamed live produce")
        SellerStore.objects.filter(pk=self.first.store_id).update(name="Renamed live shop")
        self.client.force_login(self.buyer)
        for search in (old_name, old_store, str(order.pk)):
            response = self.client.get(reverse("buyer_orders"), {"q": search})
            self.assertEqual(response.context["page_obj"].paginator.count, 1)
            self.assertContains(response, old_name)
            self.assertNotContains(response, "Renamed live produce")
        response = self.client.get(reverse("buyer_orders"), {"q": "Renamed live produce"})
        self.assertEqual(response.context["page_obj"].paginator.count, 0)

    def test_buyer_dashboard_attention_and_active_link(self):
        order = self.order()
        Dispute.objects.create(order=order, opened_by=self.buyer, category=CANCELLATION, details="Change of plans")
        other = Order.objects.create(buyer=self.outsider, status="DISPUTED")
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("buyer_dashboard"))
        self.assertEqual(page.context["counts"]["issues"], 1)
        self.assertEqual(page.context["active_order"].pk, order.pk)
        self.assertContains(page, "Cancellation request open")
        self.assertNotContains(page, f"Order #{other.pk}<")
        self.assertContains(page, "Latest active order")
        self.assertIn("no-store", page.headers["Cache-Control"])

    def test_progress_observed_only_and_legacy_gaps_identified(self):
        order = self.order()
        self.client.force_login(self.buyer)
        url = reverse("buyer_order_detail", args=[order.pk])
        page = self.client.get(url)
        self.assertEqual([phase["key"] for phase in page.context["progress"] if phase["observed"]], ["placed"])
        self.assertEqual([phase["key"] for phase in page.context["progress"] if phase["current"]], ["placed"])
        seller_transition(order, self.first.seller, "confirm")
        seller_transition(order, self.first.seller, "qa_pending")
        response = self.client.get(url)
        self.assertEqual(response.context["ready_count"], 1)
        self.assertContains(response, "1 of 2 seller groups ready")
        legacy = Order.objects.create(buyer=self.buyer, status="DELIVERED")
        response = self.client.get(reverse("buyer_order_detail", args=[legacy.pk]))
        self.assertFalse(any(p["observed"] for p in response.context["progress"]))
        self.assertEqual([p["key"] for p in response.context["progress"] if p["current"]], ["delivered"])
        self.assertContains(response, "Detailed tracking history is not recorded")

    def test_declined_driver_phase_still_uses_actual_current_state(self):
        legacy = Order.objects.create(buyer=self.buyer, status="DRIVER_PENDING_ASSIGNMENT")
        for status in ("CREATED", "SELLER_CONFIRMED", "QA_PENDING", "DRIVER_ASSIGNED", "DRIVER_PENDING_ASSIGNMENT"):
            OrderTrackingEvent.objects.create(order=legacy, status=status)
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("buyer_order_detail", args=[legacy.pk]))
        self.assertEqual([p["key"] for p in page.context["progress"] if p["current"]], ["delivery"])
        self.assertEqual(page.context["latest_event"].status, "DRIVER_PENDING_ASSIGNMENT")
        self.assertFalse(next(p for p in page.context["progress"] if p["key"] == "delivered")["observed"])

    def test_seller_search_never_matches_rival_or_buyer_contact(self):
        order = self.order()
        seller = self.first.seller
        self.client.force_login(seller.user)
        for query in (self.first.name, self.first.store.name, str(order.seller_orders.get(seller=seller).pk)):
            page = self.client.get(reverse("seller_orders"), {"q": query})
            self.assertEqual(page.context["page"].paginator.count, 1)
            self.assertNotContains(page, self.second.name)
        for query in (self.second.name, self.second.store.name, order.delivery_address):
            page = self.client.get(reverse("seller_orders"), {"q": query})
            self.assertEqual(page.context["page"].paginator.count, 0)
        page = self.client.get(reverse("seller_orders"), {"status": "nonsense"})
        self.assertEqual(page.context["status"], "all")
        self.assertNotContains(page, self.second.name)
        self.assertNotContains(page, order.delivery_address)

    def test_seller_queues_follow_own_stage_and_separate_exceptions(self):
        order = self.order()
        seller = self.first.seller
        self.client.force_login(seller.user)
        def count(status):
            return self.client.get(reverse("seller_orders"), {"status": status}).context["page"].paginator.count
        self.assertEqual((count("incoming"), count("preparing"), count("handed-off"), count("issues")), (1, 0, 0, 0))
        seller_transition(order, seller, "confirm")
        self.assertEqual((count("incoming"), count("preparing")), (0, 1))
        seller_transition(order, seller, "qa_pending")
        self.assertEqual((count("preparing"), count("handed-off")), (0, 1))
        set_order_status(order, "DISPUTED", action="OPS_DISPUTE", actor=self.buyer)
        self.assertEqual((count("handed-off"), count("issues")), (0, 1))
        page = self.client.get(reverse("seller_order_detail", args=[order.pk]))
        self.assertContains(page, "Operations review required")
        self.assertFalse(page.context["can_handoff"])
        self.assertFalse(page.context["can_cancel"])

    def test_stale_seller_form_does_not_advance_group(self):
        order = self.order()
        self.client.force_login(self.first.seller.user)
        url = reverse("seller_order_detail", args=[order.pk])
        self.client.post(url, {"action":"confirm", "expected_revision":"0", "expected_stage":"PENDING"})
        group = order.seller_orders.get(seller=self.first.seller)
        group.refresh_from_db()
        self.assertEqual(group.stage, "CONFIRMED")
        # Other sellers may not yet have changed the master revision.
        self.client.post(url, {"action":"qa_pending", "expected_revision":"0", "expected_stage":"PENDING"})
        group.refresh_from_db()
        self.assertEqual(group.stage, "CONFIRMED")
        self.client.post(url, {"action":"qa_pending", "expected_revision":"0", "expected_stage":"CONFIRMED"})
        group.refresh_from_db()
        self.assertEqual(group.stage, "READY")

    def test_case_request_and_cancelled_values_remain_original(self):
        order = self.order()
        self.client.force_login(self.buyer)
        url = reverse("request_cancellation", args=[order.pk])
        self.client.post(url, {"details": "Need to change order"})
        detail = self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.assertContains(detail, "does not cancel or pause fulfillment")
        self.assertEqual(order.status, "CREATED")
        total = order.total
        cancel_locked_order(order, actor=self.buyer)
        detail = self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.assertContains(detail, "Closure pending")
        self.assertContains(detail, f"GH₵{total:.2f}")
        self.assertNotContains(detail, "Recorded order milestones")
        self.client.force_login(self.first.seller.user)
        self.assertEqual(self.client.get(reverse("seller_orders"), {"status":"cancelled"}).context["page"].paginator.count, 1)

    def test_bounded_previews_and_no_read_mutation(self):
        order = self.order()
        for _ in range(9):
            old = Order.objects.create(buyer=self.buyer)
            OrderItem.objects.create(order=old, seller=self.first.seller, product=self.first, unit_price=D("1"), line_total=D("1"))
        before = (Order.objects.count(), OrderTrackingEvent.objects.count())
        with self.assertNumQueries(2):
            self.assertEqual(len(list(history_query(self.buyer, "all", "")[:8])), 8)
        own = self.first.seller
        with self.assertNumQueries(2):
            rows = list(seller_order_previews(search_seller_orders(orders_for(own), own, ""), own)[:20])
            self.assertTrue(all(len(row.own_preview_items) <= 2 for row in rows))
            self.assertTrue(all(item.seller_id == own.pk for row in rows for item in row.own_preview_items))
        self.client.force_login(self.buyer)
        self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.client.force_login(own.user)
        self.client.get(reverse("seller_orders"))
        self.assertEqual((Order.objects.count(), OrderTrackingEvent.objects.count()), before)

    def test_cross_buyer_and_seller_detail_access(self):
        order = self.order()
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("buyer_order_detail", args=[order.pk])).status_code, 404)
        self.client.force_login(self.first.seller.user)
        response = self.client.get(reverse("seller_order_detail", args=[order.pk]))
        self.assertFalse(response.context["can_cancel"])
        self.assertNotContains(response, order.delivery_address)
        self.assertNotContains(response, self.second.name)
        self.assertNotContains(response, f"GH₵{order.total:.2f}")

    def test_unavailable_request_page_stays_read_only(self):
        order = self.order()
        self.client.force_login(self.buyer)
        url = reverse("request_cancellation", args=[order.pk])
        self.assertContains(self.client.get(url), "Submit cancellation request")
        self.client.post(url, {"details": "Change of plans"})
        response = self.client.get(url)
        self.assertContains(response, "A request is already being reviewed")
        self.assertNotContains(response, "Submit cancellation request")
        self.assertEqual(Dispute.objects.filter(order=order).count(), 1)
        for seller in (self.first.seller, self.second.seller):
            seller_transition(order, seller, "confirm")
            seller_transition(order, seller, "qa_pending")
        order.refresh_from_db()
        self.assertEqual(order.status, "QA_PENDING")
        self.assertNotContains(self.client.get(url), "Submit cancellation request")

    def test_inconsistent_group_is_not_displayed_as_verified_progress(self):
        order = self.order()
        OrderItem.objects.filter(order=order, product=self.first).update(seller_stage="READY")
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("buyer_order_detail", args=[order.pk]))
        self.assertFalse(page.context["seller_groups"])
        self.assertContains(page, "Seller order breakdown is unavailable")
        self.client.force_login(self.first.seller.user)
        page = self.client.get(reverse("seller_order_detail", args=[order.pk]))
        self.assertFalse(page.context["group_consistent"])
        self.assertFalse(page.context["can_confirm"])
        self.assertFalse(page.context["can_handoff"])
        self.assertFalse(page.context["can_cancel"])
        self.assertNotContains(page, self.second.name)
        self.assertContains(page, "Operations review required")

    def test_long_tracking_history_retains_observed_creation(self):
        legacy = Order.objects.create(buyer=self.buyer, status="DRIVER_PENDING_ASSIGNMENT")
        OrderTrackingEvent.objects.create(order=legacy, status="CREATED")
        OrderTrackingEvent.objects.bulk_create([
            OrderTrackingEvent(order=legacy, status="DRIVER_ASSIGNED" if i % 2 == 0 else "DRIVER_PENDING_ASSIGNMENT")
            for i in range(40)
        ])
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("buyer_order_detail", args=[legacy.pk]))
        self.assertEqual(len(page.context["timeline"]), 30)
        self.assertTrue(next(p for p in page.context["progress"] if p["key"] == "placed")["observed"])
        self.assertFalse(next(p for p in page.context["progress"] if p["key"] == "delivered")["observed"])
