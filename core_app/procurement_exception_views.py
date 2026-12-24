"""Scoped discrepancy and nonbinding alternative workspaces."""
from uuid import uuid4
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core_app import procurement, procurement_exceptions as exceptions, procurement_spending as spending
from core_app.catalog_policy import eligible_offers
from core_app.models import ProcurementException, ProcurementCommitment


class ExceptionForm(forms.Form):
    action = forms.ChoiceField(choices=[(x,x) for x in ("report","decide","propose")])
    key = forms.UUIDField()
    kind = forms.ChoiceField(choices=ProcurementException.KINDS, required=False)
    case = forms.IntegerField(min_value=1, max_value=2**63-1, required=False)
    line = forms.IntegerField(min_value=1, max_value=2**63-1, required=False)
    commitment = forms.IntegerField(min_value=1, max_value=2**63-1, required=False)
    observed_quantity = forms.DecimalField(max_digits=13, decimal_places=3, required=False)
    observed_unit = forms.ChoiceField(choices=[(x,x) for x in ("","kg","litre","piece")], required=False)
    observed_amount = forms.DecimalField(max_digits=10, decimal_places=2, required=False)
    outcome = forms.ChoiceField(choices=[(x,x) for x in ("RESUME_ORIGINAL","ESCALATE")], required=False)
    offer = forms.IntegerField(min_value=1, max_value=2**63-1, required=False)
    requested_quantity = forms.DecimalField(max_digits=13, decimal_places=3, required=False)
    expires_at = forms.DateTimeField(required=False)


def _access(request, task_id, operations):
    rows = procurement.visible_tasks(request.user, operations=operations)
    if operations:
        rows = rows.filter(seller_order__order__market_id__in=spending.scoped_markets(request.user, exceptions.EXCEPTION))
    return get_object_or_404(rows, pk=task_id)


def _url(operations):
    return "procurement_exceptions_dispatch" if operations else "procurement_exceptions_worker"


@login_required
@never_cache
@require_GET
def detail(request, task_id, operations=False):
    task = _access(request, task_id, operations)
    assignment = task.assignments.filter(closed_at__isnull=True, status="ACCEPTED").first()
    from core_app.procurement_handoff import PRE, admitted
    open_case = bool(assignment and task.seller_order.stage=="READY" and task.seller_order.order.status in (*PRE,"DISPUTED") and not admitted(task.seller_order.order))
    committed = task.assignments.filter(authorization__commitments__isnull=False).exists()
    is_approver=bool(assignment and task.assignments.filter(pk=assignment.pk,authorization__approved_by=request.user).exists())
    rows = task.exceptions.select_related("line__order_item__product", "decision", "proposal", "assignment").prefetch_related("proposal__responses").order_by("-pk")
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    entries = []
    for case in page:
        can_review = (operations and open_case and case.assignment_id == assignment.pk
            and request.user.pk not in (case.reported_by_id, assignment.worker_id)
            and not is_approver
            and not hasattr(case,"decision"))
        offers = []
        if can_review and not committed and case.kind in exceptions.PROPOSABLE and case.line_id and not hasattr(case,"proposal"):
            item = case.line.order_item
            offers = list(eligible_offers().filter(catalog__isnull=False, seller_id=item.seller_id,
                store_id=item.store_id_snapshot, unit=item.unit_snapshot).exclude(pk=item.product_id)
                .exclude(catalog_id=item.product.catalog_id).order_by("catalog__name","pk")[:30])
        entries.append({"case":case,"can_review":can_review,"can_resume":can_review and not committed and case.kind in exceptions.RESUMABLE and not hasattr(case,"proposal"),"offers":offers,"key":uuid4(),"proposal_key":uuid4()})
    return render(request,"core_app/procurement_exceptions.html",{
        "task":task,"operations":operations,"assignment":assignment,"can_report":open_case,"summary":exceptions.line_summary(task),"entries":entries,
        "page_obj":page,"holding":exceptions.holding(task),"key":uuid4(),"kinds":ProcurementException.KINDS,
        "commitments":ProcurementCommitment.objects.filter(authorization__assignment=assignment).select_related("receipt__review").defer("receipt__image_webp").order_by("pk") if assignment else [],
    })


@login_required
@never_cache
@require_POST
def mutate(request, task_id, operations=False):
    _access(request, task_id, operations)
    form = ExceptionForm(request.POST)
    try:
        if not form.is_valid():
            raise ValidationError("Invalid discrepancy request.")
        d = form.cleaned_data
        if d["action"] == "report":
            exceptions.report(request.user, task_id, kind=d["kind"], key=d["key"], line_id=d["line"],
                commitment_id=d["commitment"], observed_quantity=d["observed_quantity"],
                observed_unit=d["observed_unit"], observed_amount=d["observed_amount"], operations=operations)
        elif not operations:
            raise PermissionDenied("Independent review required.")
        elif d["action"] == "decide":
            exceptions.decide(request.user, task_id, d["case"], outcome=d["outcome"], key=d["key"])
        else:
            exceptions.propose(request.user, task_id, d["case"], offer_id=d["offer"],
                requested_quantity=d["requested_quantity"], expires_at=d["expires_at"], key=d["key"])
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request,"Procurement evidence retained.")
    return redirect(_url(operations), task_id=task_id)


class ResponseForm(forms.Form):
    key = forms.UUIDField()
    response = forms.ChoiceField(choices=[("accept","Accept"),("decline","Decline")])


@login_required
@never_cache
@require_GET
def proposals(request, order_id, party):
    rows = exceptions.party_proposals(request.user, party).filter(case__task__seller_order__order_id=order_id)
    from django.conf import settings
    from core_app.grants import actor_role, shopper_grants, grants_for
    from core_app.models import Order
    if settings.DJANGO_ENV not in ("development","test") or actor_role(request.user)!=party:
        raise PermissionDenied("Proposal unavailable.")
    if party=="BUYER" and shopper_grants(request.user).exists():
        order = get_object_or_404(Order.objects.filter(buyer=request.user, procurement_version=1), pk=order_id)
    elif party=="SELLER" and grants_for(request.user,"SELLER").filter(scope="OWNED").exists():
        order = get_object_or_404(Order.objects.filter(procurement_version=1,seller_orders__seller__user=request.user,seller_orders__seller__active=True),pk=order_id)
    else:
        raise PermissionDenied("Proposal unavailable.")
    from django.db.models import Exists, OuterRef
    rows=rows.annotate(has_commitment=Exists(ProcurementCommitment.objects.filter(authorization__assignment__task_id=OuterRef("case__task_id"))))
    page = Paginator(rows.select_related("case__line__order_item", "case__decision","case__assignment","case__task__seller_order").prefetch_related("responses").order_by("-pk"),20).get_page(request.GET.get("page"))
    from django.utils import timezone
    entries=[]
    for proposal in page:
        response=next((r for r in proposal.responses.all() if r.party==party),None)
        entries.append({"proposal":proposal,"response":response,"key":uuid4(),
            "can_respond":not response and not hasattr(proposal.case,"decision") and proposal.expires_at>timezone.now()
                and not proposal.has_commitment and proposal.case.assignment.closed_at is None
                and proposal.case.assignment.status=="ACCEPTED" and proposal.case.task.seller_order.stage=="READY"
                and order.status in ("CREATED","SELLER_CONFIRMED","DISPUTED")})
    return render(request,"core_app/procurement_proposals.html",{"order":order,"party":party,"entries":entries,"page_obj":page})


@login_required
@never_cache
@require_POST
def respond(request, proposal_id, party):
    proposal=get_object_or_404(exceptions.party_proposals(request.user,party),pk=proposal_id)
    form=ResponseForm(request.POST)
    try:
        if not form.is_valid():
            raise ValidationError("Choose an explicit response.")
        exceptions.respond(request.user,proposal.pk,party=party,accepted=form.cleaned_data["response"]=="accept",key=form.cleaned_data["key"])
    except ValidationError as exc:
        messages.error(request,exc.messages[0])
    else:
        messages.success(request,"Response recorded. No order terms have changed.")
    return redirect("procurement_buyer_proposals" if party=="BUYER" else "procurement_seller_proposals",
        order_id=proposal.case.task.seller_order.order_id)
