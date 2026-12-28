"""Campaign adapter for real marketplace services. Only trusted fixture IDs cross the boundary."""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from django.contrib.sessions.backends.db import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils.datastructures import MultiValueDict
from django.utils.timezone import now
from PIL import Image

from core_app import (
    cart,
    custody,
    inventory,
    ordering,
    packaging,
    procurement,
    services,
)
from core_app import models as m
from core_app import procurement_exceptions as exceptions
from core_app import procurement_handoff as handoff
from core_app import procurement_spending as spend
from core_app import qa_inspection as qa
from core_app.communications import otp, support
from core_app.geo import Coordinate
from core_app.location_service import confirm_location
from core_app.order_tracking import set_order_status
from core_app.payments import adjustments, checkout, reconciliation, settlements
from core_app.payments.ledger import Approvals
from core_app.quotations import quote_token
from drivers_app.commands import transition

from .access import require
from .market_seed import actor

# The phase selects the acting seat on the server. A tester never supplies a user or order ID.
FLOW = {
    "register": ("buyer", "Register with a synthetic phone", "Register · auto-verify mock WhatsApp OTP"),
    "store": ("seller", "Review prices and opening stock", "Open stall"),
    "shop": ("buyer", "Build your basket", "Review checkout"),
    "quote": ("buyer", "Confirm the delivery quote", "Place order"),
    "pay": ("buyer", "Authorize mock Mobile Money", "Simulate payment"),
    "fund": ("finance-maker", "Check the verified payment", "Prepare posting"),
    "check": ("finance-checker", "Compare the order and collection", "Review posting"),
    "post": ("finance-reviewer", "Confirm independent review", "Post collection"),
    "choice": ("buyer", "Release the order or request a refund", "Send to seller"),
    "refund": ("finance-maker", "Check cancellation eligibility", "Prepare full refund"),
    "refund_check": ("finance-checker", "Review the buyer request", "Review refund"),
    "refund_post": ("finance-reviewer", "Authorize the synthetic refund", "Verify refund and cancel"),
    "confirm": ("seller", "Check reserved stock", "Confirm order"),
    "ready": ("seller", "Prepare the collection", "Release to errand worker"),
    "collect": ("errand", "Check the goods against the order", "Accept and collect"),
    "shortage": ("seller", "Review the proposed alternative", "Offer substitution"),
    "consent": ("buyer", "Review the alternative without changing the original order", "Record consent"),
    "inspect": ("qa", "Verify quantities and package condition", "Approve, pack and seal"),
    "release": ("qa", "Match seal and contents before release", "Offer custody to driver"),
    "pickup": ("driver-first", "Compare the seal with the manifest", "Receive and start delivery"),
    "backup": ("driver-second", "Receive the reassigned package from QA", "Receive and start delivery"),
    "finish": (
        "driver-second",
        "Confirm handoff at the synthetic address",
        "Deliver with fixture proof",
    ),
    "deliver": (
        "driver-first",
        "Confirm handoff at the synthetic address",
        "Deliver with fixture proof",
    ),
    "received": ("buyer", "Check your delivery", "Confirm receipt"),
    "support": ("support", "Investigate the reported delivery issue", "Take case"),
    "resolve": ("support", "Record a decision for the buyer", "Resolve with explanation"),
    "settle": ("finance-maker", "Check the verified procurement receipt", "Prepare reimbursement"),
    "review": ("finance-checker", "Compare the batch to the receipt", "Review settlement"),
    "authorize": ("finance-reviewer", "Confirm the mock payout", "Authorize and verify"),
    "reconcile": ("finance-maker", "Compare provider statement and ledger", "Capture reconciliation"),
    "close": ("finance-checker", "Review matched statement items", "Close market day"),
    "closed": ("", "Statement matched · review remaining balances", ""),
    "held": ("", "Substitution recorded · original order held for review", ""),
}


def offers(t):
    return ordering.purchasable_products().filter(store__market=t.market).order_by("pk")


def basket(t):
    request = SimpleNamespace(user=t.buyer, session=SessionStore(t.data["cart"]))
    state = cart.read_cart(request)
    require(set(state.items) <= {str(p) for p in offers(t).values_list("pk", flat=True)})
    return request, state


def register(t):
    t.buyer = otp.register_market_fixture(t)
    m.DeliveryZone.objects.create(
        market=t.market,
        label="Makola test area",
        latitude="5.55",
        longitude="-0.21",
        radius_m=5000,
        max_accuracy_m=100,
        updated_by=t.buyer,
    )
    pin = confirm_location(
        t.buyer,
        coordinate=Coordinate("5.55", "-0.21"),
        country_code="GH",
        label="Test",
        source="PIN",
        confirmed=True,
        address="Blue kiosk",
    )
    session = SessionStore()
    session.create()
    t.data.update(cart=session.session_key, pin=str(pin.pk))


def shopping(t, action, post):
    request, state = basket(t)
    if action in ("update", "remove"):
        item = offers(t).get(pk=int(post["item"]))
        items = state.items.copy()
        if action == "remove":
            items.pop(str(item.pk), None)
        else:
            qty = ordering.cart_quantity_text(post["qty"])
            ordering.priced_line(item, qty)
            items[str(item.pk)] = qty
        cart.write_cart(request, state, items)
        return "shop"
    if action == "edit":
        return "shop"
    context = cart.quote_context(request, state)
    pin = m.GeoLocation.objects.get(pk=t.data["pin"], owner=t.buyer)
    if t.phase == "shop":
        lines, _, _, total = ordering.cart_lines(state.items)
        t.data["quote"] = quote_token(
            ordering.prepare_quote(t.buyer, lines, total, cart_context=context, destination_id=pin.pk)
        )
        return "quote"
    t.order, created = ordering.place_order(
        t.buyer,
        state.items,
        t.data.pop("quote"),
        "Blue kiosk",
        "",
        "123",
        cart_context=context,
        procurement_version=1,
        fulfillment_version=1,
        destination_id=pin.pk,
    )
    require(created and t.order.market_id == t.market_id)
    cart.write_cart(request, state, {})
    return "pay"


def photo(t, kind):
    # Never send tester input to Pillow. These tiny generated fixtures are per-order.
    buf = BytesIO()
    Image.new("RGB", (32, 24), ((t.pk * 31) % 255, kind, 72)).save(buf, "PNG")
    return SimpleUploadedFile("fixture.png", buf.getvalue(), content_type="image/png")


def collect(t, action):
    task = m.ProcurementTask.objects.get(seller_order__order=t.order)
    runner = actor(t, "errand")
    procurement.command(
        actor(t, "dispatch"), task.pk, "ASSIGN", revision=task.revision, worker_id=runner.pk, key=uuid4()
    )
    task.refresh_from_db()
    procurement.command(runner, task.pk, "ACCEPT", revision=task.revision, key=uuid4())
    task.refresh_from_db()
    rows = [
        (line.pk, line.order_item.unit_snapshot, str(line.order_item.qty_requested))
        for line in task.lines.select_related("order_item").order_by("pk")
    ]
    if action == "short":
        line = task.lines.get(pk=rows[0][0])
        case, _ = exceptions.report(
            runner,
            task.pk,
            kind="SHORTAGE",
            line_id=line.pk,
            observed_quantity="0",
            observed_unit=rows[0][1],
            key=uuid4(),
        )
        alternative = (
            offers(t)
            .filter(available_qty__gte=rows[0][2])
            .exclude(pk__in=t.order.items.values("product_id"))
            .first()
        )
        require(alternative)
        proposal, _ = exceptions.propose(
            actor(t, "exception"),
            task.pk,
            case.pk,
            offer_id=alternative.pk,
            requested_quantity=rows[0][2],
            expires_at=now() + timedelta(hours=1),
            key=uuid4(),
        )
        t.data.update(
            proposal=str(proposal.pk),
            alternative=alternative.name,
            original=line.order_item.product.name,
            quantity=rows[0][2],
            alternative_price=str(alternative.price),
        )
        return "shortage"
    # Controlled fixture purchase price. Never infer a second seller payout.
    prices = {line.pk: line.order_item.unit_price for line in task.lines.select_related("order_item")}
    amount = str(sum(spend.line_total(prices[key], Decimal(qty)) for key, _, qty in rows))
    auth, _ = spend.authorize(
        actor(t, "authorize"),
        task.pk,
        ceiling=amount,
        expires_at=now() + timedelta(hours=1),
        revision=task.revision,
        key=uuid4(),
    )
    commitment, _ = spend.commit(runner, task.pk, auth.pk, amount=amount, key=uuid4())
    receipt, _ = spend.submit_receipt(
        runner,
        task.pk,
        commitment.pk,
        reference=f"F-{t.pk}",
        amount=amount,
        lines=[(*row, str(prices[row[0]])) for row in rows],
        upload=photo(t, 45),
        key=uuid4(),
    )
    spend.review_receipt(
        actor(t, "verify"), task.pk, receipt.pk, decision="VERIFIED", reason="MATCHED", key=uuid4()
    )
    handoff.submit(runner, task.pk, values=rows, key=uuid4())
    handoff.accept(actor(t, "receive"), task.pk, values=rows, key=uuid4())
    t.data["receipt"] = amount
    t.data["residual"] = str(t.order.total - Decimal(amount))
    return "inspect"


def inspect(t):
    plan = t.order.inspection_plan
    inspector = actor(t, "qa")
    qa.command(actor(t, "quality"), plan.pk, "ASSIGN", revision=0, key=uuid4(), worker_id=inspector.pk)
    qa.command(inspector, plan.pk, "ACCEPT", revision=1, key=uuid4())
    rows = [(p.pk, p.unit, str(p.requested)) for p in plan.lines.all()]
    qa.submit(
        inspector,
        plan.pk,
        revision=2,
        key=uuid4(),
        rows=[(*r, r[2], "PASS", True, True) for r in rows],
        notes="",
    )
    manifest, _ = packaging.draft(inspector, plan.pk, revision=0, packages=[("BOX", rows)], key=uuid4())
    t.data["seal"] = f"SEAL-{t.pk:06d}"
    packaging.seal(
        inspector,
        plan.pk,
        revision=manifest.revision,
        package_id=manifest.packages.get().pk,
        seal_code=t.data["seal"],
        contents_verified=True,
        condition_verified=True,
        sealed=True,
        key=uuid4(),
    )
    packaging.release(inspector, plan.pk, revision=1, confirmed=True, key=uuid4())


def custody_step(t, action, post):
    courier = actor(t, "driver-second" if t.phase in ("backup", "finish") else "driver-first")
    if t.phase == "release":
        dispatch, _ = custody.dispatch(
            actor(t, "dispatch"),
            t.order_id,
            driver_id=courier.pk,
            revision=t.order.lifecycle_revision,
            key=uuid4(),
        )
        t.data["dispatch"] = str(dispatch.pk)
        return "pickup"
    dispatch = m.CustodyDispatch.objects.get(pk=t.data["dispatch"], assignment__order=t.order)
    if action == "unavailable":
        custody.decide(
            courier,
            dispatch.pk,
            version=dispatch.version,
            accepted=False,
            reason="UNAVAILABLE",
            key=uuid4(),
        )
        t.order.refresh_from_db()
        successor, _ = custody.dispatch(
            actor(t, "dispatch"),
            t.order_id,
            driver_id=actor(t, "driver-second").pk,
            revision=t.order.lifecycle_revision,
            key=uuid4(),
        )
        t.data["dispatch"] = str(successor.pk)
        return "backup"
    if t.phase in ("pickup", "backup"):
        require(post.get("seal") == t.data["seal"])
        custody.decide(
            courier, dispatch.pk, version=dispatch.version, accepted=True, reason="", key=uuid4()
        )
        for person, receive in ((actor(t, "qa"), False), (courier, True)):
            custody.handoff(
                person,
                dispatch.pk,
                version=dispatch.version,
                rows=custody.expected_rows(dispatch.release),
                key=uuid4(),
                receive=receive,
            )
        t.order.refresh_from_db()
        set_order_status(t.order, "OUT_FOR_DELIVERY", action="DRIVER_OUT", actor=courier)
        return "deliver" if t.phase == "pickup" else "finish"
    assignment = m.DeliveryAssignment.objects.select_for_update().get(pk=dispatch.assignment_id)
    transition(
        assignment,
        courier,
        {
            "action": "delivered",
            "dispatch_version": str(dispatch.version),
            "recipient": "BUYER",
            "handoff_confirmed": "yes",
        },
        MultiValueDict({"proof_image": [photo(t, 91)]}),
    )
    return "received"


def approvals(t):
    return Approvals(*(actor(t, "finance-" + s) for s in ("maker", "checker", "reviewer")))


def finance_step(t):
    a = approvals(t)
    phase = t.phase
    if phase == "post":
        checkout.post_verified(t.order.payment_intents.get().pk, a)
        require(checkout.funded(t.order))
        return "choice"
    if phase.startswith("refund"):
        case = t.data["refund"]
        if phase == "refund":
            adjustments.prepare(a.preparer, case)
            return "refund_check"
        if phase == "refund_check":
            adjustments.review(a.reviewer, case, approve=True)
            return "refund_post"
        adjustments.authorize(a.authorizer, case, approve=True)
        adjustments.submit(case, a)
        require(adjustments.verify(case, a).state == "confirmed")
        ordering.cancel_locked_order(t.order, actor=actor(t, "dispatch"))
        return "reconcile"
    if phase == "settle":
        policy = settlements.register_policy(
            t.market_id, a, commission_bps=0, errand_minor=0, driver_minor=0
        )
        settlements.register_destination(a.reviewer, t.market_id, actor(t, "errand").pk, "errand")
        batch = settlements.prepare(a.preparer, t.order_id, policy.pk, key=uuid4())
        t.data["batch"] = str(batch.pk)
        return "review"
    if phase == "review":
        settlements.review(a.reviewer, t.data["batch"])
        return "authorize"
    if phase == "authorize":
        batch = m.SettlementBatch.objects.get(pk=t.data["batch"], intent__order=t.order)
        settlements.authorize(a.authorizer, batch.pk)
        settlements.post(batch.pk, a)
        line = batch.lines.get()
        require(line.kind == "reimbursement")
        settlements.submit(line.pk, a)
        require(settlements.verify(line.pk, a).journal_id)
        return "reconcile"
    if phase == "reconcile":
        run = reconciliation.capture(
            actor(t, "finance-reconcile"), t.market_id, t.created, now(), key=uuid4()
        )
        t.data["statement"] = str(run.pk)
        t.data["results"] = [row["result"] for row in run.results]
        return "close"
    require(phase == "close" and t.data["results"] == ["matched", "matched"])
    reconciliation.decide(a.reviewer, t.data["statement"], close=True)
    return "closed"


EXTRA = {
    "pickup": ("unavailable",),
    "store": ("price",),
    "shop": ("update", "remove"),
    "quote": ("edit",),
    "choice": ("cancel",),
    "collect": ("short",),
    "consent": ("decline",),
    "shortage": ("decline",),
    "received": ("dispute",),
}


def execute(t, action, post):
    phase = t.phase
    require(action == "advance" or action in EXTRA.get(phase, ()))
    if phase == "register":
        register(t)
        return "store"
    if phase == "store":
        if action == "price":
            offer = offers(t).get(pk=int(post["item"]))
            require(services.validate_price(post["price"]) > 0)
            services.set_seller_price(
                offer.seller.user, offer.pk, post["price"], expected_revision=offer.price_revision
            )
            inventory.set_seller_stock(
                offer.seller.user,
                offer.pk,
                post["stock"],
                expected_revision=offer.stock_revision,
                expected_qty=offer.available_qty,
            )
            return "store"
        require(any(p.available_qty >= ordering.offer_measurement(p).minimum for p in offers(t)))
        return "shop"
    if phase in ("shop", "quote"):
        return shopping(t, action, post)
    if phase == "pay":
        intent = t.order.payment_intents.get()
        checkout.submit(t.buyer, t.order_id, intent.pk, post["network"])
        require(checkout.verify(t.buyer, t.order_id, intent.pk).state == "verified")
        return "fund"
    if phase in ("fund", "check"):
        require(t.order.payment_intents.get().state == "verified")
        return "check" if phase == "fund" else "post"
    if phase == "choice":
        if action == "cancel":
            case = adjustments.request_case(t.buyer, t.order_id, "cancellation", key=uuid4())
            t.data["refund"] = str(case.pk)
            return "refund"
        return "confirm"
    if phase in ("confirm", "ready"):
        ordering.seller_transition(
            t.order,
            t.order.seller_orders.get().seller,
            "confirm" if phase == "confirm" else "qa_pending",
        )
        return "ready" if phase == "confirm" else "collect"
    if phase == "collect":
        return collect(t, action)
    if phase in ("shortage", "consent"):
        seller = phase == "shortage"
        proposal = m.ProcurementSubstitutionProposal.objects.get(pk=t.data["proposal"])
        exceptions.respond(
            t.order.seller_orders.get().seller.user if seller else t.buyer,
            proposal.pk,
            party="SELLER" if seller else "BUYER",
            accepted=action == "advance",
            key=uuid4(),
        )
        return "consent" if seller and action == "advance" else "held"
    if phase == "inspect":
        require(post.get("verified") == "yes")
        inspect(t)
        return "release"
    if phase in ("release", "pickup", "backup", "deliver", "finish"):
        if phase in ("deliver", "finish"):
            require(post.get("verified") == "yes")
        return custody_step(t, action, post)
    if phase == "received":
        if action == "dispute":
            case, _ = support.open_case(
                t.buyer, t.order_id, "QUALITY", "Synthetic quality concern. Check the delivery.", uuid4()
            )
            t.data["case"] = str(case.pk)
            return "support"
        return "settle"
    if phase in ("support", "resolve"):
        case = m.SupportCase.objects.get(pk=t.data["case"], order=t.order)
        take = phase == "support"
        support.change(
            actor(t, "support"),
            case.pk,
            "TAKE" if take else "RESOLVE",
            revision=case.revision,
            key=uuid4(),
            body="" if take else "Inspection checked. Synthetic concern resolved.",
        )
        return "resolve" if take else "settle"
    return finance_step(t)
