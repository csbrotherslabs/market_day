"""Transactional lifecycle policy and customer-safe tracking projection."""
from functools import wraps
from django.db import transaction
from django.db.models import F, Q

from core_app.models import (Order, OrderTrackingEvent, OrderLifecycleEvent, OrderExceptionReview,
                             QAReport, DeliveryAssignment, DeliveryEvidence, DeliveryIncident)

class LifecycleError(ValueError):
    pass


def lifecycle_feedback(route):
    """Catch policy failures outside the view's atomic block, after rollback."""
    def decorate(view):
        @wraps(view)
        def wrapped(request, order_id, *args, **kwargs):
            try:
                return view(request, order_id, *args, **kwargs)
            except LifecycleError as exc:
                from django.contrib import messages
                from django.shortcuts import redirect
                messages.error(request, str(exc))
                return redirect(route, order_id=order_id)
        return wrapped
    return decorate


EXCEPTION_STATES = ("QA_PARTIAL", "QA_REJECTED", "DISPUTED")
TRANSITIONS = {
    "SELLER_PREPARE": {"CREATED": ("SELLER_CONFIRMED", "QA_PENDING"), "SELLER_CONFIRMED": ("QA_PENDING",)},
    "PROCUREMENT_HANDOFF": {"SELLER_CONFIRMED": ("QA_PENDING",)},
    "QA_INSPECT": {"QA_PENDING": ("QA_APPROVED", "QA_PARTIAL", "QA_REJECTED")},
    "QA_PACK": {"QA_APPROVED": ("DRIVER_PENDING_ASSIGNMENT",)},
    "DISPATCH": {"DRIVER_PENDING_ASSIGNMENT": ("DRIVER_ASSIGNED",)},
    "DRIVER_DECLINE": {"DRIVER_ASSIGNED": ("DRIVER_PENDING_ASSIGNMENT",)},
    "DRIVER_OUT": {"DRIVER_ASSIGNED": ("OUT_FOR_DELIVERY",)},
    "DRIVER_DELIVER": {"OUT_FOR_DELIVERY": ("DELIVERED",)},
    "DRIVER_EXCEPTION": {"DRIVER_ASSIGNED": ("DISPUTED",), "OUT_FOR_DELIVERY": ("DISPUTED",)},
    "OPS_DISPUTE": {state: ("DISPUTED",) for state, _ in Order.STATUS_CHOICES
                    if state not in ("CANCELLED", "DISPUTED")},
    "CANCEL": {"CREATED": ("CANCELLED",), "SELLER_CONFIRMED": ("CANCELLED",)},
}


def permitted(before, after, action, *, legacy=False):
    if legacy and action == "QA_INSPECT" and before == "SELLER_CONFIRMED":
        return after in TRANSITIONS["QA_INSPECT"]["QA_PENDING"]
    return after in TRANSITIONS.get(action, {}).get(before, ())


def record_order_created(order, *, actor=None):
    if order.lifecycle_version == 1:
        event = OrderLifecycleEvent.objects.create(order=order, revision=0, from_status="", to_status="CREATED",
                                           action="CREATE", actor_id_snapshot=getattr(actor, "pk", None))
        from core_app.communications.notifications import capture_order
        capture_order(event)
    OrderTrackingEvent.objects.create(order=order, status=order.status)


def _evidence(order, status, action, actor):
    if order.fulfillment_version:
        if action in ("DISPATCH","DRIVER_OUT","DRIVER_DELIVER","DRIVER_DECLINE","DRIVER_EXCEPTION"):
            from core_app.custody import lifecycle_evidence
            if not lifecycle_evidence(order,action,actor):
                return False
        if action=="QA_PACK":
            from core_app.packaging import released
            if not released(order,actor):
                return False
        if action=="QA_INSPECT":
            from core_app.models import InspectionSubmission
            if not InspectionSubmission.objects.filter(plan__order=order,inspector=actor,result=status.removeprefix("QA_")).exists():
                return False
    if order.procurement_version:
        from django.conf import settings
        from core_app.procurement_handoff import AFTER, admitted, order_ready, qa_actor, no_spend_cancellation, cancellation_actor
        from core_app.models import ProcurementHandoffAcceptance
        if settings.DJANGO_ENV not in ("development","test"):
            return False
        if action=="CANCEL" and (not no_spend_cancellation(order) or not cancellation_actor(actor,order)):
            return False
        if status in AFTER or action in ("QA_INSPECT","QA_PACK"):
            if not order_ready(order):
                return False
            if action=="PROCUREMENT_HANDOFF":
                latest=ProcurementHandoffAcceptance.objects.filter(handoff__task__seller_order__order=order).order_by("-pk").first()
                if not latest or latest.receiver_id!=getattr(actor,"pk",None) or admitted(order):
                    return False
            elif not admitted(order) or (status=="QA_PENDING" and action!="PROCUREMENT_HANDOFF"):
                return False
            if action in ("QA_INSPECT","QA_PACK") and not qa_actor(actor,order):
                return False
    elif action=="PROCUREMENT_HANDOFF":
        return False
    if order.seller_decomposition_version:
        from core_app.seller_orders import groups_consistent
        prior = order.status
        order.status = status
        try:
            if not groups_consistent(order, list(order.seller_orders.all()), list(order.items.all())):
                return False
        finally:
            order.status = prior
    if not order.lifecycle_version:
        return True
    if action == "CANCEL":
        return not order.items.filter(reserved_qty__gt=0).exists()
    if action == "QA_INSPECT":
        return QAReport.objects.filter(order=order, result=status.removeprefix("QA_"),
                                       qa_user=actor).exists()
    if action in ("QA_PACK", "DISPATCH"):
        if not QAReport.objects.filter(order=order, result="APPROVED", packed_at__isnull=False,
                                       packed_by__isnull=False).exists():
            return False
        if not order.items.exists() or order.items.filter(Q(qty_approved__isnull=True) |
                ~Q(qty_approved=F("qty_requested")) | Q(qty_requested__lte=0) | ~Q(qa_condition="PASS")).exists():
            return False
        if action == "QA_PACK":
            return True
    if action == "DISPATCH":
        return DeliveryAssignment.objects.filter(order=order, status="ASSIGNED", assigned_by=actor,
                                                 assigned_at__isnull=False).exists()
    if action.startswith("DRIVER_"):
        assignment = DeliveryAssignment.objects.filter(order=order, driver=actor).first()
        if not assignment:
            return False
        if action in ("DRIVER_DECLINE", "DRIVER_EXCEPTION"):
            kind = "DECLINED" if action == "DRIVER_DECLINE" else "EXCEPTION"
            return assignment.status == kind and DeliveryIncident.objects.filter(
                assignment=assignment, dispatch_version=assignment.dispatch_version, driver=actor, kind=kind).exists()
        if action == "DRIVER_OUT":
            return bool(assignment.status == "ACCEPTED" and assignment.accepted_at and assignment.picked_up_at)
        if action == "DRIVER_DELIVER":
            return bool(assignment.status == "COMPLETED" and assignment.picked_up_at and assignment.delivered_at
                        and assignment.handoff_recipient in dict(DeliveryAssignment.HANDOFF_CHOICES)
                        and DeliveryEvidence.objects.filter(assignment=assignment).exists())
    return True


@transaction.atomic
def set_order_status(order, status, *, action, actor=None):
    """Caller authorizes action and holds order lock before changing dependent records."""
    current = Order.objects.select_for_update().get(pk=order.pk)
    if (current.status, current.lifecycle_revision) != (order.status, order.lifecycle_revision):
        raise LifecycleError("Order changed. Reload before taking action.")
    if status not in ("CREATED", "CANCELLED", "DISPUTED"):
        from core_app.payments.checkout import require_funding
        require_funding(current)
    if order.status == status and action == "SELLER_PREPARE" and status in ("CREATED", "SELLER_CONFIRMED"):
        return False
    if (current.lifecycle_version or current.lifecycle_revision) and not current.lifecycle_events.filter(
            revision=current.lifecycle_revision, to_status=current.status).exists():
        raise LifecycleError("Current lifecycle evidence is missing. Contact operations.")
    if not permitted(order.status, status, action, legacy=order.checkout_key is None):
        raise LifecycleError("Invalid order lifecycle transition.")
    if not _evidence(order, status, action, actor):
        raise LifecycleError("Required order lifecycle evidence is missing or inconsistent.")
    revision = order.lifecycle_revision + 1
    event = OrderLifecycleEvent.objects.create(order=order, revision=revision, from_status=order.status, to_status=status,
                                       action=action, actor_id_snapshot=getattr(actor, "pk", None))
    order.status, order.lifecycle_revision = status, revision
    order.save(update_fields=["status", "lifecycle_revision", "updated_at"])
    OrderTrackingEvent.objects.create(order=order, status=status)
    from core_app.communications.notifications import capture_order
    capture_order(event)
    return True


@transaction.atomic
def acknowledge_exception(order, event_id, actor, notes):
    """Caller enforces ORDER_DISPUTE market scope. No state/stock/payment side effects."""
    current = Order.objects.select_for_update().get(pk=order.pk)
    event = current.lifecycle_events.filter(pk=event_id, to_status__in=EXCEPTION_STATES).first()
    if not event or current.status != event.to_status or current.lifecycle_revision != event.revision:
        raise ValueError("No current observed exception available for review.")
    if not notes or len(notes) > 2000:
        raise ValueError("Provide review notes of up to 2,000 characters.")
    return OrderExceptionReview.objects.get_or_create(event=event, defaults={
        "reviewer_id_snapshot": actor.pk, "notes": notes})
