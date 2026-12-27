"""MD5.C synthetic spending evidence. No actual fund transfer, ledger or settlement."""
import hashlib
import json
import re
from decimal import Decimal
from uuid import UUID

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction, IntegrityError
from django.db.models import Sum
from django.utils import timezone

from core_app import procurement
from core_app.auth_security import email_verified
from core_app.grants import actor_role, grants_for
from core_app.measurements import money, quantity, measurement, line_total
from core_app.models import (Order, SellerOrder, ProcurementTask, ProcurementAssignment,
    ProcurementAuthorization, ProcurementAuthorizationRevocation, ProcurementCommitment,
    ProcurementReceipt, ProcurementReceiptLine, ProcurementReceiptReview)
from core_app.services import record_audit
from core_app.staff_mfa import mfa_satisfied
from core_app.utils.private_evidence import sanitize_photo

AUTHORIZE = "PROCUREMENT_AUTHORIZE"
VERIFY = "PROCUREMENT_VERIFY"


def scoped_markets(user, code):
    rows = grants_for(user, "ADMIN_STAFF").none()
    if actor_role(user) == "ADMIN_STAFF" and email_verified(user) and mfa_satisfied(user):
        rows = grants_for(user, "ADMIN_STAFF").filter(scope="MARKET", source="APPROVED",
            market__active=True, capabilities__code="PROCUREMENT_READ").filter(capabilities__code=code)
    return rows.values("market_id")


def _key(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValidationError("Invalid request key.") from exc


def _money(value, positive=True):
    try:
        result = money(value)
        if result != Decimal(value) or (positive and result <= 0):
            raise ValueError()
        return result
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise ValidationError("Use a valid GHS amount with at most two decimal places.") from exc


def _locked(actor, task_id, code=None, *, allow_disputed=False, allow_advanced=False):
    procurement._development_only()
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Task unavailable.")
    hint = ProcurementTask.objects.filter(pk=task_id).values("seller_order_id", "seller_order__order_id").first()
    worker_id = ProcurementAssignment.objects.filter(task_id=task_id, closed_at__isnull=True).values_list("worker_id", flat=True).first()
    if not hint or not worker_id:
        raise PermissionDenied("Task unavailable.")
    users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in={actor.pk, worker_id}).order_by("pk")}
    fresh = users.get(actor.pk)
    if not fresh or not fresh.is_active:
        raise PermissionDenied("Task unavailable.")
    fresh._staff_mfa = getattr(actor, "_staff_mfa", None)
    fresh._workspace_context = getattr(actor, "_workspace_context", None)
    order = Order.objects.select_for_update().get(pk=hint["seller_order__order_id"])
    group = SellerOrder.objects.select_for_update().get(pk=hint["seller_order_id"], order=order)
    task = ProcurementTask.objects.select_for_update().get(pk=task_id, seller_order=group)
    assignment = task.assignments.select_for_update().filter(closed_at__isnull=True, status="ACCEPTED").first()
    scope = scoped_markets(fresh, code) if code else procurement.worker_markets(fresh)
    if not scope.filter(market_id=order.market_id).exists() or not assignment or assignment.worker_id != worker_id:
        raise PermissionDenied("Task unavailable.")
    if (code and fresh.pk == assignment.worker_id) or (not code and fresh.pk != assignment.worker_id):
        raise PermissionDenied("Independent authority or assigned worker required.")
    permitted_states = ("CREATED", "SELLER_CONFIRMED", "DISPUTED") if allow_disputed else ("CREATED", "SELLER_CONFIRMED")
    if allow_advanced:
        from core_app.procurement_handoff import AFTER
        permitted_states = (*permitted_states, *AFTER, "DISPUTED")
    if (task.status != "ACCEPTED" or order.procurement_version != 1 or group.stage != "READY" or order.status not in permitted_states):
        raise ValidationError("Task does not permit this action.")
    return fresh, task, assignment


def _existing(model, key, expected):
    row = model.objects.filter(key=key).first()
    if row and any(getattr(row, field) != value for field, value in expected.items()):
        raise ValidationError("Request key already used.")
    return row


def _create(model, **fields):
    try:
        with transaction.atomic():
            return model.objects.create(**fields)
    except IntegrityError as exc:
        raise ValidationError("Duplicate or inconsistent procurement evidence.") from exc


def budget(authorization):
    """Pending/rejected receipt consumes full commitment; verified consumes observed cost."""
    used = Decimal("0.00")
    observed = Decimal("0.00")
    outstanding = Decimal("0.00")
    for commitment in authorization.commitments.select_related("receipt__review").defer("receipt__image_webp").all():
        receipt = getattr(commitment, "receipt", None)
        review = getattr(receipt, "review", None) if receipt else None
        if receipt:
            observed += receipt.amount
        if review and review.decision == "VERIFIED":
            used += receipt.amount
        else:
            used += commitment.amount
            outstanding += commitment.amount - (receipt.amount if receipt else Decimal("0"))
    return {"used": used, "observed": observed, "outstanding": outstanding,
            "remaining": authorization.ceiling - used}


@transaction.atomic
def authorize(actor, task_id, *, ceiling, expires_at, revision, key):
    key, ceiling = _key(key), _money(ceiling)
    if not hasattr(expires_at, "tzinfo") or timezone.is_naive(expires_at):
        raise ValidationError("Explicit timezone-aware expiration required.")
    fresh, task, assignment = _locked(actor, task_id, AUTHORIZE)
    expected = dict(assignment_id=assignment.pk, approved_by_id=fresh.pk, ceiling=ceiling, expires_at=expires_at)
    prior = _existing(ProcurementAuthorization, key, expected)
    if prior:
        return prior, False
    from core_app.procurement_handoff import submitted
    if submitted(task):
        raise ValidationError("Custody offer freezes procurement spending evidence.")
    if (type(revision) is not int or revision != task.revision or expires_at <= timezone.now() or
            not procurement._eligible_worker(User.objects.get(pk=assignment.worker_id), task.seller_order.order.market_id)):
        raise ValidationError("Refresh the task, confirm worker eligibility and choose a future expiration.")
    from core_app.procurement_exceptions import holding
    if holding(task):
        raise ValidationError("Unresolved procurement exception holds spending.")
    if ProcurementAuthorization.objects.filter(assignment=assignment).exists():
        raise ValidationError("An authorization already exists; no top-ups or replacement in this batch.")
    row = _create(ProcurementAuthorization, key=key, **expected)
    record_audit(fresh, "procurement.authorize", task, reason="synthetic spending ceiling", correlation_id=key)
    return row, True


@transaction.atomic
def revoke(actor, task_id, authorization_id, *, key):
    key = _key(key)
    fresh, task, assignment = _locked(actor, task_id, AUTHORIZE, allow_disputed=True)
    auth = ProcurementAuthorization.objects.filter(pk=authorization_id, assignment=assignment).first()
    if not auth:
        raise PermissionDenied("Authorization unavailable.")
    expected = dict(authorization_id=auth.pk, actor_id=fresh.pk)
    prior = _existing(ProcurementAuthorizationRevocation, key, expected)
    if prior:
        return prior, False
    from core_app.procurement_handoff import submitted
    if submitted(task):
        raise ValidationError("Custody offer freezes procurement spending evidence.")
    if auth.commitments.exists() or hasattr(auth, "revocation"):
        raise ValidationError("Authorization has retained commitments or is already revoked; reconciliation required.")
    row = _create(ProcurementAuthorizationRevocation, key=key, **expected)
    record_audit(fresh, "procurement.authorization_revoke", task, reason="unused authorization", correlation_id=key)
    return row, True


@transaction.atomic
def commit(actor, task_id, authorization_id, *, amount, key):
    key, amount = _key(key), _money(amount)
    fresh, task, assignment = _locked(actor, task_id)
    auth = ProcurementAuthorization.objects.filter(pk=authorization_id, assignment=assignment).first()
    if not auth:
        raise PermissionDenied("Authorization unavailable.")
    expected = dict(authorization_id=auth.pk, worker_id=fresh.pk, amount=amount)
    prior = _existing(ProcurementCommitment, key, expected)
    if prior:
        return prior, False
    from core_app.procurement_handoff import submitted
    if submitted(task):
        raise ValidationError("Custody offer freezes procurement spending evidence.")
    if auth.commitments.count() >= 100 or auth.expires_at <= timezone.now() or hasattr(auth, "revocation") or amount > budget(auth)["remaining"]:
        raise ValidationError("Authorization expired, revoked or insufficient.")
    from core_app.procurement_exceptions import holding
    if holding(task):
        raise ValidationError("Unresolved procurement exception holds spending.")
    # Retained rejected evidence requires independent resolution in D, no further purchases.
    if auth.commitments.filter(receipt__review__decision="REJECTED").exists():
        raise ValidationError("Rejected receipt requires reconciliation.")
    row = _create(ProcurementCommitment, key=key, **expected)
    record_audit(fresh, "procurement.commit", task, reason="synthetic commitment", correlation_id=key)
    return row, True


def _line_values(task, submitted):
    if not isinstance(submitted, list) or not 0 < len(submitted) <= 100:
        raise ValidationError("Submit one or more planned lines.")
    planned = {p.pk: p for p in task.lines.select_related("order_item")}
    seen, result = set(), []
    for row in submitted:
        try:
            line_id, unit, raw_qty, raw_price = row
            if type(line_id) is not int or line_id in seen or line_id not in planned:
                raise ValueError()
            line = planned[line_id]
            item = line.order_item
            if unit != item.unit_snapshot:
                raise ValueError()
            if not isinstance(raw_qty, (str, int, Decimal)) or isinstance(raw_qty, bool):
                raise ValueError()
            qty = quantity(raw_qty, measurement(unit), inventory=True)
            if qty <= 0 or qty > item.qty_requested:
                raise ValueError()
            unit_price = _money(raw_price, positive=False)
            total = line_total(unit_price, qty)
        except (ValueError, TypeError, ArithmeticError) as exc:
            raise ValidationError("Invalid original line, unit, quantity or price.") from exc
        seen.add(line_id)
        result.append((line_id, unit, qty, unit_price, total))
    return sorted(result)


@transaction.atomic
def submit_receipt(actor, task_id, commitment_id, *, reference, amount, lines, upload, key):
    key, amount = _key(key), _money(amount)
    fresh, task, assignment = _locked(actor, task_id, allow_disputed=True)
    commitment = ProcurementCommitment.objects.filter(pk=commitment_id, authorization__assignment=assignment, worker=fresh).first()
    if not commitment:
        raise PermissionDenied("Commitment unavailable.")
    if not isinstance(reference, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ./_-]{0,79}", reference.strip()):
        raise ValidationError("Provide a valid receipt reference.")
    reference = " ".join(reference.upper().split())
    values = _line_values(task, lines)
    if sum(v[4] for v in values) != amount or amount > commitment.amount:
        raise ValidationError("Receipt total must match rounded lines and the commitment ceiling.")
    try:
        image = sanitize_photo(upload)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if not image:
        raise ValidationError("Receipt photo required.")
    digest = hashlib.sha256(image).hexdigest()
    payload = hashlib.sha256(json.dumps([(p,u,format(q,".3f"),format(up,".2f"),format(t,".2f")) for p,u,q,up,t in values]).encode()).hexdigest()
    expected = dict(task_id=task.pk, commitment_id=commitment.pk, submitted_by_id=fresh.pk,
        reference=reference, amount=amount, image_sha256=digest, payload_hash=payload, line_count=len(values))
    prior = _existing(ProcurementReceipt, key, expected)
    if prior:
        return prior, False
    from core_app.procurement_handoff import submitted
    if submitted(task):
        raise ValidationError("Custody offer freezes procurement spending evidence.")
    if hasattr(commitment, "receipt"):
        raise ValidationError("Commitment already has receipt evidence.")
    for line_id, _, qty, _, _ in values:
        previous = ProcurementReceiptLine.objects.filter(planned_line_id=line_id).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
        planned = task.lines.get(pk=line_id).order_item.qty_requested
        if previous + qty > planned:
            raise ValidationError("Aggregate observed quantity exceeds the original plan.")
    receipt = _create(ProcurementReceipt, key=key, image_webp=image, **expected)
    ProcurementReceiptLine.objects.bulk_create([ProcurementReceiptLine(receipt=receipt, planned_line_id=p,
        unit=u, quantity=q, unit_price=up, amount=t) for p,u,q,up,t in values])
    record_audit(fresh, "procurement.receipt_submit", task, reason="synthetic receipt observation", correlation_id=key)
    return receipt, True


@transaction.atomic
def review_receipt(actor, task_id, receipt_id, *, decision, reason, key):
    key = _key(key)
    fresh, task, assignment = _locked(actor, task_id, VERIFY, allow_disputed=True)
    receipt = ProcurementReceipt.objects.filter(pk=receipt_id, task=task, commitment__authorization__assignment=assignment).select_related("commitment__authorization").first()
    if not receipt or fresh.pk in (receipt.submitted_by_id, receipt.commitment.authorization.approved_by_id):
        raise PermissionDenied("Independent receipt verification required.")
    if not (decision == "VERIFIED" and reason == "MATCHED" or decision == "REJECTED" and reason in ("UNREADABLE", "MISMATCH", "DUPLICATE", "OTHER")):
        raise ValidationError("Choose a valid review decision.")
    expected = dict(receipt_id=receipt.pk, reviewer_id=fresh.pk, decision=decision, reason=reason)
    prior = _existing(ProcurementReceiptReview, key, expected)
    if prior:
        return prior, False
    from core_app.procurement_handoff import submitted
    if submitted(task):
        raise ValidationError("Custody offer freezes procurement spending evidence.")
    if hasattr(receipt, "review"):
        raise ValidationError("Receipt already reviewed.")
    if (not receipt.lines.exists() or sum(receipt.lines.values_list("amount", flat=True)) != receipt.amount or
            hashlib.sha256(bytes(receipt.image_webp)).hexdigest() != receipt.image_sha256):
        raise ValidationError("Receipt evidence is inconsistent.")
    row = _create(ProcurementReceiptReview, key=key, **expected)
    record_audit(fresh, "procurement.receipt_review", task, reason=decision, correlation_id=key)
    return row, True
