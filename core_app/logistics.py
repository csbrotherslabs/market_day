"""MD7.F read models and fixed-code delivery coordination. No lifecycle mutation."""
from datetime import timedelta
from uuid import UUID, uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q, F, Avg, ExpressionWrapper, DurationField, OuterRef, Subquery
from django.utils import timezone
from django.db.models.functions import TruncDate
from core_app import custody, delivery_tracking as tracking
from core_app.dispatch_routes import market_scope
from core_app.delivery_zones import valid_destination
from core_app.models import (Order, DeliveryAssignment, DeliveryIncident, DeliveryZone, DispatchRun,
    Market, DeliveryCommunication, CustodyDispatch, OrderLifecycleEvent)
from core_app.grants import shopper_grants
from core_app.services import record_audit

ACTIVE = ("DRIVER_PENDING_ASSIGNMENT", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY", "DISPUTED")
MAX_ROWS = 20


def buyer_order(actor, order_id):
    if not shopper_grants(actor).exists():
        raise PermissionDenied
    order = Order.objects.filter(pk=order_id, buyer=actor).first()
    if not order:
        raise PermissionDenied
    return order


def timeline(order):
    # Recorded status evidence, not a reconstructed journey. No staff IDs or private notes.
    return list(order.tracking_events.order_by("-created_at", "-pk")[:30])


def communication_context(actor, order_id, role):
    if role == "BUYER":
        return tracking.buyer_context(actor, order_id)
    if role == "DRIVER":
        return tracking.driver_context(actor, order_id)
    raise PermissionDenied


def communication_panel(actor, order, role):
    try:
        _, d = communication_context(actor, order.pk, role)
    except PermissionDenied:
        return None
    return {"choices": DeliveryCommunication.BUYER_CODES if role == "BUYER" else DeliveryCommunication.DRIVER_CODES,
            "messages": d.communications.order_by("-created_at", "-pk")[:12],
            "key": uuid4(), "version": d.version, "dispatch_id": d.pk, "role": role}


@transaction.atomic
def send_message(actor, order_id, *, role, code, key, version, dispatch_id):
    choices = DeliveryCommunication.BUYER_CODES if role == "BUYER" else DeliveryCommunication.DRIVER_CODES if role == "DRIVER" else ()
    try:
        key = UUID(str(key))
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("Invalid request.") from None
    if code not in dict(choices) or type(version) is not int or type(dispatch_id) is not int:
        raise ValidationError("Invalid message.")
    fresh = User.objects.select_for_update().get(pk=actor.pk)
    fresh._workspace_context = getattr(actor, "_workspace_context", None)
    if not fresh.is_active or fresh.profile.session_generation != actor.profile.session_generation:
        raise PermissionDenied
    # Pre-check scope before acquiring the order lock, then recheck after it.
    order, _ = communication_context(fresh, order_id, role)
    Order.objects.select_for_update().get(pk=order.pk)
    order, d = communication_context(fresh, order_id, role)
    if d.pk != dispatch_id or d.version != version:
        raise ValidationError("Assignment changed.")
    prior = DeliveryCommunication.objects.filter(key=key).first()
    if prior:
        if (prior.dispatch_id, prior.sender_id, prior.role, prior.code) != (d.pk, fresh.pk, role, code):
            raise ValidationError("Request key already used.")
        return prior, False
    rows = d.communications.filter(role=role)
    if rows.count() >= 12 or rows.filter(created_at__gte=timezone.now()-timedelta(seconds=20)).exists():
        raise ValidationError("Message limit reached. Wait or use existing support.")
    msg = DeliveryCommunication.objects.create(dispatch=d, sender=fresh, role=role, code=code, key=key)
    record_audit(fresh, "delivery.communication", msg, correlation_id=key)
    from core_app.communications.notifications import capture_coordination
    capture_coordination(msg)
    return msg, True


def markets(actor):
    return Market.objects.filter(pk__in=market_scope(actor), active=True, country_ref_id="GH", country_ref__active=True).order_by("name","pk")


def selected_market(actor, market_id):
    permitted = markets(actor)
    if not permitted.exists():
        raise PermissionDenied
    if market_id is None:
        return permitted.first()
    found = permitted.filter(pk=market_id).first()
    if not found:
        raise PermissionDenied
    return found


def summary(market, days):
    now = timezone.now()
    orders = Order.objects.filter(market=market, fulfillment_version=1)
    cohort = orders.filter(created_at__gte=now-timedelta(days=days), created_at__lte=now)
    # Aggregate counts only, no customer locations or inferred demand.
    counts = cohort.aggregate(total=Count("pk"), geographic=Count("pk", filter=Q(destination_snapshot__isnull=False)),
        delivered=Count("pk", filter=Q(status="DELIVERED")), disputed=Count("pk", filter=Q(status="DISPUTED")),
        cancelled=Count("pk", filter=Q(status="CANCELLED")))
    active = orders.filter(status__in=ACTIVE)
    stage = {r["status"]:r["total"] for r in active.values("status").annotate(total=Count("pk"))}
    departure = OrderLifecycleEvent.objects.filter(order_id=OuterRef("pk"), action="DRIVER_OUT", to_status="OUT_FOR_DELIVERY").order_by("-revision")
    delayed = active.filter(status="OUT_FOR_DELIVERY").annotate(departed_at=Subquery(departure.values("created_at")[:1])).filter(departed_at__lt=now-timedelta(minutes=60)).count()
    counts.update(active=sum(stage.values()), pending=stage.get("DRIVER_PENDING_ASSIGNMENT",0),
                  underway=stage.get("OUT_FOR_DELIVERY",0), held=stage.get("DISPUTED",0),
                  delayed=delayed)
    completed = DeliveryAssignment.objects.filter(order__in=cohort, status="COMPLETED", order__status="DELIVERED",
        picked_up_at__isnull=False, delivered_at__gte=F("picked_up_at"))
    duration = completed.aggregate(n=Count("pk"), avg=Avg(ExpressionWrapper(F("delivered_at")-F("picked_up_at"),output_field=DurationField())))
    counts.update(duration_count=duration["n"], mean_minutes=round(duration["avg"].total_seconds()/60,1) if duration["avg"] else None,
                  zones=DeliveryZone.objects.filter(market=market,active=True).count())
    counts["completion_pct"] = round(100*counts["delivered"]/counts["total"],1) if counts["total"] else None
    counts["daily"] = list(cohort.annotate(day=TruncDate("created_at")).values("day").annotate(total=Count("pk")).order_by("-day")[:31])
    return counts


def active_rows(market):
    incident = DeliveryIncident.objects.filter(assignment__order_id=OuterRef("pk"),
        dispatch_version=F("assignment__dispatch_version")).order_by("-created_at","-pk")
    return Order.objects.filter(market=market, fulfillment_version=1,status__in=ACTIVE).select_related(
        "deliveryassignment__driver").annotate(incident_reason=Subquery(incident.values("reason")[:1])).order_by("updated_at","pk")


def fleet(market):
    # Bounded page; fail closed on Redis outage. No private destination, precise
    # driver location, account phone, or historical tracking point returned.
    result = []
    backend = None
    if tracking.enabled():
        try:
            backend = tracking.store()
        except tracking.TrackingUnavailable:
            pass
    for order in active_rows(market).filter(status="OUT_FOR_DELIVERY")[:MAX_ROWS]:
        row = {"order_id": order.pk, "state": "UNAVAILABLE"}
        try:
            d = tracking.eligible(order)
            row["driver_id"] = d.driver_id
            row["state"] = "NOT_SHARING" if backend else "UNAVAILABLE"
            if backend:
                try:
                    state = backend.read(d.driver_id)
                except tracking.TrackingUnavailable:
                    backend = None
                    row["state"] = "UNAVAILABLE"
                    state = None
                if tracking._matches(state,d,d.driver.profile.session_generation) and state.get("ops_consent") is True:
                    row.update(tracking.projection(state["sample"]))
        except PermissionDenied:
            pass
        result.append(row)
    return result


def active_runs(market):
    return DispatchRun.objects.filter(market=market, jobs__dispatch__assignment__status__in=("ASSIGNED","ACCEPTED","EXCEPTION"),
        jobs__dispatch__assignment__dispatch_version=F("jobs__dispatch__version"),
        jobs__dispatch__assignment__driver_id=F("driver_id")).distinct().order_by("-pk")[:10]


def zones(market):
    # Coarse service coverage metadata only; no buyer coordinates.
    result = []
    for zone in DeliveryZone.objects.filter(market=market,active=True).order_by("pk")[:50]:
        result.append({"label":zone.label, "latitude":round(float(zone.latitude),2),
                       "longitude":round(float(zone.longitude),2), "radius_km":round(zone.radius_m/1000,1)})
    return result
