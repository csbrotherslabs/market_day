"""MD5.B preparation only: no collection, money movement or production activation."""
import hashlib
import json
from uuid import UUID

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core_app.auth_security import email_verified
from core_app.grants import actor_role, grants_for
from core_app.models import (Order, ProcurementTask, ProcurementLine, ProcurementAssignment,
                             ProcurementEvent, SellerOrder, StaffMFA)
from core_app.seller_orders import groups_consistent
from core_app.services import record_audit
from core_app.staff_mfa import mfa_satisfied, usable_factor

REASONS = ("UNAVAILABLE", "SAFETY", "SCHEDULING", "REQUESTED", "OTHER")
ACTIVE = ("ASSIGNED", "ACCEPTED")
OPERATIONS = ("ASSIGN", "WITHDRAW", "REASSIGN")


def _development_only():
    if settings.DJANGO_ENV not in ("development", "test"):
        raise PermissionDenied("Procurement execution is not enabled.")


def worker_markets(user):
    if not mfa_satisfied(user) or not email_verified(user) or actor_role(user) != "ERRAND":
        return grants_for(user).none().values("market_id")
    return grants_for(user, "ERRAND").filter(scope="MARKET", source="APPROVED",
        market__active=True, user__errandprofile__active=True).values("market_id")


def dispatcher_markets(user, *, write=False):
    rows = grants_for(user, "ADMIN_STAFF").none()
    if mfa_satisfied(user) and email_verified(user) and actor_role(user) == "ADMIN_STAFF":
        rows = grants_for(user, "ADMIN_STAFF").filter(scope="MARKET", source="APPROVED",
            market__active=True, capabilities__code="PROCUREMENT_READ")
        if write:
            rows = rows.filter(capabilities__code="PROCUREMENT_ASSIGN")
    return rows.values("market_id")


def visible_tasks(user, *, operations=False):
    """No buyer contact/receipt projection; callers select only planned line snapshots."""
    if settings.DJANGO_ENV not in ("development", "test"):
        return ProcurementTask.objects.none()
    rows = ProcurementTask.objects.filter(seller_order__order__procurement_version=1)
    if operations:
        return rows.filter(seller_order__order__market_id__in=dispatcher_markets(user))
    return rows.filter(seller_order__order__market_id__in=worker_markets(user),
        assignments__worker_id=user.pk, assignments__closed_at__isnull=True).distinct()


def _eligible_worker(user, market_id):
    return (user and user.is_active and email_verified(user) and grants_for(user, "ERRAND").filter(
        scope="MARKET", source="APPROVED", market_id=market_id, market__active=True,
        user__errandprofile__active=True).exists() and usable_factor(StaffMFA.objects.filter(
            user=user, enabled_at__isnull=False).values_list("secret", flat=True).first()))


@transaction.atomic
def materialize_locked(order):
    """Called inside checkout after original reservations, under the master lock."""
    _development_only()
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.procurement_version != 1 or order.status != "CREATED":
        raise ValidationError("Procurement tasks require a new eligible order.")
    groups = list(order.seller_orders.select_for_update().order_by("pk"))
    lines = list(order.items.order_by("pk"))
    if not groups_consistent(order, groups, lines):
        raise ValidationError("Order evidence inconsistent.")
    existing = list(ProcurementTask.objects.filter(seller_order__order=order).prefetch_related("lines"))
    if existing:
        expected = {group.pk: {line.pk for line in lines if line.seller_order_id == group.pk} for group in groups}
        actual = {task.seller_order_id: {line.order_item_id for line in task.lines.all()} for task in existing}
        if expected != actual:
            raise ValidationError("Procurement tasks inconsistent.")
        return existing
    tasks = ProcurementTask.objects.bulk_create([ProcurementTask(seller_order=group) for group in groups])
    by_group = {task.seller_order_id: task for task in tasks}
    ProcurementLine.objects.bulk_create([ProcurementLine(task=by_group[line.seller_order_id], order_item=line) for line in lines])
    return tasks


def _in_scope(query, market_id):
    return query.filter(market_id=market_id).exists()


@transaction.atomic
def command(actor, task_id, action, *, revision, key, worker_id=None, reason=""):
    """Lock every participating user in ID order, master, seller group, task, attempt.
    Never call this from a view that already locks a different actor out of order.
    """
    _development_only()
    if not actor.is_authenticated or not actor.is_active or not actor.pk:
        raise PermissionDenied("Procurement action not permitted.")
    if action not in dict(ProcurementEvent.ACTIONS) or type(revision) is not int or not 0 <= revision < 2**63-1:
        raise ValidationError("Invalid action or revision.")
    if action in ("ASSIGN", "REASSIGN"):
        if type(worker_id) is not int or not 0 < worker_id < 2**31 or worker_id == actor.pk:
            raise ValidationError("Choose a different eligible worker.")
    elif worker_id is not None:
        raise ValidationError("Unexpected worker.")
    if (action in ("DECLINE", "WITHDRAW", "REASSIGN") and reason not in REASONS) or (action in ("ASSIGN", "ACCEPT") and reason):
        raise ValidationError("Select a valid reason.")
    try:
        key = UUID(str(key))
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("Invalid request key.")
    payload = hashlib.sha256(json.dumps([action, revision, worker_id, reason], separators=(",", ":")).encode()).hexdigest()
    hint = ProcurementTask.objects.filter(pk=task_id).values("seller_order_id", "seller_order__order_id").first()
    if not hint:
        raise PermissionDenied("Task unavailable.")
    old_worker = ProcurementAssignment.objects.filter(task_id=task_id, closed_at__isnull=True).values_list("worker_id", flat=True).first()
    ids = {actor.pk, worker_id, old_worker} - {None}
    users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by("pk")}
    fresh = users.get(actor.pk)
    if not fresh or not fresh.is_active:
        raise PermissionDenied("Task unavailable.")
    fresh._staff_mfa = getattr(actor, "_staff_mfa", None)
    fresh._workspace_context = getattr(actor, "_workspace_context", None)
    order = Order.objects.select_for_update().get(pk=hint["seller_order__order_id"])
    group = SellerOrder.objects.select_for_update().get(pk=hint["seller_order_id"], order=order)
    task = ProcurementTask.objects.select_for_update().get(pk=task_id, seller_order=group)
    ops = action in OPERATIONS
    if not order.procurement_version or not _in_scope(dispatcher_markets(fresh, write=True) if ops else worker_markets(fresh), order.market_id):
        raise PermissionDenied("Task unavailable.")
    prior = task.events.filter(key=key).first()
    if prior:
        if prior.actor_id != fresh.pk:
            raise PermissionDenied("Task unavailable.")
        if prior.payload_hash != payload:
            raise ValidationError("Request key already used.")
        return prior, False
    if order.financial_version:
        from core_app.payments.adjustments import cancellation_hold
        if cancellation_hold(order) and action in ("ASSIGN","REASSIGN","ACCEPT"):
            raise ValidationError("Cancellation refund holds procurement assignment.")
    if not ops and not task.assignments.filter(worker=fresh, closed_at__isnull=True).exists():
        raise PermissionDenied("Task unavailable.")
    if task.revision != revision:
        raise ValidationError("Task changed. Refresh before continuing.")
    if order.status not in ("CREATED", "SELLER_CONFIRMED") or group.stage != "READY":
        raise ValidationError("Seller preparation or order state does not permit assignment.")
    groups = list(order.seller_orders.all())
    items = list(order.items.all())
    if not groups_consistent(order, groups, items) or set(task.lines.values_list("order_item_id", flat=True)) != {
            item.pk for item in items if item.seller_order_id == group.pk}:
        raise ValidationError("Procurement plan inconsistent.")
    active = task.assignments.select_for_update().filter(closed_at__isnull=True).first()
    if (active and (active.worker_id not in users or active.status != task.status)) or (not active and task.status != "PENDING"):
        raise ValidationError("Assignment changed or requires review.")
    if not ops and (not active or active.worker_id != fresh.pk):
        raise PermissionDenied("Task unavailable.")
    if active and action in ("WITHDRAW", "REASSIGN"):
        from core_app.models import ProcurementAuthorization
        from core_app.procurement_exceptions import holding
        if holding(task):
            raise ValidationError("Unresolved procurement exception holds assignment.")
        if ProcurementAuthorization.objects.filter(assignment=active, revocation__isnull=True).exists():
            raise ValidationError("Revoke unused authorization or reconcile retained procurement evidence first.")
    now = timezone.now()
    if action in ("ASSIGN", "REASSIGN"):
        if (action == "ASSIGN" and task.status != "PENDING") or (action == "REASSIGN" and (not active or active.worker_id == worker_id)):
            raise ValidationError("Invalid assignment transition.")
        if not _eligible_worker(users.get(worker_id), order.market_id):
            raise ValidationError("Worker unavailable or not eligible for this market.")
        if active:
            active.status, active.closed_at = "WITHDRAWN", now
            active.save(update_fields=["status", "closed_at"])
        attempt = ProcurementAssignment.objects.create(task=task, worker_id=worker_id, assigned_by=fresh)
        next_status = "ASSIGNED"
    elif action == "ACCEPT" and task.status == "ASSIGNED":
        attempt = active
        if not _eligible_worker(fresh, order.market_id):
            raise PermissionDenied("Task unavailable.")
        attempt.status, attempt.accepted_at = "ACCEPTED", now
        attempt.save(update_fields=["status", "accepted_at"])
        next_status = "ACCEPTED"
    elif (action == "DECLINE" and task.status == "ASSIGNED") or (action == "WITHDRAW" and active):
        attempt = active
        attempt.status, attempt.closed_at = ("DECLINED" if action == "DECLINE" else "WITHDRAWN"), now
        attempt.save(update_fields=["status", "closed_at"])
        next_status = "PENDING"
    else:
        raise ValidationError("Invalid assignment transition.")
    event = ProcurementEvent.objects.create(task=task, actor=fresh, assignment=attempt, key=key, revision=revision+1,
        action=action, from_status=task.status, to_status=next_status, payload_hash=payload, reason=reason)
    task.status, task.revision = next_status, revision+1
    task.save(update_fields=["status", "revision"])
    record_audit(fresh, "procurement." + action.lower(), task, reason=reason or action, correlation_id=key)
    from core_app.communications.notifications import capture_procurement
    capture_procurement(event)
    return event, True
