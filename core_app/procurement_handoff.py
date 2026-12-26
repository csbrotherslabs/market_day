"""MD5.E exact original-plan synthetic custody and QA admission. No funds or physical fulfillment claims."""
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Exists, OuterRef
from core_app import procurement, procurement_spending as spending, procurement_exceptions as exceptions
from core_app.auth_security import email_verified
from core_app.grants import actor_role, grants_for
from core_app.measurements import quantity, measurement
from core_app.models import (Order, SellerOrder, ProcurementTask, ProcurementHandoff, ProcurementHandoffLine,
    ProcurementHandoffAcceptance, ProcurementAuthorization, ProcurementReceiptReview, OrderLifecycleEvent)
from core_app.services import record_audit
from core_app.staff_mfa import mfa_satisfied

RECEIVE = "PROCUREMENT_RECEIVE"
ADMIT = "PROCUREMENT_HANDOFF"
PRE = ("CREATED", "SELLER_CONFIRMED")
AFTER = ("QA_PENDING", "QA_APPROVED", "QA_PARTIAL", "QA_REJECTED", "DRIVER_PENDING_ASSIGNMENT",
    "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED")


def submitted(task):
    return ProcurementHandoff.objects.filter(task_id=getattr(task,"pk",task)).exists()


def admitted(order):
    return OrderLifecycleEvent.objects.filter(order_id=getattr(order,"pk",order), action=ADMIT,
        from_status="SELLER_CONFIRMED", to_status="QA_PENDING").exists()


def purchase_ready(task, assignment):
    if task.status != "ACCEPTED" or assignment.task_id != task.pk or assignment.status != "ACCEPTED" or assignment.closed_at or exceptions.holding(task):
        return False
    auth = ProcurementAuthorization.objects.filter(assignment=assignment, revocation__isnull=True).first()
    if not auth:
        return False
    commitments = list(auth.commitments.select_related("receipt__review").defer("receipt__image_webp"))
    if not commitments or any(not getattr(c,"receipt",None) or
        getattr(getattr(c.receipt,"review",None),"decision",None)!="VERIFIED" or c.receipt.amount>c.amount for c in commitments):
        return False
    if spending.budget(auth)["used"] > auth.ceiling:
        return False
    lines = exceptions.line_summary(task)
    expected = set(task.seller_order.items.values_list("pk",flat=True))
    return bool(lines and {r["line"].order_item_id for r in lines}==expected and all(
        r["planned"]>0 and r["verified"]==r["observed"]==r["planned"] for r in lines))


def handoff_ready(task):
    h = ProcurementHandoff.objects.filter(task=task).select_related("assignment","acceptance").first()
    if not h or not getattr(h,"acceptance",None) or h.giver_id != h.assignment.worker_id or h.giver_id == h.acceptance.receiver_id:
        return False
    if not purchase_ready(task,h.assignment):
        return False
    expected = {l.pk:(l.order_item.qty_requested,l.order_item.unit_snapshot) for l in task.lines.select_related("order_item")}
    actual = {l.planned_line_id:(l.quantity,l.unit) for l in h.lines.all()}
    return h.line_count==len(expected)==len(actual) and expected==actual


def order_ready(order):
    from core_app.seller_orders import groups_consistent
    groups = list(order.seller_orders.all())
    tasks = list(ProcurementTask.objects.filter(seller_order__order=order).select_related("seller_order"))
    return (order.procurement_version==1 and bool(groups) and all(g.stage=="READY" for g in groups)
        and groups_consistent(order,groups,list(order.items.all()))
        and {t.seller_order_id for t in tasks}=={g.pk for g in groups}
        and all(handoff_ready(t) for t in tasks))


def qa_actor(user, order):
    return (settings.DJANGO_ENV in ("development","test") and user is not None and actor_role(user)=="QA"
        and email_verified(user) and mfa_satisfied(user) and grants_for(user,"QA").filter(
            scope="MARKET",source="APPROVED",market_id=order.market_id,market__active=True,user__qaprofile__active=True).exists()
        and not ProcurementHandoff.objects.filter(task__seller_order__order=order).filter(
            Q(giver=user)|Q(acceptance__receiver=user)).exists())


def qa_scope(user, rows):
    """Legacy behavior remains intact; v1 requires explicitly approved market and admission."""
    if settings.DJANGO_ENV not in ("development","test") or not email_verified(user) or not mfa_satisfied(user):
        return rows.filter(procurement_version=0)
    markets=grants_for(user,"QA").filter(scope="MARKET",source="APPROVED",market__active=True,user__qaprofile__active=True).values("market_id")
    excluded=ProcurementHandoff.objects.filter(task__seller_order__order_id=OuterRef("pk")).filter(Q(giver_id=user.pk)|Q(acceptance__receiver_id=user.pk))
    groups=SellerOrder.objects.filter(order_id=OuterRef("pk"))
    # SQL projection for lists; full exact reconciliation is rechecked in the mutation service.
    return rows.filter(Q(procurement_version=0)|(
        Q(procurement_version=1,market_id__in=markets)&Q(Exists(OrderLifecycleEvent.objects.filter(order_id=OuterRef("pk"),action=ADMIT)))&
        Q(Exists(groups))&~Q(Exists(groups.filter(Q(procurement_task__isnull=True)|Q(procurement_task__handoff__acceptance__isnull=True))))&~Q(Exists(excluded))))


def no_spend_cancellation(order):
    tasks = ProcurementTask.objects.filter(seller_order__order=order)
    groups=list(order.seller_orders.all())
    if not groups or set(tasks.values_list("seller_order_id",flat=True))!={g.pk for g in groups}:
        return False
    return not (tasks.filter(assignments__closed_at__isnull=True, assignments__isnull=False).exists()
        or tasks.filter(assignments__authorization__commitments__isnull=False).exists()
        or tasks.filter(assignments__authorization__isnull=False,assignments__authorization__revocation__isnull=True).exists()
        or tasks.filter(handoff__isnull=False).exists()
        or any(exceptions.holding(t) for t in tasks)
        or admitted(order))


def cancellation_actor(actor,order):
    if not actor or settings.DJANGO_ENV not in ("development","test"):
        return False
    return spending.scoped_markets(actor,"ORDER_CANCEL").filter(market_id=order.market_id).exists() and grants_for(actor,"ADMIN_STAFF").filter(
        scope="MARKET",source="APPROVED",market_id=order.market_id,capabilities__code="ORDER_READ").filter(
        capabilities__code="ORDER_CANCEL").filter(capabilities__code="PROCUREMENT_READ").exists()


def _measure(task, values):
    if not isinstance(values,list) or not 0<len(values)<=100:
        raise ValidationError("Record every original line quantity.")
    planned = {l.pk:(l.order_item.qty_requested,l.order_item.unit_snapshot) for l in task.lines.select_related("order_item")}
    actual={}
    for line_id,unit,raw in values:
        try:
            value=quantity(raw,measurement(unit),inventory=True)
        except (TypeError,ValueError,ArithmeticError) as err:
            raise ValidationError("Invalid handoff measurement.") from err
        if type(line_id) is not int or line_id in actual or planned.get(line_id)!=(value,unit) or value<=0:
            raise ValidationError("Every handoff quantity and unit must match original plan exactly.")
        actual[line_id]=(value,unit)
    if actual!=planned:
        raise ValidationError("Every original line must be observed.")
    return actual


def _match(handoff, values):
    return handoff.line_count==len(values) and values=={l.planned_line_id:(l.quantity,l.unit) for l in handoff.lines.all()}


@transaction.atomic
def submit(actor,task_id,*,values,key):
    key=spending._key(key)
    fresh,task,assignment=spending._locked(actor,task_id,allow_advanced=True)
    actual=_measure(task,values)
    fields=dict(task_id=task.pk,assignment_id=assignment.pk,giver_id=fresh.pk,line_count=len(actual))
    prior=spending._existing(ProcurementHandoff,key,fields)
    if prior:
        if not _match(prior,actual):
            raise ValidationError("Request key already used.")
        return prior,False
    if task.seller_order.order.status not in PRE or submitted(task) or not purchase_ready(task,assignment):
        raise ValidationError("Full verified original quantities and no unresolved exceptions are required.")
    h=spending._create(ProcurementHandoff,key=key,**fields)
    ProcurementHandoffLine.objects.bulk_create([ProcurementHandoffLine(handoff=h,planned_line_id=pk,quantity=qty,unit=unit)
        for pk,(qty,unit) in actual.items()])
    record_audit(fresh,"procurement.handoff_submit",task,reason="synthetic exact original custody offer",correlation_id=key)
    return h,True


def independent_receiver(fresh,assignment):
    return not ProcurementAuthorization.objects.filter(assignment=assignment,approved_by=fresh).exists() and not ProcurementReceiptReview.objects.filter(
        receipt__commitment__authorization__assignment=assignment,reviewer=fresh).exists()


@transaction.atomic
def accept(actor,task_id,*,values,key):
    key=spending._key(key)
    fresh,task,assignment=spending._locked(actor,task_id,RECEIVE,allow_advanced=True)
    h=ProcurementHandoff.objects.filter(task=task,assignment=assignment).first()
    if not h or not independent_receiver(fresh,assignment):
        raise PermissionDenied("Independent receiver required.")
    actual=_measure(task,values)
    if not _match(h,actual):
        raise ValidationError("Received quantities do not match the retained custody offer.")
    fields=dict(handoff_id=h.pk,receiver_id=fresh.pk)
    prior=spending._existing(ProcurementHandoffAcceptance,key,fields)
    if prior:
        return prior,False
    order=task.seller_order.order
    if order.status not in PRE or hasattr(h,"acceptance") or not purchase_ready(task,assignment):
        raise ValidationError("Handoff unavailable or unresolved discrepancy.")
    acceptance=spending._create(ProcurementHandoffAcceptance,key=key,**fields)
    record_audit(fresh,"procurement.handoff_accept",task,reason="synthetic independent receipt",correlation_id=key)
    if order.status=="SELLER_CONFIRMED" and order_ready(order):
        from core_app.order_tracking import set_order_status
        set_order_status(order,"QA_PENDING",action=ADMIT,actor=fresh)
        record_audit(fresh,"procurement.qa_admit",order,reason="all seller handoffs verified",correlation_id=key)
    return acceptance,True
