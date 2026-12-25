"""MD6.C immutable discrepancy evidence and independent advisory reinspection."""
import hashlib
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from core_app import qa_inspection as qa
from core_app.models import (QualityException, QualityExceptionPhoto, QualityExceptionReview,
    QualityReinspection)
from core_app.grants import grants_for
from core_app.procurement_handoff import qa_actor
from core_app.services import record_audit
from core_app.utils.private_evidence import sanitize_photo

REVIEW = "QA_EXCEPTION_REVIEW"
MAX_PHOTOS = 5


def codes_for(line, actual, accepted, identity, packaging):
    return ([("MISSING" if actual == 0 else "SHORT")] if actual < line.requested else
            ["EXCESS"] if actual > line.requested else []) + (
            ["IDENTITY_MISMATCH"] if not identity else []) + (
            ["PACKAGING_DAMAGE"] if not packaging else []) + (
            ["CONDITION_REJECTED"] if accepted < min(actual,line.requested) else [])


def reason_valid(reason, actual, accepted, condition):
    return (reason in dict(QualityException.REASONS)
            and (reason == "UNSPECIFIED" or (condition != "PASS" and actual > 0 and accepted < actual))
            and (reason != "SUSPECTED_CONTAMINATION" or accepted == 0))


def metadata(measured, reasons, photos):
    reasons = {} if reasons is None else reasons
    photos = {} if photos is None else photos
    if not isinstance(reasons, dict) or not isinstance(photos, dict) or len(photos)>MAX_PHOTOS:
        raise ValidationError("At most five exception photos are permitted.")
    eligible = {p.pk for p,a,q,c,i,k in measured if c != "PASS"}
    if not set(reasons) <= eligible or not set(photos) <= eligible:
        raise ValidationError("Additional evidence must identify a non-passing original line.")
    result = {}
    for p,a,q,c,i,k in measured:
        if c == "PASS":
            continue
        reason = reasons.get(p.pk,"UNSPECIFIED")
        if not reason_valid(reason,a,q,c):
            raise ValidationError("Defect classification is inconsistent with the measurement.")
        data = None
        if p.pk in photos:
            try:
                data = sanitize_photo(photos[p.pk])
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            if not data:
                raise ValidationError("Invalid exception photo.")
        result[p.pk] = (codes_for(p,a,q,i,k),reason,data,hashlib.sha256(data).hexdigest() if data else "")
    return result


def retain(submission, metadata):
    for observation in submission.observations.all():
        if observation.line_id not in metadata:
            continue
        codes,reason,data,digest = metadata[observation.line_id]
        case = QualityException.objects.create(observation=observation,codes=codes,reason=reason)
        if data:
            QualityExceptionPhoto.objects.create(exception=case,image_webp=data,sha256=digest)
        record_audit(submission.inspector,"qa.exception.recorded",case,correlation_id=submission.key)


def holding(order):
    """No C decision releases a quality hold; D/E must also enforce this gate."""
    return bool(order.fulfillment_version==1 and (
        order.status in ("QA_PARTIAL","QA_REJECTED","DISPUTED") or
        QualityException.objects.filter(observation__submission__plan__order=order).exists()))


def review_markets(user):
    return grants_for(user,"ADMIN_STAFF").filter(
        market_id__in=qa.ops_markets(user),scope="MARKET",source="APPROVED",
        capabilities__code="QA_READ").filter(capabilities__code=REVIEW).values("market_id")


def visible(user, *, operations=False):
    rows = QualityException.objects.filter(observation__submission__plan__order__fulfillment_version=1)
    if not qa._enabled():
        return rows.none()
    if operations:
        return rows.filter(observation__submission__plan__order__market_id__in=review_markets(user))
    from core_app.policies import qa_region_orders
    return rows.filter(observation__submission__plan__order_id__in=qa_region_orders(user).values("pk")).filter(
        Q(observation__submission__inspector=user)|Q(review__inspector=user))


def _case_lock(actor,case_id,worker_id=None):
    plan_id=QualityException.objects.filter(pk=case_id).values_list("observation__submission__plan_id",flat=True).first()
    if not plan_id:
        raise PermissionDenied("Quality exception unavailable.")
    fresh,order,plan,users=qa._lock(actor,plan_id,worker_id)
    case=QualityException.objects.select_related("observation__line","observation__submission").get(pk=case_id)
    if order.status not in ("QA_PARTIAL","QA_REJECTED","DISPUTED"):
        raise ValidationError("Quality exception requires a retained inspection hold.")
    return fresh,order,plan,case,users


def _notes(notes):
    if not isinstance(notes,str) or not 0<len(notes.strip())<=2000:
        raise ValidationError("Explain the decision in 1–2,000 characters.")
    return notes.strip()


@transaction.atomic
def review(actor,case_id,*,decision,notes,key,worker_id=None):
    key=qa._key(key);notes=_notes(notes)
    if decision not in ("HOLD","REINSPECT") or (decision=="HOLD" and worker_id is not None):
        raise ValidationError("Invalid review decision.")
    if decision=="REINSPECT" and (type(worker_id) is not int or not 0<worker_id<2**63):
        raise ValidationError("Select an independent inspector.")
    fresh,order,plan,case,users=_case_lock(actor,case_id,worker_id)
    original=case.observation.submission.inspector_id
    if fresh.pk==original or not review_markets(fresh).filter(market_id=order.market_id).exists():
        raise PermissionDenied("Independent review unavailable.")
    prior=QualityExceptionReview.objects.filter(key=key).first()
    if prior:
        if (prior.exception_id,prior.reviewer_id,prior.decision,prior.notes,prior.inspector_id)!=(case.pk,fresh.pk,decision,notes,worker_id):
            raise ValidationError("Request key already used.")
        return prior,False
    if hasattr(case,"review"):
        raise ValidationError("Exception already reviewed.")
    if decision=="REINSPECT" and (worker_id in (original,fresh.pk) or not qa.worker_eligible(users.get(worker_id),order)):
        raise ValidationError("Independent inspector unavailable.")
    obj=QualityExceptionReview.objects.create(exception=case,reviewer=fresh,decision=decision,notes=notes,
        inspector_id=worker_id,key=key)
    record_audit(fresh,"qa.exception.reviewed",case,correlation_id=key)
    return obj,True


@transaction.atomic
def reinspect(actor,case_id,*,row,reason,notes,key):
    key=qa._key(key);notes=_notes(notes)
    fresh,order,plan,case,_=_case_lock(actor,case_id)
    review=getattr(case,"review",None)
    if not review or review.decision!="REINSPECT" or review.inspector_id!=fresh.pk or not qa_actor(fresh,order):
        raise PermissionDenied("Independent reinspection unavailable.")
    try:
        p,a,q,c,i,k=qa._measure_row({case.observation.line_id:case.observation.line},row)
    except (ValueError,TypeError,ArithmeticError,KeyError) as exc:
        raise ValidationError("Invalid reinspection measurement.") from exc
    if not reason_valid(reason,a,q,c):
        raise ValidationError("Invalid defect classification.")
    codes=codes_for(p,a,q,i,k)
    payload=qa._hash([p.pk,format(a,".3f"),format(q,".3f"),c,i,k,reason,notes])
    prior=QualityReinspection.objects.filter(key=key).first()
    if prior:
        if prior.review_id!=review.pk or prior.inspector_id!=fresh.pk or prior.payload_hash!=payload:
            raise ValidationError("Request key already used.")
        return prior,False
    if hasattr(review,"reinspection"):
        raise ValidationError("Reinspection already recorded.")
    obj=QualityReinspection.objects.create(review=review,inspector=fresh,observed=a,accepted=q,condition=c,
        identity_ok=i,packaging_ok=k,reason=reason,codes=codes,notes=notes,key=key,payload_hash=payload)
    record_audit(fresh,"qa.exception.reinspected",case,correlation_id=key)
    return obj,True
