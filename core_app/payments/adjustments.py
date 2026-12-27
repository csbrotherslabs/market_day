"""MD9.D: separately approved, evidence-bound synthetic financial exceptions."""
from uuid import UUID
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Sum
from django.utils import timezone
from core_app.grants import lock_actor, shopper_grants
from core_app.models import (Order, PaymentIntent, FinancialAdjustment as Case, MockRefund,
    InspectionObservation, ProcurementException, ProcurementSubstitutionProposal)
from core_app.procurement_handoff import no_spend_cancellation
from .authorization import require_finance
from .ledger import _mode, _lock_scope, _write, Approvals
from .ledger_types import Code, Entry, Kind, Side, SHARED
from .money import to_minor_units, round_calculation
from .mock import PaymentDenied


def financial_hold(order):
    """Future settlement must check this under the same order lock."""
    return Case.objects.filter(intent__order=order,state__in=Case.ACTIVE).exists() or cancellation_hold(order)


def cancellation_hold(order):
    return Case.objects.filter(intent__order=order,kind="cancellation",
        state__in=(*Case.ACTIVE,"confirmed")).exists()


def cancellation_resolved(order):
    return not Case.objects.filter(intent__order=order,state__in=Case.ACTIVE).exists() and Case.objects.filter(intent__order=order,kind="cancellation",
        state="confirmed",amount_minor=to_minor_units(order.total)).exists()


def _key(value):
    if not isinstance(value, UUID) or value.int==0:
        raise ValueError("Invalid adjustment request key")
    return value


def _order(actor, order_id):
    lock_actor(actor)
    order=Order.objects.select_for_update().filter(pk=order_id,financial_version=1).first()
    if not order or order.status=="CANCELLED":
        raise PermissionDenied("Financial order unavailable")
    return order


def _beneficiary(actor, order):
    if actor.pk==order.buyer_id or order.items.filter(seller__user_id=actor.pk).exists():
        raise PermissionDenied("Independent finance actor required")


def _cancel_terms(order):
    if order.status not in ("CREATED","SELLER_CONFIRMED") or (order.procurement_version and not no_spend_cancellation(order)):
        raise PaymentDenied("Cancellation needs separate operational exception review")
    return to_minor_units(order.total)


def _terms(order, kind, source):
    if kind=="cancellation" and source is None:
        return dict(amount_minor=_cancel_terms(order))
    if kind=="dispute" and source is None:
        return dict(amount_minor=0)
    if kind=="qa":
        obs=InspectionObservation.objects.select_related("line__order_item","submission").filter(
            pk=source,line__plan__order=order,submission__plan__order=order).first()
        if not obs or order.status not in ("QA_PARTIAL","QA_REJECTED","DISPUTED") or obs.condition=="PASS":
            raise PaymentDenied("Original inspection evidence required")
        item=obs.line.order_item
        if obs.line.requested!=item.qty_requested or not 0<=obs.accepted<item.qty_requested:
            raise PaymentDenied("Invalid original quantity evidence")
        amount=to_minor_units(item.line_total)-to_minor_units(round_calculation(item.unit_price*obs.accepted))
        if amount<=0:
            raise PaymentDenied("No positive original-line adjustment")
        return dict(amount_minor=amount,observation=obs)
    if kind=="price_variance":
        case=ProcurementException.objects.select_related("line__order_item").filter(pk=source,
            task__seller_order__order=order,kind="PRICE_VARIANCE",line__isnull=False,observed_amount__isnull=False).first()
        if not case or case.line.task_id!=case.task_id:
            raise PaymentDenied("Original procurement evidence required")
        delta=to_minor_units(case.observed_amount)-to_minor_units(case.line.order_item.unit_price)
        return dict(amount_minor=0,procurement_case=case,indicative_delta_minor=delta)
    if kind=="substitution":
        p=ProcurementSubstitutionProposal.objects.select_related("case__line__order_item").filter(pk=source,
            case__task__seller_order__order=order,case__line__isnull=False).first()
        if not p or p.case.line.task_id!=p.case.task_id:
            raise PaymentDenied("Original substitution evidence required")
        responses=list(p.responses.filter(accepted=True,created_at__lte=p.expires_at))
        if not any(r.party=="BUYER" and r.actor_id==order.buyer_id for r in responses) or not any(
                r.party=="SELLER" and r.actor_id==p.case.line.order_item.seller.user_id for r in responses):
            raise PaymentDenied("Buyer and original seller consent required")
        return dict(amount_minor=0,proposal=p,indicative_delta_minor=to_minor_units(p.indicative_total)-to_minor_units(p.case.line.order_item.line_total))
    raise PaymentDenied("Unsupported financial exception")


@transaction.atomic
def request_case(actor, order_id, kind, *, key, source=None):
    _mode()
    _key(key)
    order=_order(actor,order_id)
    if actor.pk==order.buyer_id:
        if not shopper_grants(actor).exists() or kind not in ("cancellation","dispute","qa"):
            raise PermissionDenied("Buyer financial request unavailable")
    else:
        _beneficiary(actor,order)
        require_finance(actor,"FINANCE_PREPARE",order.market_id)
    intent=order.payment_intents.filter(state="verified",journal__posted=True).first()
    if not intent:
        raise PaymentDenied("An independently posted collection is required")
    prior=Case.objects.filter(key=key).first()
    if prior:
        if (prior.intent_id,prior.requester_id,prior.kind,prior.observation_id or prior.procurement_case_id or prior.proposal_id)!=(intent.pk,actor.pk,kind,source):
            raise PaymentDenied("Adjustment replay conflict")
        return prior
    if financial_hold(order) or cancellation_hold(order):
        raise PaymentDenied("Resolve the existing financial exception first")
    if intent.adjustments.count()>=128:
        raise PaymentDenied("Financial exception limit reached; contact support")
    terms=_terms(order,kind,source)
    confirmed=intent.adjustments.filter(state="confirmed").aggregate(total=Sum("amount_minor"))["total"] or 0
    if terms["amount_minor"]+confirmed>intent.amount_minor:
        raise PaymentDenied("Refund exceeds unrefunded collection")
    if kind=="qa" and Case.objects.filter(observation=terms["observation"],state="confirmed").exists():
        raise PaymentDenied("Original inspection line already refunded")
    return Case.objects.create(key=key,intent=intent,kind=kind,requester=actor,**terms)


def _locked(actor, case_id, duty):
    lock_actor(actor)
    order_id=Case.objects.filter(pk=case_id).values_list("intent__order_id",flat=True).first()
    order=_order(actor,order_id)
    _beneficiary(actor,order)
    require_finance(actor,duty,order.market_id)
    case=Case.objects.select_for_update().select_related("intent").get(pk=case_id,intent__order=order)
    return order,case


def _advance(case,state,**values):
    for field,value in values.items():
        setattr(case,field,value)
    case.state=state
    case.updated_at=timezone.now()
    case.save(update_fields=["state","updated_at",*values])
    return case


@transaction.atomic
def prepare(actor, case_id):
    _mode()
    order,c=_locked(actor,case_id,"FINANCE_PREPARE")
    if c.state=="prepared" and c.prepared_by_id==actor.pk:
        return c
    if c.state!="requested":
        raise PaymentDenied("Preparation unavailable")
    return _advance(c,"prepared",prepared_by=actor,prepared_at=timezone.now())


@transaction.atomic
def review(actor, case_id, *, approve):
    _mode()
    order,c=_locked(actor,case_id,"FINANCE_REVIEW")
    if type(approve) is not bool or actor.pk==c.prepared_by_id or actor.pk==c.requester_id:
        raise PermissionDenied("Independent review required")
    target="reviewed" if approve else "rejected"
    if c.state==target and c.reviewed_by_id==actor.pk and c.authorized_by_id is None:
        return c
    if c.state!="prepared":
        raise PaymentDenied("Review unavailable")
    return _advance(c,target,reviewed_by=actor,reviewed_at=timezone.now())


@transaction.atomic
def authorize(actor, case_id, *, approve):
    _mode()
    order,c=_locked(actor,case_id,"FINANCE_AUTHORIZE")
    if type(approve) is not bool or actor.pk in (c.prepared_by_id,c.reviewed_by_id,c.requester_id):
        raise PermissionDenied("Independent authorization required")
    target=("approved" if c.amount_minor else "closed") if approve else "rejected"
    if c.state==target and c.authorized_by_id==actor.pk:
        return c
    if c.state!="reviewed":
        raise PaymentDenied("Authorization unavailable")
    if approve and c.kind=="cancellation":
        _cancel_terms(order)
    return _advance(c,target,
        authorized_by=actor,authorized_at=timezone.now())


def _approved_actors(c, approvals):
    if type(approvals) is not Approvals or [a.pk for a in (approvals.preparer,approvals.reviewer,approvals.authorizer)] != [
            c.prepared_by_id,c.reviewed_by_id,c.authorized_by_id]:
        raise PermissionDenied("Recorded independent approvals required")


def _execution(case_id, approvals):
    if type(approvals) is not Approvals:
        raise PermissionDenied("Recorded independent approvals required")
    initial=Case.objects.select_related("intent__order").get(pk=case_id)
    _approved_actors(initial,approvals)
    list(User.objects.select_for_update().filter(pk__in=[initial.intent.order.buyer_id,initial.prepared_by_id,
        initial.reviewed_by_id,initial.authorized_by_id]).order_by("pk"))
    order=Order.objects.select_for_update().get(pk=initial.intent.order_id)
    c=Case.objects.select_for_update().select_related("intent").get(pk=case_id)
    _approved_actors(c,approvals)
    for a in (approvals.preparer,approvals.reviewer,approvals.authorizer):
        _beneficiary(a,order)
    market,ids=_lock_scope(order.market_id,approvals)
    return order,c,market,ids


@transaction.atomic
def submit(case_id, approvals, *, scenario="succeeded"):
    """Trusted synthetic harness; no scenario or amount accepted from HTTP."""
    _mode()
    order,c,_,_=_execution(case_id,approvals)
    if c.state in ("submitted","uncertain","confirmed","failed") and MockRefund.objects.filter(adjustment=c).exists():
        return c
    if c.state!="approved" or scenario not in ("pending","unknown","succeeded","failed") or not c.amount_minor:
        raise PaymentDenied("Refund submission unavailable")
    from .settlements import refund_available
    if not refund_available(c.intent,c.amount_minor):
        raise PaymentDenied("Settlement or advance exists; reconciliation required")
    if c.kind=="cancellation":
        _cancel_terms(order)
    from django.conf import settings
    from core_app.models import MockCollection
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(9030047)")
    from core_app.models import MockDisbursement
    if MockCollection.objects.count()+MockRefund.objects.count()+MockDisbursement.objects.count()>=settings.MD9_PAYMENT.attempt_limit:
        raise PaymentDenied("Synthetic provider attempt ceiling reached")
    MockRefund.objects.create(adjustment=c,reference=f"mock-refund-{c.pk.hex}",
        collection_reference=c.intent.mock_collection.reference,amount_minor=c.amount_minor,status=scenario)
    return _advance(c,"uncertain" if scenario=="unknown" else "submitted")


@transaction.atomic
def resolve_mock(case_id, status):
    _mode()
    row=MockRefund.objects.select_for_update().get(adjustment_id=case_id)
    if row.status==status:
        return
    if status not in ("succeeded","failed") or row.status not in ("pending","unknown"):
        raise PaymentDenied("Synthetic refund result is final")
    row.status=status
    row.save(update_fields=["status"])


@transaction.atomic
def verify(case_id, approvals):
    _mode()
    order,c,market,ids=_execution(case_id,approvals)
    if c.state=="confirmed":
        return c
    if c.state not in ("submitted","uncertain"):
        raise PaymentDenied("Refund verification unavailable")
    row=MockRefund.objects.filter(adjustment=c).first()
    if not row or (row.reference,row.collection_reference,row.amount_minor,row.currency)!=(
            f"mock-refund-{c.pk.hex}",c.intent.mock_collection.reference,c.amount_minor,"GHS"):
        raise PaymentDenied("Independent refund evidence unavailable")
    if row.status=="failed":
        return _advance(c,"failed")
    if row.status!="succeeded":
        target="uncertain" if row.status=="unknown" else "submitted"
        return c if c.state==target else _advance(c,target)
    j=_write(market,ids,kind=Kind.REFUND,subject=order.checkout_quote_id,key=c.pk,evidence=c.pk,
        source=c.intent.journal_id,entries=(
            Entry(Code.BUYER_LIABILITY,order.checkout_quote_id,Side.DEBIT,c.amount_minor),
            Entry(Code.PROVIDER_CLEARING,SHARED,Side.CREDIT,c.amount_minor)))
    result=_advance(c,"confirmed",journal=j)
    from .financial_notices import capture
    capture(j,order.buyer_id)
    return result


@transaction.atomic
def close_failed(actor, case_id):
    _mode()
    _,c=_locked(actor,case_id,"FINANCE_AUTHORIZE")
    if c.state!="failed" or c.authorized_by_id!=actor.pk:
        raise PaymentDenied("Only the original authorizer may close a confirmed failure")
    return _advance(c,"closed")
