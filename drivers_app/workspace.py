"""Driver-only read models and explicit action eligibility."""
from datetime import timedelta
from django.db.models import Count, Q, Exists, OuterRef
from django.utils import timezone
from core_app.models import DeliveryIncident
from core_app.policies import driver_assignments, scoped_grants

ACTIVE_ORDER = ("DRIVER_ASSIGNED", "OUT_FOR_DELIVERY")


def active_assignments(user):
    return driver_assignments(user).filter(status__in=("ASSIGNED", "ACCEPTED"), order__status__in=ACTIVE_ORDER)


def incidents(user):
    from core_app.custody import driver_applications, enabled
    approved=driver_applications().filter(user_id=user.pk,market_id=OuterRef("assignment__order__market_id"))
    return DeliveryIncident.objects.filter(driver=user, driver__driverprofile__active=True).filter(Exists(scoped_grants(user, "DRIVER").filter(scope="ASSIGNED"))).filter(Q(assignment__order__fulfillment_version=0) | (Q(Exists(approved)) if enabled() else Q(pk__in=[])))


def metrics(user):
    active = active_assignments(user)
    return {
        "new": active.filter(status="ASSIGNED").count(),
        "active": active.filter(status="ACCEPTED").count(),
        "delivered": driver_assignments(user).filter(status="COMPLETED",
            delivered_at__gte=timezone.now()-timedelta(days=7)).count(),
        "incidents": incidents(user).filter(created_at__gte=timezone.now()-timedelta(days=7)).count(),
    }


def assignment_queue(user, section):
    base = driver_assignments(user)
    if section == "history":
        rows = base.exclude(Q(status__in=("ASSIGNED", "ACCEPTED"), order__status__in=ACTIVE_ORDER)).exclude(status__in=("DECLINED", "EXCEPTION"))
    else:
        rows = active_assignments(user)
    return rows.select_related("order__market").defer(
        "proof_image", "order__delivery_address", "order__delivery_phone", "order__delivery_landmark"
    ).annotate(item_count=Count("order__items")).order_by("-assigned_at", "-pk")


def visible_contact(assignment):
    return assignment.status == "ACCEPTED" and assignment.order.status in ACTIVE_ORDER and (not assignment.order.fulfillment_version or _receipt(assignment))


def _receipt(assignment):
    from core_app.models import CustodyReceipt
    return bool(assignment.picked_up_at and CustodyReceipt.objects.filter(dispatch__assignment=assignment,
        dispatch__version=assignment.dispatch_version,actor_id=assignment.driver_id,created_at=assignment.picked_up_at,
        dispatch__issue__isnull=True).exists())


def available_actions(assignment):
    order_status = assignment.order.status
    if assignment.order.fulfillment_version:
        if assignment.status=="ACCEPTED" and _receipt(assignment):
            return ("out_for_delivery",) if order_status=="DRIVER_ASSIGNED" else ("delivered",) if order_status=="OUT_FOR_DELIVERY" else ()
        return ()
    if assignment.status == "ASSIGNED" and order_status == "DRIVER_ASSIGNED":
        return ("accept", "decline")
    if assignment.status == "ACCEPTED" and order_status == "DRIVER_ASSIGNED":
        return ("out_for_delivery", "exception") if assignment.picked_up_at else ("pickup", "exception")
    if assignment.status == "ACCEPTED" and order_status == "OUT_FOR_DELIVERY":
        return ("delivered", "exception")
    return ()
