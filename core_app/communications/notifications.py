"""MD8.E: capture committed domain evidence, not arbitrary messages.

Captures run inside the originating transaction. Projection is independent of
checkout/fulfillment and cannot issue a provider request. Staff receive only
in-app notices, evaluated through their existing session/record scopes.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from core_app import policies
from core_app.catalog_policy import ghana_markets
from core_app.models import (BusinessNotification, CommunicationTemplate, PhoneIdentity,
    MarketBriefingPreference, MarketPriceBriefing, OrderLifecycleEvent, SellerOrder,
    ProcurementEvent, InspectionAssignmentEvent, PackageRelease, CustodyDispatch,
    DeliveryCommunication, OfferPriceEvent)
from . import gateway as g
from .mock import CommunicationDenied
from .phone_identity import eligible

COPY = {
    "price_digest": "Your watched market prices are ready for review.",
    "buyer_order": "Your order has an update.",
    "buyer_delivery": "Your delivery has an update.",
    "seller_order": "One of your seller orders has an update.",
    "errand_assignment": "You have a procurement assignment update.",
    "qa_assignment": "You have an inspection assignment update.",
    "package_release": "Your verified packaging release was recorded.",
    "driver_dispatch": "You have a delivery assignment update.",
    "buyer_coordination": "There is a delivery coordination update.",
    "driver_coordination": "There is a delivery coordination update.",
    "seller_price": "A price observation was recorded for one of your offers.",
    "market_briefing": "Your selected market has a new observed-price briefing.",
    "support_update": "There is an update to your support case.",
    "finance_update": "A recorded test financial transaction is available in your account.",
}
EXTERNAL = {"price_digest": "market_briefing", "buyer_order": "order_update", "buyer_delivery": "delivery_update",
    "buyer_coordination": "delivery_update", "market_briefing": "market_briefing", "support_update":"support_update"}
DELIVERY_ACTIONS = ("QA_PACK", "DISPATCH", "DRIVER_OUT", "DRIVER_DELIVER",
    "DRIVER_DECLINE", "DRIVER_EXCEPTION")


def enabled():
    return g.enabled()


def _capture(kind, source_id, recipient_id, observed_at):
    if not enabled():
        return
    if not connection.in_atomic_block:
        raise RuntimeError("Notification capture requires the source transaction")
    if kind not in COPY or not recipient_id:
        raise ValueError("Invalid notification source")
    BusinessNotification.objects.get_or_create(kind=kind, source_id=source_id,
        recipient_id=recipient_id, defaults={"observed_at": observed_at,
            "expires_at": observed_at+timedelta(hours=24), "created_at": timezone.now()})


def capture_order(event, *, sellers_only=False):
    if not enabled() or event.order.lifecycle_version != 1:
        return
    order = event.order
    if not sellers_only:
        kind = "buyer_delivery" if event.action in DELIVERY_ACTIONS else "buyer_order"
        _capture(kind, event.pk, order.buyer_id, event.created_at)
    if order.financial_version:
        from core_app.payments.checkout import funded
        if not funded(order):
            return
    # Creation is captured after immutable seller group creation, not guessed from the cart.
    for uid in order.seller_orders.values_list("seller__user_id", flat=True).distinct():
        _capture("seller_order", event.pk, uid, event.created_at)


def capture_created_sellers(order):
    if enabled():
        event = order.lifecycle_events.filter(revision=0, action="CREATE").first()
        if event:
            capture_order(event, sellers_only=True)


def capture_procurement(event):
    if enabled() and event.action in ("ASSIGN", "REASSIGN"):
        _capture("errand_assignment", event.pk, event.assignment.worker_id, event.created_at)


def capture_inspection(event):
    if enabled() and event.action == "ASSIGN":
        _capture("qa_assignment", event.pk, event.worker_id, event.created_at)


def capture_package(release):
    if enabled():
        _capture("package_release", release.pk, release.actor_id, release.created_at)


def capture_dispatch(dispatch):
    if enabled():
        _capture("driver_dispatch", dispatch.pk, dispatch.driver_id, dispatch.assigned_at)


def capture_coordination(message):
    if enabled():
        d = message.dispatch
        if message.role == "DRIVER":
            _capture("buyer_coordination", message.pk, d.assignment.order.buyer_id, message.created_at)
        elif message.role == "BUYER":
            _capture("driver_coordination", message.pk, d.driver_id, message.created_at)


def capture_price(event):
    if enabled():
        _capture("seller_price", event.pk, event.actor_id_snapshot, event.created_at)


def _buyer_order(user, order_id):
    return policies.buyer_orders(user).filter(pk=order_id).exists()


def _current_dispatch(d):
    return (d.version == d.assignment.dispatch_version and d.driver_id == d.assignment.driver_id
            and d.assignment.status in ("ASSIGNED", "ACCEPTED", "COMPLETED")
            and not hasattr(d, "issue"))


def _briefing_current(user, briefing, notice):
    return (eligible(user) and ghana_markets().filter(pk=briefing.market_id).exists()
        and MarketBriefingPreference.objects.filter(user_id=user.pk, market_id=briefing.market_id,
            updated_at__lte=notice.observed_at).exists())


def source_allowed(notice, user):
    """Owner and current record access. Staff checks use the actual HTTP MFA context."""
    if not user.is_active or notice.recipient_id != user.pk:
        return False
    kind, pk = notice.kind, notice.source_id
    if kind == "price_digest":
        from core_app.intelligence.notifications import digest_lines
        return bool(digest_lines(notice,user))
    if kind == "finance_update":
        from core_app.payments.financial_notices import allowed
        return allowed(notice,user)
    if kind in ("buyer_order", "buyer_delivery", "seller_order"):
        event = OrderLifecycleEvent.objects.filter(pk=pk, order__lifecycle_version=1).first()
        if not event:
            return False
        if kind == "seller_order":
            return (policies.scoped_grants(user, "SELLER").filter(scope="OWNED").exists()
                and SellerOrder.objects.filter(order_id=event.order_id,
                    seller__user_id=user.pk, seller__active=True).exists())
        expected = "buyer_delivery" if event.action in DELIVERY_ACTIONS else "buyer_order"
        return kind == expected and _buyer_order(user, event.order_id)
    if kind == "errand_assignment":
        from core_app.procurement import visible_tasks
        event = ProcurementEvent.objects.filter(pk=pk, action__in=("ASSIGN", "REASSIGN"),
            assignment__worker=user, assignment__closed_at__isnull=True).first()
        return bool(event and visible_tasks(user).filter(pk=event.task_id).exists())
    if kind == "qa_assignment":
        from core_app.qa_inspection import visible_plans
        event = InspectionAssignmentEvent.objects.filter(pk=pk, worker=user, action="ASSIGN").first()
        return bool(event and not InspectionAssignmentEvent.objects.filter(plan_id=event.plan_id,
            revision__gt=event.revision, action__in=("ASSIGN","WITHDRAW")).exists()
            and visible_plans(user).filter(pk=event.plan_id).exists())
    if kind == "package_release":
        from core_app.packaging import visible_plans
        release = PackageRelease.objects.filter(pk=pk, actor=user).select_related("submission").first()
        return bool(release and visible_plans(user).filter(pk=release.submission.plan_id).exists())
    if kind == "driver_dispatch":
        d = CustodyDispatch.objects.filter(pk=pk, driver=user).select_related("assignment").first()
        return bool(d and _current_dispatch(d) and policies.driver_assignments(user).filter(pk=d.assignment_id).exists())
    if kind in ("buyer_coordination", "driver_coordination"):
        msg = DeliveryCommunication.objects.filter(pk=pk).select_related("dispatch__assignment").first()
        if not msg or not _current_dispatch(msg.dispatch):
            return False
        d = msg.dispatch
        from core_app.delivery_tracking import eligible as tracking_eligible
        try:
            if tracking_eligible(d.assignment.order).pk != d.pk:
                return False
        except PermissionDenied:
            return False
        if kind == "buyer_coordination":
            return msg.role == "DRIVER" and msg.sender_id == d.driver_id and _buyer_order(user, d.assignment.order_id)
        return (msg.role == "BUYER" and msg.sender_id == d.assignment.order.buyer_id
                and d.driver_id == user.pk and policies.driver_assignments(user).filter(pk=d.assignment_id).exists())
    if kind == "seller_price":
        event = OfferPriceEvent.objects.filter(pk=pk, actor_id_snapshot=user.pk).first()
        return bool(event and policies.seller_products(user).filter(pk=event.product_id,
            seller_id=event.seller_id_snapshot,seller__active=True).exists())
    if kind == "support_update":
        from .support import enabled as support_enabled
        from core_app.models import SupportCaseEvent
        event=SupportCaseEvent.objects.filter(pk=pk,case__owner=user,case__order__buyer=user,
            action__in=("TAKE","STAFF_REPLY","ESCALATE","RESOLVE")).select_related("case").first()
        return bool(support_enabled() and event and _buyer_order(user,event.case.order_id))
    if kind == "market_briefing":
        briefing = MarketPriceBriefing.objects.filter(pk=pk).first()
        return bool(briefing and _briefing_current(user, briefing, notice))
    return False


def external_allowed(event_key, user, template, consent):
    """D's OTP-independent gateway rechecks E's source and pre-event opt-in.
    Unlinked D intents remain supported; E event keys are retained UUIDs.
    """
    notice = BusinessNotification.objects.filter(pk=event_key).first()
    if notice is None:
        return True
    if notice.kind == "price_digest":
        from core_app.intelligence.notifications import digest_lines
        return (template.code == "market_briefing" and template.channel == "whatsapp"
                and consent.recorded_at <= notice.observed_at and notice.expires_at > timezone.now()
                and bool(digest_lines(notice,user,external=True)))
    return (EXTERNAL.get(notice.kind) == template.code and user.pk == notice.recipient_id
        and consent.recorded_at <= notice.observed_at and notice.expires_at > timezone.now()
        and source_allowed(notice, user))


@transaction.atomic
def project(notice_id):
    """No provider I/O here. One channel chosen by explicit pre-event consent."""
    if not enabled():
        raise CommunicationDenied("Synthetic notifications unavailable")
    snapshot = BusinessNotification.objects.filter(pk=notice_id).values("recipient_id").first()
    if not snapshot:
        return False
    user = User.objects.select_for_update().get(pk=snapshot["recipient_id"])
    notice = BusinessNotification.objects.select_for_update().get(pk=notice_id)
    if notice.outcome != "pending":
        return False
    now = timezone.now()
    outcome = "in_app"
    if now >= notice.expires_at or not user.is_active:
        outcome = "suppressed"
    elif notice.kind in EXTERNAL:
        if not source_allowed(notice, user):
            outcome = "suppressed"
        elif eligible(user):
            claim = PhoneIdentity.objects.filter(user=user, method="MOCK_OTP",
                revoked_at__isnull=True, verified_at__lte=notice.observed_at).first()
            if claim:
                from .languages import selected_locale
                locale = selected_locale(user)
                code = EXTERNAL[notice.kind]
                purpose = g.CATALOG[(code, 1, "en")][0]
                for channel in (("whatsapp",) if notice.kind == "price_digest" else ("whatsapp", "sms")):
                    consent = g._latest(claim.pk, channel, purpose)
                    if not consent or consent.decision != "opt_in" or consent.recorded_at > notice.observed_at:
                        continue
                    # Preferred opted-in channel only. A paused/missing template is not a reason
                    # to switch channels or silently override the user's preferred consent.
                    template = CommunicationTemplate.objects.filter(code=code, version=1, locale="en",
                        channel=channel, state="synthetic").first() if locale=="en" else None
                    if template:
                        try:
                            g.enqueue(event_key=notice.pk, claim_id=claim.pk, template_id=template.pk,
                                      expires_at=notice.expires_at)
                            outcome = "queued"
                        except CommunicationDenied:
                            pass
                    break
    # No worker can assert MFA for staff. Their source is revalidated on each session read.
    notice.outcome, notice.processed_at = outcome, now
    notice.save(update_fields=["outcome","processed_at"])
    return True


def pending_ids(limit=50):
    if not enabled() or type(limit) is not int or not 1 <= limit <= 100:
        raise CommunicationDenied("Invalid synthetic batch")
    return list(BusinessNotification.objects.filter(outcome="pending").order_by("created_at","pk")
        .values_list("pk",flat=True)[:limit])


def visible(user, limit=50, kinds=None):
    """Bounded owner-only preview; no counts of hidden/unauthorized records."""
    if not enabled() or not user.is_authenticated or not user.is_active:
        return []
    candidates = BusinessNotification.objects.filter(recipient=user, created_at__gte=timezone.now()-timedelta(days=7)).exclude(outcome="suppressed")
    if kinds is not None:
        candidates=candidates.filter(kind__in=kinds)
    candidates=candidates.order_by("-created_at","-pk")[:min(100,max(1,limit))]
    return [n for n in candidates if source_allowed(n,user)]


@transaction.atomic
def choose_market(user_id, market_id):
    if not enabled():
        raise PermissionDenied
    user = User.objects.select_for_update().get(pk=user_id)
    if not eligible(user):
        raise PermissionDenied
    if market_id is not None and not ghana_markets().filter(pk=market_id).exists():
        raise ValidationError("Select an available Ghana market.")
    row, created = MarketBriefingPreference.objects.get_or_create(user=user, defaults={"market_id":market_id,"updated_at":timezone.now()})
    if not created and row.market_id != market_id:
        row.market_id, row.updated_at = market_id, timezone.now()
        row.save(update_fields=["market","updated_at"])
    return row


@transaction.atomic
def fanout_briefing(briefing_id, limit=50):
    if not enabled() or type(limit) is not int or not 1 <= limit <= 100:
        raise CommunicationDenied("Invalid synthetic batch")
    briefing = MarketPriceBriefing.objects.select_for_update().get(pk=briefing_id)
    if (timezone.now() >= briefing.created_at+timedelta(hours=24)
            or not ghana_markets().filter(pk=briefing.market_id).exists()):
        return 0
    prior = BusinessNotification.objects.filter(kind="market_briefing",
        source_id=briefing.pk,recipient_id=OuterRef("user_id"))
    users = MarketBriefingPreference.objects.filter(market_id=briefing.market_id,
        updated_at__lte=briefing.created_at, user__is_active=True).filter(~Exists(prior))\
        .order_by("user_id").values_list("user_id",flat=True)[:limit]
    identifiers = list(users)
    count = 0
    for uid in identifiers:
        User.objects.select_for_update().get(pk=uid)
        if MarketBriefingPreference.objects.filter(user_id=uid, market_id=briefing.market_id,
                updated_at__lte=briefing.created_at).exists():
            _capture("market_briefing", briefing.pk, uid, briefing.created_at)
            count += 1
    return count
