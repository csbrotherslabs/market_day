"""MD6.B synthetic inspection plan, assignment and immutable observed measurements."""
import hashlib
import json
from decimal import Decimal
from uuid import UUID
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from core_app.auth_security import email_verified
from core_app.grants import actor_role, grants_for
from core_app.staff_mfa import mfa_satisfied, usable_factor
from core_app.procurement_handoff import admitted, order_ready, qa_actor
from core_app.measurements import quantity, measurement
from core_app.models import (Order, InspectionPlan, InspectionPlanLine, InspectionAssignmentEvent,
    InspectionSubmission, InspectionObservation, QAReport, OrderItem, StaffMFA)
from core_app.order_tracking import set_order_status
from core_app.services import record_audit


def _enabled():
    return settings.DJANGO_ENV in ("development","test")


def _require():
    if not _enabled():
        raise PermissionDenied("Versioned inspection is disabled.")


def _key(raw):
    try:
        return UUID(str(raw))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError("Invalid request key.") from exc


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",",":")).encode()).hexdigest()


def criteria_for(code, unit):
    """Synthetic criteria only; no food safety, shelf-life or grading claims."""
    measurement(unit)
    return {"catalog_code":code,"identity":"Match original catalog identity",
            "quantity":{"kg":"Measure weight in kg","litre":"Measure volume in litre","piece":"Count whole pieces"}[unit],
            "condition":"Record acceptable, partial, missing or unacceptable condition",
            "packaging":"Check observed packaging integrity or absence of damage"}


def materialize(order):
    _require()
    if order.fulfillment_version!=1 or order.procurement_version!=1 or order.status!="CREATED":
        raise ValidationError("Only new synthetic orders may receive an inspection plan.")
    snapshot={r["offer_id"]:r for r in order.checkout_quote.snapshot["lines"]}
    items=list(order.items.all())
    if not 0<len(items)<=100:
        raise ValidationError("Inspection plan requires one to 100 original lines.")
    plan=InspectionPlan.objects.create(order=order)
    records=[]
    for item in items:
        row=snapshot[item.product_id]
        code=row["catalog_code"]
        if not code or row["unit"]!=item.unit_snapshot:
            raise ValidationError("Original catalog and measurement are required.")
        criteria=criteria_for(code,item.unit_snapshot)
        records.append(InspectionPlanLine(plan=plan,order_item=item,catalog_code=code,unit=item.unit_snapshot,
            requested=item.qty_requested,criteria=criteria,policy_hash=_hash(criteria)))
    InspectionPlanLine.objects.bulk_create(records)
    return plan


def ops_markets(user, *, write=False):
    g=grants_for(user,"ADMIN_STAFF").none()
    if _enabled() and actor_role(user)=="ADMIN_STAFF" and email_verified(user) and mfa_satisfied(user):
        g=grants_for(user,"ADMIN_STAFF").filter(scope="MARKET",source="APPROVED",market__active=True,capabilities__code="QA_READ")
        if write:
            g=g.filter(capabilities__code="QA_ASSIGN")
    return g.values("market_id")


def worker_eligible(user,order):
    return bool(user and user.is_active and email_verified(user)
        and grants_for(user,"QA").filter(scope="MARKET",source="APPROVED",market=order.market,market__active=True,user__qaprofile__active=True).exists()
        and usable_factor(StaffMFA.objects.filter(user=user,enabled_at__isnull=False).values_list("secret",flat=True).first())
        and not order.seller_orders.filter(procurement_task__handoff__giver=user).exists()
        and not order.seller_orders.filter(procurement_task__handoff__acceptance__receiver=user).exists())


def annotated(rows):
    last=InspectionAssignmentEvent.objects.filter(plan_id=OuterRef("pk")).order_by("-revision")
    return rows.annotate(latest_action=Subquery(last.values("action")[:1]),latest_worker=Subquery(last.values("worker_id")[:1]))


def visible_plans(user, *, operations=False):
    rows=InspectionPlan.objects.filter(order__fulfillment_version=1)
    if not _enabled():
        return rows.none()
    if operations:
        return annotated(rows.filter(order__market_id__in=ops_markets(user)).exclude(order__status__in=("CREATED","SELLER_CONFIRMED","CANCELLED")))
    from core_app.policies import qa_region_orders
    return annotated(rows.filter(order_id__in=qa_region_orders(user).values("pk"))).filter(
        latest_worker=user.pk,latest_action__in=("ASSIGN","ACCEPT"))


def _lock(actor,plan_id,worker_id=None):
    _require()
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Inspection unavailable.")
    hint=InspectionPlan.objects.filter(pk=plan_id).values_list("order_id",flat=True).first()
    if not hint:
        raise PermissionDenied("Inspection unavailable.")
    users={u.pk:u for u in User.objects.select_for_update().filter(pk__in={actor.pk,worker_id}-{None}).order_by("pk")}
    fresh=users.get(actor.pk)
    if not fresh or not fresh.is_active:
        raise PermissionDenied("Inspection unavailable.")
    fresh._staff_mfa=getattr(actor,"_staff_mfa",None)
    fresh._workspace_context=getattr(actor,"_workspace_context",None)
    order=Order.objects.select_for_update().get(pk=hint)
    plan=InspectionPlan.objects.select_for_update().get(pk=plan_id,order=order)
    if order.fulfillment_version!=1 or not admitted(order) or not order_ready(order):
        raise ValidationError("Verified intake required.")
    return fresh,order,plan,users


@transaction.atomic
def command(actor,plan_id,action,*,revision,key,worker_id=None):
    if action not in ("ASSIGN","ACCEPT","WITHDRAW") or type(revision) is not int or revision<0:
        raise ValidationError("Invalid inspection command.")
    if action=="ASSIGN":
        if type(worker_id) is not int or worker_id<=0 or worker_id>=2**63 or worker_id==actor.pk:
            raise ValidationError("Select a different eligible inspector.")
    elif worker_id is not None:
        raise ValidationError("Unexpected inspector.")
    key=_key(key)
    fresh,order,plan,users=_lock(actor,plan_id,worker_id)
    operations=action!="ACCEPT"
    if operations:
        if not ops_markets(fresh,write=True).filter(market_id=order.market_id).exists():
            raise PermissionDenied("Inspection unavailable.")
    elif not qa_actor(fresh,order):
        raise PermissionDenied("Inspection unavailable.")
    prior=InspectionAssignmentEvent.objects.filter(key=key).first()
    if prior:
        if prior.plan_id!=plan.pk or prior.actor_id!=fresh.pk or prior.action!=action or prior.revision!=revision+1 or (action=="ASSIGN" and prior.worker_id!=worker_id):
            raise ValidationError("Request key already used.")
        return prior,False
    last=plan.events.order_by("-revision").first()
    if revision!=(last.revision if last else 0) or order.status!="QA_PENDING" or hasattr(plan,"submission"):
        raise ValidationError("Inspection changed. Refresh before acting.")
    if action=="ASSIGN":
        if (last and last.action!="WITHDRAW") or not worker_eligible(users.get(worker_id),order):
            raise ValidationError("Inspector unavailable or assignment already active.")
    elif action=="ACCEPT":
        if not last or last.action!="ASSIGN" or last.worker_id!=fresh.pk:
            raise PermissionDenied("Inspection unavailable.")
        worker_id=fresh.pk
    else:
        if not last or last.action not in ("ASSIGN","ACCEPT"):
            raise ValidationError("No active assignment.")
        worker_id=last.worker_id
    event=InspectionAssignmentEvent.objects.create(plan=plan,actor=fresh,worker_id=worker_id,revision=revision+1,action=action,key=key)
    record_audit(fresh,"qa.inspection."+action.lower(),plan,correlation_id=key)
    from core_app.communications.notifications import capture_inspection
    capture_inspection(event)
    return event,True


def _measure_row(lines, raw):
    pk,unit,observed,accepted,condition,identity_ok,packaging_ok=raw
    if type(pk) is not int or pk not in lines:
        raise ValueError()
    line=lines[pk]
    if unit!=line.unit or line.criteria!=criteria_for(line.catalog_code,line.unit) or line.policy_hash!=_hash(line.criteria):
        raise ValueError()
    if type(identity_ok) is not bool or type(packaging_ok) is not bool:
        raise ValueError()
    actual=quantity(observed,measurement(unit),inventory=True)
    approved=quantity(accepted,measurement(unit),inventory=True)
    if approved>actual or approved>line.requested:
        raise ValueError()
    expected=("MISSING" if actual==0 else "FAIL" if approved==0 else
              "PASS" if approved==actual==line.requested else "PARTIAL")
    if condition!=expected or (approved>0 and not (identity_ok and packaging_ok)):
        raise ValueError()
    return line,actual,approved,condition,identity_ok,packaging_ok


def _observations(plan, rows):
    if not isinstance(rows,list) or not 0<len(rows)<=100:
        raise ValidationError("Measure every original inspection line.")
    lines={p.pk:p for p in plan.lines.select_related("order_item")}
    seen=set()
    result=[]
    for raw in rows:
        try:
            measured=_measure_row(lines,raw)
            pk=measured[0].pk
            if pk in seen:
                raise ValueError()
        except (ValueError,TypeError,ArithmeticError,KeyError) as exc:
            raise ValidationError("Invalid measurement, checklist condition or original identity.") from exc
        seen.add(pk)
        result.append(measured)
    if seen!=set(lines):
        raise ValidationError("All original lines are required.")
    return sorted(result,key=lambda v:v[0].pk)


@transaction.atomic
def submit(actor,plan_id,*,revision,key,rows,notes="",reasons=None,photos=None):
    key=_key(key)
    fresh,order,plan,_=_lock(actor,plan_id)
    if not qa_actor(fresh,order):
        raise PermissionDenied("Inspection unavailable.")
    last=plan.events.order_by("-revision").first()
    if not last or last.action!="ACCEPT" or last.worker_id!=fresh.pk:
        raise PermissionDenied("Inspection unavailable.")
    if type(revision) is not int or revision!=last.revision:
        raise ValidationError("Assignment changed. Refresh before inspecting.")
    if not isinstance(notes,str) or len(notes.strip())>2000:
        raise ValidationError("Use at most 2,000 characters.")
    notes=notes.strip()
    measured=_observations(plan,rows)
    result=("APPROVED" if all(v[3]=="PASS" for v in measured) else "REJECTED" if all(v[2]==0 for v in measured) else "PARTIAL")
    if result!="APPROVED" and not notes:
        raise ValidationError("Explain unacceptable or missing quantities.")
    from core_app import quality_exceptions as exceptions
    meta=exceptions.metadata(measured,reasons,photos)
    old_payload=_hash([revision,notes,[(p.pk,format(a,".3f"),format(q,".3f"),c,i,k) for p,a,q,c,i,k in measured]])
    payload=(_hash([old_payload,[(pk,codes,reason,digest) for pk,(codes,reason,_,digest) in sorted(meta.items())]])
             if meta else old_payload)
    prior=InspectionSubmission.objects.filter(key=key).first()
    if prior:
        if prior.plan_id!=plan.pk or prior.inspector_id!=fresh.pk or (prior.payload_hash!=payload and not (prior.payload_hash==old_payload and not reasons and not photos and not prior.observations.filter(quality_exception__isnull=False).exists())):
            raise ValidationError("Request key already used.")
        return prior,False
    if order.status!="QA_PENDING" or hasattr(plan,"submission") or QAReport.objects.filter(order=order).exists():
        raise ValidationError("Inspection already ended.")
    submitted=InspectionSubmission.objects.create(plan=plan,assignment=last,inspector=fresh,result=result,notes=notes,key=key,payload_hash=payload)
    InspectionObservation.objects.bulk_create([InspectionObservation(submission=submitted,line=p,observed=a,accepted=q,
        condition=c,identity_ok=i,packaging_ok=k) for p,a,q,c,i,k in measured])
    exceptions.retain(submitted,meta)
    items=[]
    for p,_,q,c,_,_ in measured:
        item=p.order_item
        item.qty_approved=q
        item.qa_condition=c
        items.append(item)
    OrderItem.objects.bulk_update(items,["qty_approved","qa_condition"])
    QAReport.objects.create(order=order,qa_user=fresh,result=result,notes=notes)
    set_order_status(order,"QA_"+result,action="QA_INSPECT",actor=fresh)
    record_audit(fresh,"qa.inspection.submitted",plan,correlation_id=key)
    return submitted,True
