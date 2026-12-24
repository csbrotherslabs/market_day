"""Private synthetic procurement evidence workspace; no payment or public media."""
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.core.paginator import Paginator
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core_app import procurement, procurement_spending as spending
from core_app.models import ProcurementTask, ProcurementAuthorization, ProcurementReceipt


class ActionForm(forms.Form):
    action = forms.ChoiceField(choices=[(x,x) for x in ("authorize","revoke","commit","receipt","review")])
    key = forms.UUIDField()
    revision = forms.IntegerField(min_value=0, max_value=2**63-2, required=False)
    ceiling = forms.DecimalField(max_digits=10, decimal_places=2, required=False)
    expires_at = forms.DateTimeField(required=False)
    target = forms.IntegerField(min_value=1, max_value=2**63-1, required=False)
    amount = forms.DecimalField(max_digits=10, decimal_places=2, required=False)
    reference = forms.CharField(max_length=80, required=False)
    photo = forms.FileField(required=False)
    decision = forms.ChoiceField(choices=[("VERIFIED","Verified"),("REJECTED","Rejected")], required=False)
    reason = forms.ChoiceField(choices=[(x,x) for x in ("MATCHED","UNREADABLE","MISMATCH","DUPLICATE","OTHER")], required=False)


def access(request, task_id, operations):
    if operations:
        auth_markets = spending.scoped_markets(request.user, spending.AUTHORIZE)
        verify_markets = spending.scoped_markets(request.user, spending.VERIFY)
        task = get_object_or_404(procurement.visible_tasks(request.user, operations=True).filter(
            seller_order__order__market_id__in=auth_markets.union(verify_markets)), pk=task_id)
        market = task.seller_order.order.market_id
        return task, auth_markets.filter(market_id=market).exists(), verify_markets.filter(market_id=market).exists()
    task = get_object_or_404(procurement.visible_tasks(request.user), pk=task_id)
    return task, False, False


def _url(operations):
    return "procurement_spending_dispatch" if operations else "procurement_spending_worker"


@login_required
@never_cache
@require_GET
def detail(request, task_id, operations=False):
    task, can_authorize, can_verify = access(request, task_id, operations)
    assignment = task.assignments.filter(closed_at__isnull=True, status="ACCEPTED").first()
    auth = ProcurementAuthorization.objects.filter(assignment=assignment).select_related("revocation").first() if assignment else None
    from core_app.procurement_exceptions import holding
    from core_app.procurement_handoff import PRE, submitted
    hold=holding(task)
    frozen=submitted(task)
    order=task.seller_order.order
    active=task.status=="ACCEPTED" and assignment is not None and task.seller_order.stage=="READY"
    evidence_open=active and order.status in (*PRE,"DISPUTED") and not frozen
    new_open=active and order.status in PRE and not frozen and not hold
    independent=bool(assignment and request.user.pk!=assignment.worker_id)
    summary=spending.budget(auth) if auth else None
    auth_expired=bool(auth and auth.expires_at<=timezone.now())
    revoked=bool(auth and hasattr(auth,"revocation"))
    commitments=[]
    page=None
    total=0
    rejected=False
    if auth:
        rows=auth.commitments.select_related("receipt__review").defer("receipt__image_webp").order_by("-pk")
        page=Paginator(rows,8).get_page(request.GET.get("page"))
        total=page.paginator.count
        rejected=auth.commitments.filter(receipt__review__decision="REJECTED").exists()
        for c in page:
            receipt=getattr(c,"receipt",None)
            duplicate_reference=bool(receipt and can_verify and ProcurementReceipt.objects.filter(
                task__seller_order__seller_id=task.seller_order.seller_id,
                task__seller_order__order__market_id=order.market_id,reference=receipt.reference).exclude(task=task).exists())
            commitments.append({"row":c,"receipt":receipt,"duplicate_reference":duplicate_reference,"key":uuid4(),
                "lines":list(receipt.lines.select_related("planned_line__order_item")) if receipt and (can_verify or not operations) else [],
                "can_review":evidence_open and independent and can_verify and receipt and not hasattr(receipt,"review")
                    and request.user.pk not in (auth.approved_by_id,receipt.submitted_by_id),
                "can_record":evidence_open and not operations and c.worker_id==request.user.pk and not receipt})
    return render(request,"core_app/procurement_spending.html",{
        "exception_hold":hold,"frozen":frozen,"task":task,"operations":operations,"assignment":assignment,
        "auth":auth,"summary":summary,"commitments":commitments,"commitment_page":page,"commitment_count":total,
        "can_authorize":new_open and independent and can_authorize and not auth,"can_verify":can_verify,
        "can_revoke":evidence_open and independent and can_authorize and auth and not revoked and not total,
        "can_commit":new_open and not operations and auth and not revoked and not auth_expired and not rejected
            and total<100 and summary["remaining"]>0,
        "auth_expired":auth_expired,"revoked":revoked,"rejected":rejected,
        "lines":task.lines.select_related("order_item").order_by("pk"),"key":uuid4(),"revoke_key":uuid4(),"active":active,
    })



@login_required
@never_cache
@require_POST
def mutate(request, task_id, operations=False):
    task, can_authorize, can_verify = access(request, task_id, operations)
    form = ActionForm(request.POST, request.FILES)
    try:
        if not form.is_valid():
            raise ValidationError("Invalid spending request. Check the fields and retry.")
        d = form.cleaned_data
        action = d["action"]
        if action in ("authorize", "revoke") and not can_authorize or action == "review" and not can_verify or action in ("commit","receipt") and operations:
            raise PermissionDenied("Procurement action unavailable.")
        if action == "authorize":
            spending.authorize(request.user, task_id, ceiling=d["ceiling"], expires_at=d["expires_at"], revision=d["revision"], key=d["key"])
        elif action == "revoke":
            spending.revoke(request.user, task_id, d["target"], key=d["key"])
        elif action == "commit":
            spending.commit(request.user, task_id, d["target"], amount=d["amount"], key=d["key"])
        elif action == "receipt":
            lines = []
            for line in task.lines.select_related("order_item"):
                qty = request.POST.get(f"qty_{line.pk}", "").strip()
                price = request.POST.get(f"price_{line.pk}", "").strip()
                if qty or price:
                    lines.append((line.pk, line.order_item.unit_snapshot, qty, price))
            spending.submit_receipt(request.user, task_id, d["target"], reference=d["reference"], amount=d["amount"],
                lines=lines, upload=d["photo"], key=d["key"])
        else:
            spending.review_receipt(request.user, task_id, d["target"], decision=d["decision"], reason=d["reason"], key=d["key"])
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, "Synthetic procurement evidence recorded.")
    return redirect(_url(operations), task_id=task_id)


@login_required
@never_cache
@require_GET
def photo(request, task_id, receipt_id, operations=False):
    task, _, can_verify = access(request, task_id, operations)
    if operations and not can_verify:
        raise PermissionDenied("Receipt evidence unavailable.")
    rows = ProcurementReceipt.objects.filter(task=task)
    if not operations:
        rows = rows.filter(submitted_by=request.user, commitment__authorization__assignment__closed_at__isnull=True)
    receipt = get_object_or_404(rows, pk=receipt_id)
    response = HttpResponse(bytes(receipt.image_webp), content_type="image/webp")
    response["Content-Disposition"] = 'inline; filename="receipt.webp"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
