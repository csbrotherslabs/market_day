"""One synthetic identity, cart, order and reconciliation window across MD8–MD9."""
from decimal import Decimal
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.core.management import call_command, CommandError
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core_app import custody, packaging, procurement_handoff as handoff
from core_app.cart import read_cart, write_cart, quote_context
from core_app.communications import otp
from core_app.communications.phone_identity import stage
from core_app.geo import Coordinate
from core_app.location_service import confirm_location
from core_app.models import (BusinessNotification, CatalogProduct, Category, DeliveryZone,
                             ProcurementTask, CommunicationOutbox, LedgerJournal)
from core_app.order_tracking import set_order_status
from core_app.ordering import cart_lines, prepare_quote, place_order, seller_transition, purchasable_products
from core_app.payments import checkout, settlements, reconciliation
from core_app.payments.ledger import Approvals
from core_app.quotations import quote_token
from core_app.tests.test_md8_otp import P1
from core_app.test_md12_operations import MOCK, request as buyer_request
from core_app.lumi import buyer as lumi
from core_app.communications import notifications
from core_app.tests.test_seller_orders import multi_fixture
from core_app.tests.test_procurement_foundation import worker, dispatcher, ready, run
from core_app.tests.test_procurement_spending import staff, photo
from core_app.tests.test_procurement_handoff import verified, values, qa
from core_app.tests.test_md6_packaging import approve, exact, seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_workspace import login


@override_settings(**MOCK)
class Journey(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL domain guards")
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=media.name))

    def onboard(self, session="md13"):
        request_id = stage(session_id=session, phone=P1, purpose="REGISTER", first_name="Fixture")
        captured = []
        submit = otp.mock_submit

        def transport(intent, code, now):
            captured.append(code)
            return submit(intent, code, now)

        with patch.object(otp, "mock_submit", side_effect=transport):
            self.assertTrue(otp.issue(request_id=request_id, session_id=session))
        return otp.verify(request_id=request_id, session_id=session, code=captured.pop()).user

    def purchase(self):
        _, product, rival, _ = multi_fixture()
        buyer = self.onboard()
        market = product.store.market
        category = Category.objects.create(name="Vegetables")
        product.catalog = CatalogProduct.objects.create(code="tomato", name="Tomato", category=category,
                                                         unit="kg", active=True)
        product.category = category
        product.save(update_fields=["catalog", "category"])
        self.assertEqual(purchasable_products().get(pk=product.pk).catalog.unit, "kg")
        DeliveryZone.objects.create(market=market, label="Test coverage", latitude="5.7", longitude="-0.1",
                                    radius_m=5000, max_accuracy_m=100, updated_by=buyer)
        pin = confirm_location(buyer, coordinate=Coordinate("5.7", "-0.1"), country_code="GH",
                               label="Test", source="PIN", confirmed=True, address="Synthetic home")
        login(self.client, buyer)
        request = self.client.get(reverse("buyer_cart")).wsgi_request
        state = write_cart(request, read_cart(request), {str(product.pk): "0.75"})
        context = quote_context(request, state)
        items, _, _, total = cart_lines(state.items)
        token = quote_token(prepare_quote(buyer, items, total, destination_id=pin.pk, cart_context=context))
        args = (buyer, state.items, token, "Synthetic home", "", "123")
        options = dict(procurement_version=1, fulfillment_version=1, destination_id=pin.pk, cart_context=context)
        order, created = place_order(*args, **options)
        self.assertTrue(created)
        self.assertEqual(place_order(*args, **options), (order, False))
        line = order.items.get()
        self.assertEqual((line.unit_snapshot, line.qty_requested, line.unit_price),
                         ("kg", Decimal("0.750"), Decimal("10.02")))
        intent = order.payment_intents.get()
        self.assertEqual(intent.amount_minor, total * 100)
        with self.assertRaises(ValueError):
            seller_transition(order, product.seller, "confirm")
        self.approvals = Approvals(*[staff("finance-" + duty, market, "FINANCE_READ", "FINANCE_" + duty)
                                     for duty in ("PREPARE", "REVIEW", "AUTHORIZE")])
        checkout.submit(buyer, order.pk, intent.pk, "MTN")
        checkout.verify(buyer, order.pk, intent.pk)
        checkout.post_verified(intent.pk, self.approvals)
        self.assertTrue(checkout.funded(order))
        with self.assertRaises((ValueError, PermissionDenied)):
            seller_transition(order, rival.seller, "confirm")
        ready(order, product.seller)
        self.assertEqual(order.seller_orders.get().stage, "READY")
        return order, intent

    def procure(self, order):
        market = order.market
        task = ProcurementTask.objects.get(seller_order__order=order)
        runner = worker("collector", market)
        run(dispatcher("procurement", market), task, "ASSIGN", worker_id=runner.pk)
        run(runner, task, "ACCEPT")
        task.refresh_from_db()
        verified(runner, task, staff("authorizer", market, "PROCUREMENT_AUTHORIZE"),
                 staff("verifier", market, "PROCUREMENT_VERIFY"))
        handoff.submit(runner, task.pk, values=values(task), key=uuid4())
        handoff.accept(staff("receiver", market, handoff.RECEIVE), task.pk, values=values(task), key=uuid4())
        order.refresh_from_db()
        plan = order.inspection_plan
        inspector = qa("inspector", market)
        approve(order, plan, staff("quality", market, "QA_READ", "QA_ASSIGN"), inspector)
        manifest, _ = packaging.draft(inspector, plan.pk, revision=0, packages=exact(plan), key=uuid4())
        seal(inspector, plan, manifest, manifest.packages.get())
        release, _ = packaging.release(inspector, plan.pk, revision=1, confirmed=True, key=uuid4())
        return runner, inspector, release

    def deliver(self, order, inspector, release):
        ops = staff("dispatch", order.market, "ORDER_READ", "ORDER_DISPATCH")
        courier = driver("courier", order.market, ops)
        order.refresh_from_db()
        dispatch, _ = custody.dispatch(ops, order.pk, driver_id=courier.pk,
                                      revision=order.lifecycle_revision, key=uuid4())
        custody.decide(courier, dispatch.pk, version=dispatch.version, accepted=True, reason="", key=uuid4())
        for actor, receive in ((inspector, False), (courier, True)):
            custody.handoff(actor, dispatch.pk, version=dispatch.version, rows=custody.expected_rows(release),
                            key=uuid4(), receive=receive)
        order.refresh_from_db()
        set_order_status(order, "OUT_FOR_DELIVERY", action="DRIVER_OUT", actor=courier)
        login(self.client, courier)
        response = self.client.post(reverse("driver_assignment_detail", args=[dispatch.assignment_id]), {
            "action": "delivered", "dispatch_version": dispatch.version, "recipient": "BUYER",
            "handoff_confirmed": "yes", "proof_image": photo()})
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "DELIVERED")

    def test_funded_journey(self):
        start = timezone.now()
        order, intent = self.purchase()
        runner, inspector, release = self.procure(order)
        self.deliver(order, inspector, release)
        a = self.approvals
        policy = settlements.register_policy(order.market_id, a, commission_bps=250, errand_minor=0, driver_minor=0)
        settlements.register_destination(a.reviewer, order.market_id, runner.pk, "errand")
        batch = settlements.prepare(a.preparer, order.pk, policy.pk, key=uuid4())
        settlements.review(a.reviewer, batch.pk)
        settlements.authorize(a.authorizer, batch.pk)
        settlements.post(batch.pk, a)
        line = batch.lines.get()
        self.assertEqual(line.kind, "reimbursement")
        settlements.submit(line.pk, a, scenario="succeeded")
        self.assertTrue(settlements.verify(line.pk, a).journal_id)
        self.assertEqual(LedgerJournal.objects.count(), 3)
        actor = staff("reconcile", order.market, "FINANCE_READ", "FINANCE_RECONCILE")
        snapshot = reconciliation.capture(actor, order.market_id, start, timezone.now(), key=uuid4())
        self.assertCountEqual([(row["key"], row["result"]) for row in snapshot.results],
                              [(str(intent.pk), "matched"), (str(line.pk), "matched")])
        notice = BusinessNotification.objects.get(recipient=order.buyer, kind="buyer_delivery",
            source_id=order.lifecycle_events.get(action="DRIVER_DELIVER").pk)
        self.assertTrue(notifications.project(notice.pk))
        self.assertFalse(notifications.project(notice.pk))
        req = buyer_request(order.buyer)
        conversation = lumi.select(req, order.market_id)
        self.assertEqual(lumi.status(req, conversation, order.pk)["status"], "DELIVERED")
        options = dict(order=order.pk, run=snapshot.pk, stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command("check_md13_journey", **options)
        self.assertFalse(CommunicationOutbox.objects.exists())
        reconciliation.decide(a.reviewer, snapshot.pk, close=True)
        call_command("check_md13_journey", **options)
        self.assertIn("synthetic journey verified", options["stdout"].getvalue())
        with self.assertRaises(CommandError):
            call_command("check_md13_journey", **(options | {"run": uuid4()}))
        self.assertEqual(LedgerJournal.objects.count(), 3)
