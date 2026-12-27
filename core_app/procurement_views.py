"""Scoped collection and operations command center; mutations remain in procurement services."""
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core_app import procurement
from core_app.grants import actor_role, grants_for
from core_app.models import ProcurementAssignment, ProcurementEvent, ProcurementTask, Market, ProcurementAuthorization
from core_app import procurement_workspace as workspace


class CommandForm(forms.Form):
    action = forms.ChoiceField(choices=ProcurementEvent.ACTIONS)
    revision = forms.IntegerField(min_value=0, max_value=2**63-2)
    key = forms.UUIDField()
    worker = forms.IntegerField(min_value=1, max_value=2**31-1, required=False)
    reason = forms.ChoiceField(choices=[("", "—")] + [(x, x.title()) for x in procurement.REASONS], required=False)


def _access(request, operations):
    procurement._development_only()
    role = "ADMIN_STAFF" if operations else "ERRAND"
    if actor_role(request.user) != role:
        raise PermissionDenied("Procurement workspace not permitted.")
    markets = procurement.dispatcher_markets(request.user) if operations else procurement.worker_markets(request.user)
    if not markets.exists():
        if grants_for(request.user, role).filter(scope="MARKET", source="APPROVED").exists() and not procurement.mfa_satisfied(request.user):
            return redirect("staff_mfa")
        raise PermissionDenied("Procurement workspace not permitted.")


@login_required
@never_cache
@require_GET
def queue(request, operations=False):
    denied = _access(request, operations)
    if denied:
        return denied
    scoped = procurement.visible_tasks(request.user, operations=operations)
    selected = request.GET.get("stage","all")
    if selected not in ("all","closed",*(key for key,_,_ in workspace.BUCKETS)):
        selected="all"
    search=request.GET.get("q","").strip()[:100]
    markets=Market.objects.filter(pk__in=scoped.order_by().values("seller_order__order__market_id")).order_by("name","pk")
    market=request.GET.get("market","")
    if not (market.isascii() and market.isdecimal() and len(market)<=18):
        market=""
    rows,metrics,total=workspace.queue_data(scoped,selected=selected,search=search,market=int(market) if market else None)
    page=Paginator(rows.values("pk","status","work_stage","seller_order_id","seller_order__order_id",
        "seller_order__order__market__name"),20).get_page(request.GET.get("page"))
    for row in page:
        row["stage_label"],row["next_step"]=workspace.STAGES[row["work_stage"]]
    from django.http import QueryDict
    params=QueryDict(mutable=True)
    params.update({"q":search,"market":market,"stage":selected})
    for metric in metrics:
        query=params.copy()
        query["stage"]=metric["key"]
        metric["href"]="?"+query.urlencode()
    return render(request,"core_app/procurement_queue.html",{
        "page":page,"operations":operations,"metrics":metrics,"total":total,"selected":selected,
        "search":search,"markets":markets,"market":market,"page_query":params.urlencode()})



@login_required
@never_cache
@require_GET
def detail(request, task_id, operations=False):
    denied = _access(request, operations)
    if denied:
        return denied
    task = get_object_or_404(workspace.project(procurement.visible_tasks(request.user, operations=operations))
        .select_related("seller_order__order__market"),pk=task_id)
    order=task.seller_order.order
    assignment=task.assignments.filter(closed_at__isnull=True).first()
    from core_app import procurement_exceptions as exceptions, procurement_spending as spending, procurement_handoff as handoff
    exception_hold=task.has_hold
    pre=order.status in handoff.PRE
    current_auth=ProcurementAuthorization.objects.filter(assignment=assignment,revocation__isnull=True).exists() if assignment else False
    can_assign=bool(operations and pre and task.seller_order.stage=="READY" and not exception_hold and not task.has_offer
        and not current_auth and procurement.dispatcher_markets(request.user,write=True).filter(market_id=order.market_id).exists())
    worker_options=[]
    if can_assign:
        from django.contrib.auth.models import User
        from django.db.models import F
        from core_app.staff_mfa import usable_factor
        from core_app.grants import live_grants
        eligible_ids=live_grants().filter(role="ERRAND",scope="MARKET",source="APPROVED",market_id=order.market_id).values("user_id")
        candidates=User.objects.filter(is_active=True,errandprofile__active=True,
            profile__email_verified_at__isnull=False,profile__verified_email=F("email"),
            staffmfa__enabled_at__isnull=False).exclude(email="").exclude(pk=request.user.pk)
        candidates=candidates.filter(pk__in=eligible_ids).order_by("username","pk").distinct().values("pk","username","first_name","last_name","staffmfa__secret")[:100]
        worker_options=[dict(pk=row["pk"],label=(" ".join(filter(None,(row["first_name"],row["last_name"]))) or row["username"]))
            for row in candidates if usable_factor(row["staffmfa__secret"]) and (not assignment or row["pk"]!=assignment.worker_id)]
    can_spend=not operations or any(spending.scoped_markets(request.user,code).filter(market_id=order.market_id).exists()
        for code in (spending.AUTHORIZE,spending.VERIFY))
    can_exception=not operations or spending.scoped_markets(request.user,exceptions.EXCEPTION).filter(market_id=order.market_id).exists()
    can_handoff=not operations or spending.scoped_markets(request.user,handoff.RECEIVE).filter(market_id=order.market_id).exists()
    can_evidence=(not operations or can_exception or can_handoff or
        spending.scoped_markets(request.user,spending.VERIFY).filter(market_id=order.market_id).exists())
    summary=exceptions.line_summary(task) if can_evidence else [
        {"line":line,"planned":line.order_item.qty_requested} for line in task.lines.select_related("order_item__product__catalog").order_by("pk")]

    stage_label,next_step=workspace.STAGES[task.work_stage]
    return render(request,"core_app/procurement_detail.html",{
        "task":task,"order":order,"summary":summary,"assignment":assignment,"operations":operations,
        "can_assign":can_assign,"can_accept":not operations and pre and task.status=="ASSIGNED" and task.seller_order.stage=="READY",
        "worker_options":worker_options,"can_spend":can_spend,"can_exception":can_exception,"can_handoff":can_handoff,
        "exception_hold":exception_hold,"stage_label":stage_label,"next_step":next_step,
        "can_evidence":can_evidence,"verified_count":sum(row["planned"]==row.get("verified") for row in summary),"key":uuid4(),"other_key":uuid4(),"reasons":procurement.REASONS})



@login_required
@never_cache
@require_POST
def mutate(request, task_id, operations=False):
    denied = _access(request, operations)
    if denied:
        return denied
    form = CommandForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Invalid procurement request. Refresh and try again.")
    else:
        data = form.cleaned_data
        if (data["action"] in procurement.OPERATIONS) != operations:
            raise PermissionDenied("Procurement action not permitted.")
        try:
            procurement.command(request.user, task_id, data["action"], revision=data["revision"],
                key=data["key"], worker_id=data["worker"], reason=data["reason"])
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, "Assignment updated.")
    return redirect("procurement_dispatch" if operations else "procurement_my_tasks")
