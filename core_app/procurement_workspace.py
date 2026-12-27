"""Read-only, scoped operational projections. Never an authorization or custody gate."""
from django.conf import settings
from django.db.models import Case, CharField, Count, Exists, IntegerField, OuterRef, Q, Value, When
from django.utils import timezone
from core_app.models import (ProcurementTask, ProcurementException, ProcurementHandoff,
    ProcurementHandoffAcceptance, ProcurementAuthorization, ProcurementCommitment)

STAGES = {
    "hold": ("Review required", "Resolve the recorded exception before progressing."),
    "seller": ("Seller preparing", "Wait for recorded seller readiness."),
    "unassigned": ("Awaiting assignment", "A scoped dispatcher can assign an eligible worker."),
    "assigned": ("Awaiting acceptance", "The assigned worker must accept the task."),
    "authorization": ("Awaiting authorization", "An independent approver must authorize a ceiling."),
    "authorization_review": ("Authorization review required", "Review expired or revoked authorization with operations; replacement is not available."),
    "receipts": ("Receipt evidence due", "Record an authorized commitment or independently review outstanding evidence."),
    "collection": ("Collection verification", "Check the original quantities and retained receipt evidence."),
    "receiving": ("Awaiting independent receipt", "A separate authorized receiver must confirm the exact quantities."),
    "received": ("Custody accepted", "All seller groups must be accepted before QA admission."),
    "closed": ("Order cancelled", "No further collection action is available."),
}
BUCKETS = (
    ("attention", "Needs attention", ("hold", "receipts", "authorization_review")),
    ("waiting", "Waiting", ("seller", "unassigned", "assigned", "authorization")),
    ("active", "Collection & handoff", ("collection", "receiving")),
    ("received", "Custody accepted", ("received",)),
)


def project(rows):
    """One SQL projection on caller-scoped rows, no private amounts or receipt bytes."""
    assignment_auth = ProcurementAuthorization.objects.filter(assignment__task_id=OuterRef("pk"),
        assignment__closed_at__isnull=True)
    current_auth = assignment_auth.filter(revocation__isnull=True)
    commitments = ProcurementCommitment.objects.filter(authorization__assignment__task_id=OuterRef("pk"),
        authorization__assignment__closed_at__isnull=True)
    rows = rows.annotate(
        has_hold=Exists(ProcurementException.objects.filter(task_id=OuterRef("pk")).filter(
            Q(decision__isnull=True)|Q(decision__outcome="ESCALATE"))),
        has_offer=Exists(ProcurementHandoff.objects.filter(task_id=OuterRef("pk"))),
        has_acceptance=Exists(ProcurementHandoffAcceptance.objects.filter(handoff__task_id=OuterRef("pk"))),
        has_authorization=Exists(assignment_auth),
        has_unrevoked_authorization=Exists(current_auth),
        has_live_authorization=Exists(current_auth.filter(expires_at__gt=timezone.now())),
        has_commitments=Exists(commitments),
        has_outstanding=Exists(commitments.filter(Q(receipt__isnull=True)|Q(receipt__review__isnull=True)|
            Q(receipt__review__decision="REJECTED"))),
        has_rejection=Exists(commitments.filter(receipt__review__decision="REJECTED")),
    ).annotate(work_stage=Case(
        When(seller_order__order__status="CANCELLED",then=Value("closed")),
        When(Q(has_hold=True)|Q(has_rejection=True)|Q(seller_order__order__status="DISPUTED"),then=Value("hold")),
        When(has_acceptance=True,then=Value("received")),
        When(has_offer=True,then=Value("receiving")),
        When(~Q(seller_order__stage="READY"),then=Value("seller")),
        When(status="PENDING",then=Value("unassigned")),
        When(status="ASSIGNED",then=Value("assigned")),
        When(has_outstanding=True,then=Value("receipts")),
        When(has_authorization=False,then=Value("authorization")),
        When(Q(has_unrevoked_authorization=False)|Q(has_live_authorization=False,has_commitments=False),then=Value("authorization_review")),
        When(has_commitments=False,then=Value("receipts")),
        default=Value("collection"),output_field=CharField()))
    return rows


def queue_data(rows, *, selected, search, market):
    """Bounded search and filter inputs; summary counts always from the same scoped market."""
    rows = project(rows)
    if market:
        rows=rows.filter(seller_order__order__market_id=market)
    if search:
        match=Q(seller_order__order__market__name__icontains=search)
        if search.isascii() and search.isdecimal() and len(search)<=18:
            match |= Q(pk=int(search)) | Q(seller_order__order_id=int(search))
        rows=rows.filter(match)
    counts={r["work_stage"]:r["count"] for r in rows.order_by().values("work_stage").annotate(count=Count("pk",distinct=True))}
    metrics=[dict(key=key,label=label,count=sum(counts.get(s,0) for s in stages)) for key,label,stages in BUCKETS]
    if selected!="all":
        stages=next((stages for key,_,stages in BUCKETS if key==selected),("closed",))
        rows=rows.filter(work_stage__in=stages)
    rows=rows.annotate(priority=Case(When(work_stage__in=("hold","authorization_review"),then=Value(0)),
        When(work_stage__in=("receipts","receiving","assigned","unassigned"),then=Value(1)),
        When(work_stage__in=("collection","authorization","seller"),then=Value(2)),
        default=Value(3),output_field=IntegerField()))
    return rows.order_by("priority","-pk"), metrics, sum(counts.values())


def party_progress(order, *, seller_id=None):
    """Customer-safe status of observed group custody; never operational staff/cost details.
    Call only after the existing buyer/seller order authorization, seller id is mandatory for seller.
    """
    if settings.DJANGO_ENV not in ("development","test") or order.procurement_version!=1:
        return None
    groups=order.seller_orders.all()
    tasks=ProcurementTask.objects.filter(seller_order__order=order)
    if seller_id is not None:
        groups=groups.filter(seller_id=seller_id)
        tasks=tasks.filter(seller_order__seller_id=seller_id)
    group_ids=list(groups.order_by("pk").values_list("pk",flat=True))
    states={r["seller_order_id"]:r for r in project(tasks).values("seller_order_id","work_stage","has_acceptance")}
    entries=[]
    for pk in group_ids:
        row=states.get(pk)
        stage=row["work_stage"] if row else "unknown"
        if order.status=="CANCELLED":
            stage="closed"
        label=("Operations review" if stage in ("hold","authorization_review") else "Custody recorded" if stage=="received"
               else "Awaiting collection" if stage in ("seller","unassigned","assigned")
               else "Collection in progress" if stage in ("authorization","receipts","collection","receiving")
               else "Cancelled" if stage=="closed" else "Status unavailable")
        entries.append(dict(group_id=pk,label=label,accepted=bool(row and row["has_acceptance"])))
    return dict(entries=entries,total=len(entries),accepted=sum(e["accepted"] for e in entries),
                cancelled=order.status=="CANCELLED")
