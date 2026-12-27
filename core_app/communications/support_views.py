"""Private support conversations and market-scoped operations command center."""
from uuid import uuid4
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import Q, Count
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import render,redirect,get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters,sensitive_variables
from django.views.decorators.http import require_http_methods

from core_app.grants import actor_role
from core_app.models import (Order, SupportCase, SupportCaseEvent, Market, BusinessNotification,
    CommunicationOutbox, OrderLifecycleEvent, ProcurementEvent, InspectionAssignmentEvent,
    PackageRelease,CustodyDispatch, DeliveryCommunication, OfferPriceEvent, MarketPriceBriefing)
from . import support,languages


def _require(user,ops):
    if not support.enabled():raise Http404
    if ops:
        if not support.staff_markets(user).exists():raise PermissionDenied
    elif not support.buyer(user):raise PermissionDenied


@login_required
@never_cache
@require_http_methods(["GET","POST"])
@sensitive_post_parameters()
@sensitive_variables()
def center(request):
    _require(request.user,False)
    if request.method=="POST":
        try:
            raw=request.POST.get("order","")
            if not raw.isascii() or not raw.isdecimal() or len(raw)>18:raise ValueError
            case,_=support.open_case(request.user,int(raw),request.POST.get("category"),request.POST.get("body",""),request.POST.get("key"))
            return redirect("support_case",case.pk)
        except (ValueError,ValidationError,IntegrityError):return HttpResponseBadRequest("Unable to open case. Check your order or existing case.")
    rows=support.visible(request.user).order_by("-updated_at","pk")[:50]
    orders=Order.objects.filter(buyer=request.user,market__isnull=False).exclude(support_cases__status__in=("OPEN","IN_REVIEW","ESCALATED")).order_by("-created_at","pk")[:50]
    return render(request,"core_app/support_center.html",{"cases":rows,"orders":orders,"categories":SupportCase.CATEGORIES,"key":uuid4(),"operations":False})


@login_required
@never_cache
@require_http_methods(["GET"])
def command(request):
    _require(request.user,True)
    markets=Market.objects.filter(pk__in=support.staff_markets(request.user)).order_by("name","pk")
    raw=request.GET.get("market","")
    if raw:
        if not raw.isascii() or not raw.isdecimal() or len(raw)>18:raise Http404
        market=get_object_or_404(markets,pk=int(raw))
    else:market=markets.first()
    cases=support.visible(request.user,operations=True).filter(market=market)
    # Aggregate the exact source's market only. Never expose global OTP/budget,
    # phone claims, message contents, IPs, templates or other-market recipients.
    order_events=OrderLifecycleEvent.objects.filter(order__market=market).values("pk")
    coordination=DeliveryCommunication.objects.filter(dispatch__assignment__order__market=market).values("pk")
    scoped=BusinessNotification.objects.filter(
        Q(kind__in=("buyer_order","buyer_delivery","seller_order"),source_id__in=order_events) |
        Q(kind="errand_assignment",source_id__in=ProcurementEvent.objects.filter(task__seller_order__order__market=market).values("pk")) |
        Q(kind="qa_assignment",source_id__in=InspectionAssignmentEvent.objects.filter(plan__order__market=market).values("pk")) |
        Q(kind="package_release",source_id__in=PackageRelease.objects.filter(submission__plan__order__market=market).values("pk")) |
        Q(kind="driver_dispatch",source_id__in=CustodyDispatch.objects.filter(assignment__order__market=market).values("pk")) |
        Q(kind__in=("buyer_coordination","driver_coordination"),source_id__in=coordination) |
        Q(kind="seller_price",source_id__in=OfferPriceEvent.objects.filter(market_id_snapshot=market.pk).values("pk")) |
        Q(kind="market_briefing",source_id__in=MarketPriceBriefing.objects.filter(market=market).values("pk")) |
        Q(kind="support_update",source_id__in=SupportCaseEvent.objects.filter(case__market=market).values("pk")))
    metrics=list(scoped.values("outcome").annotate(total=Count("pk")).order_by("outcome"))
    delivery=list(CommunicationOutbox.objects.filter(event_key__in=scoped.values("pk")).values("state").annotate(total=Count("pk")).order_by("state"))
    statuses=list(cases.values("status").annotate(total=Count("pk")).order_by("status"))
    return render(request,"core_app/support_center.html",{"operations":True,"cases":cases.order_by("-updated_at","pk")[:50],
        "markets":markets,"market":market,"metrics":metrics,"delivery":delivery,"statuses":statuses,"locale_plan":languages.template_plan()})


@login_required
@never_cache
@require_http_methods(["GET","POST"])
@sensitive_post_parameters()
@sensitive_variables()
def detail(request,case_id):
    user=request.user
    ops=actor_role(user)=="ADMIN_STAFF"
    _require(user,ops)
    case=get_object_or_404(support.visible(user,operations=ops),pk=case_id)
    if request.method=="POST":
        try:
            revision=request.POST.get("revision","")
            if not revision.isascii() or not revision.isdecimal() or len(revision)>4:raise ValueError
            support.change(user,case.pk,request.POST.get("action"),revision=int(revision),key=request.POST.get("key"),body=request.POST.get("body",""))
            return redirect("support_case",case.pk)
        except (ValueError,ValidationError,IntegrityError):return HttpResponseBadRequest("Unable to update case. Reload and check the current status.")
    can_write=ops and user.pk!=case.owner_id and support.staff_markets(user,write=True).filter(market_id=case.market_id).exists()
    actions=[]
    if not ops:
        actions=[("REOPEN","Reopen case")] if case.status=="RESOLVED" else [("CUSTOMER_MESSAGE","Send message")]
    elif can_write:
        if case.status in ("OPEN","ESCALATED"):
            last=case.events.filter(action="ESCALATE").order_by("-revision").first()
            if case.status=="OPEN" or last and last.actor_id!=user.pk:actions=[("TAKE","Take case")]
        elif case.status=="IN_REVIEW":
            actions=[("ESCALATE","Escalate for independent review")]
            if case.assignee_id==user.pk:actions=[("STAFF_REPLY","Reply"),("RESOLVE","Resolve support case")]+actions
    try:
        entries=[{"label":e.action.replace("_"," ").title(),"actor":"You" if e.actor_id==user.pk else ("Buyer" if e.actor_id==case.owner_id else "Support"),
            "date":e.created_at,"body":support.message(e)} for e in case.events.order_by("revision")]
    except ValidationError:
        return HttpResponseBadRequest("Support conversation unavailable.")
    inbox = support.visible(user, operations=True).filter(
        market_id=case.market_id, status__in=("OPEN", "IN_REVIEW", "ESCALATED")
    ).exclude(pk=case.pk).order_by("-updated_at").values("pk", "order_id", "category")[:5] if ops else []
    # Only public milestones from the already scoped case. Never expose actor or proof.
    timeline = case.order.lifecycle_events.filter(
        to_status__in=("CREATED", "SELLER_CONFIRMED", "QA_PENDING", "QA_APPROVED", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED")
    ).only("to_status", "created_at").order_by("-revision")[:12]
    return render(request,"core_app/support_detail.html",{"inbox":inbox,"timeline":timeline,"case":case,"entries":entries,"operations":ops,
        "actions":actions,"key":uuid4(),"take_only":actions==[("TAKE","Take case")]})
