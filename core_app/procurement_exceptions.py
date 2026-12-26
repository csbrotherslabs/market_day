"""MD5.D immutable discrepancy, proposal and consent evidence. No execution or financial adjustment."""
from decimal import Decimal
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum, Count, F
from django.utils import timezone

from core_app import procurement, procurement_spending as spending
from core_app.catalog_policy import eligible_offers
from core_app.grants import actor_role, grants_for, shopper_grants
from core_app.measurements import measurement, quantity, offer_measurement, line_total
from core_app.models import (Order, SellerOrder, ProcurementTask, ProcurementAssignment, ProcurementException,
    ProcurementExceptionDecision, ProcurementSubstitutionProposal, ProcurementSubstitutionResponse,
    ProcurementCommitment, ProcurementAuthorization, ProcurementReceiptLine, Product)
from core_app.services import record_audit

EXCEPTION = "PROCUREMENT_EXCEPTION"
LINE_KINDS = ("UNAVAILABLE", "SHORTAGE", "EXCESS", "DAMAGED", "WRONG_UNIT", "WRONG_ITEM", "PRICE_VARIANCE")
QTY_KINDS = ("UNAVAILABLE", "SHORTAGE", "EXCESS", "DAMAGED", "WRONG_UNIT")
PROPOSABLE = ("UNAVAILABLE", "SHORTAGE", "WRONG_ITEM")
RESUMABLE = ("UNAVAILABLE", "SHORTAGE", "PRICE_VARIANCE", "OVER_BUDGET")


def holding(task):
    task_id = task.pk if isinstance(task, ProcurementTask) else task
    return ProcurementException.objects.filter(task_id=task_id).filter(Q(decision__isnull=True) | Q(decision__outcome="ESCALATE")).exists()


def line_summary(task):
    """Pending/rejected observations are not verified quantities or physical custody."""
    entries = []
    for line in task.lines.select_related("order_item__product__catalog").order_by("pk").annotate(
        observed=Sum("receipt_lines__quantity"),
        verified=Sum("receipt_lines__quantity", filter=Q(receipt_lines__receipt__review__decision="VERIFIED")),
        variance_count=Count("receipt_lines", filter=~Q(receipt_lines__unit_price=F("order_item__unit_price")))):
        planned = line.order_item.qty_requested
        observed, verified = line.observed or Decimal("0"), line.verified or Decimal("0")
        entries.append({"line": line, "planned": planned, "observed": observed, "verified": verified,
            "unverified_gap": max(Decimal("0"), planned-verified), "price_variance": bool(line.variance_count)})
    return entries


def _case(task, case_id):
    row = task.exceptions.filter(pk=case_id).select_related("assignment", "line__order_item").first()
    if not row:
        raise PermissionDenied("Exception unavailable.")
    return row


def _independent(fresh, case, assignment):
    if case.assignment_id != assignment.pk or fresh.pk in (case.reported_by_id, assignment.worker_id):
        raise PermissionDenied("Independent exception reviewer required.")
    if ProcurementAuthorization.objects.filter(assignment=assignment, approved_by=fresh).exists():
        raise PermissionDenied("Spending approver cannot independently resolve this assignment.")


def _quantity(value, unit):
    try:
        return quantity(value, measurement(unit), inventory=True)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise ValidationError("Use an exact, supported observed quantity and unit.") from exc


@transaction.atomic
def report(actor, task_id, *, kind, key, line_id=None, commitment_id=None, observed_quantity=None,
           observed_unit="", observed_amount=None, operations=False):
    key = spending._key(key)
    fresh, task, assignment = spending._locked(actor, task_id, EXCEPTION if operations else None, allow_disputed=True)
    if kind not in dict(ProcurementException.KINDS):
        raise ValidationError("Choose a supported discrepancy.")
    line = task.lines.filter(pk=line_id).select_related("order_item").first() if line_id else None
    commitment = ProcurementCommitment.objects.filter(pk=commitment_id, authorization__assignment=assignment).first() if commitment_id else None
    if (kind in LINE_KINDS) != bool(line) or (kind in ("MISSING_RECEIPT", "REJECTED_RECEIPT")) != bool(commitment):
        raise ValidationError("Select an original line or commitment, as required by the discrepancy.")
    if bool(line_id) != bool(line) or bool(commitment_id) != bool(commitment):
        raise PermissionDenied("Evidence unavailable.")
    if (kind in QTY_KINDS) != (observed_quantity is not None) or (kind in QTY_KINDS) != bool(observed_unit):
        raise ValidationError("Observed quantity and unit are required only for quantity discrepancies.")
    if (kind in ("PRICE_VARIANCE", "OVER_BUDGET")) != (observed_amount is not None):
        raise ValidationError("Observed amount is required only for price or budget discrepancies.")
    qty = _quantity(observed_quantity, observed_unit) if kind in QTY_KINDS else None
    amount = spending._money(observed_amount, positive=False) if observed_amount is not None else None
    if line and kind in QTY_KINDS:
        item = line.order_item
        if ((kind == "WRONG_UNIT") != (observed_unit != item.unit_snapshot)
                or kind == "UNAVAILABLE" and qty != 0 or kind == "SHORTAGE" and not 0 <= qty < item.qty_requested
                or kind == "EXCESS" and qty <= item.qty_requested
                or kind == "DAMAGED" and not 0 < qty <= item.qty_requested
                or kind == "WRONG_UNIT" and qty <= 0):
            raise ValidationError("Observed quantity or unit does not match the exception type.")
    if kind == "PRICE_VARIANCE" and amount == line.order_item.unit_price:
        raise ValidationError("Observed unit price must differ from original price.")
    expected = dict(task_id=task.pk, assignment_id=assignment.pk, reported_by_id=fresh.pk, kind=kind,
        line_id=line_id, commitment_id=commitment_id, observed_quantity=qty, observed_unit=observed_unit, observed_amount=amount)
    prior = spending._existing(ProcurementException, key, expected)
    if prior:
        return prior, False
    from core_app.procurement_handoff import admitted
    if admitted(task.seller_order.order):
        raise ValidationError("After QA admission, use downstream exception handling.")
    if kind == "OVER_BUDGET":
        auth = ProcurementAuthorization.objects.filter(assignment=assignment, revocation__isnull=True).first()
        if amount <= (spending.budget(auth)["remaining"] if auth and auth.expires_at > timezone.now() else 0):
            raise ValidationError("Attempted amount is not above available authority.")
    if kind == "MISSING_RECEIPT" and hasattr(commitment, "receipt"):
        raise ValidationError("Receipt already exists.")
    if kind == "REJECTED_RECEIPT" and not (hasattr(commitment, "receipt") and
            getattr(getattr(commitment.receipt, "review", None), "decision", None) == "REJECTED"):
        raise ValidationError("No rejected receipt exists.")
    if task.exceptions.count() >= 100 or task.exceptions.filter(assignment=assignment, kind=kind,
            line_id=line_id, commitment_id=commitment_id).filter(Q(decision__isnull=True) | Q(decision__outcome="ESCALATE")).exists():
        raise ValidationError("An unresolved equivalent discrepancy exists or the case limit was reached.")
    row = spending._create(ProcurementException, key=key, **expected)
    record_audit(fresh, "procurement.exception_report", task, reason=kind, correlation_id=key)
    return row, True


@transaction.atomic
def decide(actor, task_id, case_id, *, outcome, key):
    key = spending._key(key)
    fresh, task, assignment = spending._locked(actor, task_id, EXCEPTION, allow_disputed=True)
    case = _case(task, case_id)
    _independent(fresh, case, assignment)
    expected = dict(case_id=case.pk, reviewer_id=fresh.pk, outcome=outcome)
    prior = spending._existing(ProcurementExceptionDecision, key, expected)
    if prior:
        return prior, False
    if outcome not in ("RESUME_ORIGINAL", "ESCALATE") or hasattr(case, "decision"):
        raise ValidationError("Exception already decided or action unavailable.")
    if outcome == "RESUME_ORIGINAL" and (case.kind not in RESUMABLE or hasattr(case, "proposal") or
            task.assignments.filter(authorization__commitments__isnull=False).exists()):
        raise ValidationError("Only a pre-commitment, non-substitution issue may resume the original plan. Retain hold otherwise.")
    row = spending._create(ProcurementExceptionDecision, key=key, **expected)
    record_audit(fresh, "procurement.exception_decide", task, reason=outcome, correlation_id=key)
    return row, True


@transaction.atomic
def propose(actor, task_id, case_id, *, offer_id, requested_quantity, expires_at, key):
    key = spending._key(key)
    fresh, task, assignment = spending._locked(actor, task_id, EXCEPTION, allow_disputed=True)
    case = _case(task, case_id)
    _independent(fresh, case, assignment)
    if case.kind not in PROPOSABLE or not case.line_id or not hasattr(expires_at, "tzinfo") or timezone.is_naive(expires_at):
        raise ValidationError("This discrepancy does not support an alternative proposal.")
    item = case.line.order_item
    qty = _quantity(requested_quantity, item.unit_snapshot)
    expected = dict(case_id=case.pk, proposed_by_id=fresh.pk, offer_id=offer_id, quantity=qty, expires_at=expires_at)
    prior = spending._existing(ProcurementSubstitutionProposal, key, expected)
    if prior:
        return prior, False
    if hasattr(case, "decision") or hasattr(case, "proposal") or expires_at <= timezone.now():
        raise ValidationError("Proposal is unavailable or already recorded.")
    if task.assignments.filter(authorization__commitments__isnull=False).exists():
        raise ValidationError("Post-commitment substitution requires reconciliation.")
    offer = eligible_offers().select_for_update(of=("self",)).filter(pk=offer_id, catalog__isnull=False,
        seller_id=item.seller_id, store_id=item.store_id_snapshot, unit=item.unit_snapshot).exclude(pk=item.product_id).first()
    if not offer or offer.catalog_id == item.product.catalog_id:
        raise ValidationError("Choose a different eligible catalog product from the original seller and store.")
    try:
        quantity(qty, offer_measurement(offer))
        price = spending._money(offer.display_price, positive=False)
        total = line_total(price, qty)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise ValidationError("Alternative measurement or price invalid.") from exc
    if qty > item.qty_requested or qty > offer.available_qty or total > item.line_total:
        raise ValidationError("Alternative exceeds original quantity, current available stock or original quoted line amount.")
    row = spending._create(ProcurementSubstitutionProposal, key=key, **expected, catalog_id=offer.catalog_id,
        product_name=offer.catalog.name, unit=offer.unit, indicative_unit_price=price, indicative_total=total)
    record_audit(fresh, "procurement.substitution_propose", task, reason="nonbinding alternative", correlation_id=key)
    return row, True


def party_proposals(actor, party):
    from django.conf import settings
    rows = ProcurementSubstitutionProposal.objects.filter(case__task__seller_order__order__procurement_version=1,
        case__task__seller_order__order__market__active=True)
    if settings.DJANGO_ENV not in ("development", "test") or not actor.is_authenticated or not actor.is_active:
        return rows.none()
    if party == "BUYER" and actor_role(actor) == "BUYER" and shopper_grants(actor).exists():
        return rows.filter(case__task__seller_order__order__buyer=actor, responses__party="SELLER", responses__accepted=True)
    if party == "SELLER" and actor_role(actor) == "SELLER" and grants_for(actor, "SELLER").filter(scope="OWNED").exists():
        return rows.filter(case__task__seller_order__seller__user=actor, case__task__seller_order__seller__active=True)
    return rows.none()


@transaction.atomic
def respond(actor, proposal_id, *, party, accepted, key):
    procurement._development_only()
    key = spending._key(key)
    if type(accepted) is not bool or party not in ("SELLER", "BUYER") or not actor.is_authenticated:
        raise PermissionDenied("Proposal unavailable.")
    hint = party_proposals(actor, party).filter(pk=proposal_id).values(
        "case__task_id", "case__task__seller_order_id", "case__task__seller_order__order_id", "case__assignment__worker_id").first()
    if not hint:
        raise PermissionDenied("Proposal unavailable.")
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in={actor.pk,hint["case__assignment__worker_id"]}).order_by("pk")}
    fresh = users.get(actor.pk)
    if not fresh:
        raise PermissionDenied("Proposal unavailable.")
    fresh._workspace_context = getattr(actor, "_workspace_context", None)
    order = Order.objects.select_for_update().get(pk=hint["case__task__seller_order__order_id"])
    group = SellerOrder.objects.select_for_update().get(pk=hint["case__task__seller_order_id"], order=order)
    task = ProcurementTask.objects.select_for_update().get(pk=hint["case__task_id"], seller_order=group)
    proposal = party_proposals(fresh, party).filter(pk=proposal_id, case__task=task).select_related("case__assignment").first()
    if not proposal or fresh.pk in (proposal.proposed_by_id, proposal.case.reported_by_id, proposal.case.assignment.worker_id):
        raise PermissionDenied("Proposal unavailable.")
    expected = dict(proposal_id=proposal.pk, actor_id=fresh.pk, party=party, accepted=accepted)
    prior = spending._existing(ProcurementSubstitutionResponse, key, expected)
    if prior:
        return prior, False
    if (hasattr(proposal.case,"decision") or proposal.expires_at <= timezone.now() or
            proposal.case.assignment.closed_at or task.status != "ACCEPTED" or group.stage != "READY" or
            order.status not in ("CREATED","SELLER_CONFIRMED","DISPUTED") or proposal.responses.filter(party=party).exists() or
            task.assignments.filter(authorization__commitments__isnull=False).exists()):
        raise ValidationError("Proposal closed, expired, or requires reconciliation.")
    if accepted:
        offer = eligible_offers().select_for_update(of=("self",)).filter(pk=proposal.offer_id,
            catalog_id=proposal.catalog_id, unit=proposal.unit, seller_id=group.seller_id,
            store_id=proposal.case.line.order_item.store_id_snapshot).first()
        if (not offer or offer.catalog.name != proposal.product_name or offer.available_qty < proposal.quantity
                or offer.display_price != proposal.indicative_unit_price):
            raise ValidationError("Alternative terms changed; do not accept stale evidence.")
    # Acceptance confirms the immutable proposal terms only. No order mutation.
    row = spending._create(ProcurementSubstitutionResponse, key=key, **expected)
    record_audit(fresh, "procurement.substitution_response", task, reason=party+("_ACCEPTED" if accepted else "_DECLINED"), correlation_id=key)
    return row, True
