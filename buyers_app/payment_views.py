"""Private buyer checkout status and explicit synthetic actions."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.db.models import F
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from uuid import UUID, uuid4

from core_app.decorators import role_required
from core_app.models import Order, FinancialAdjustment, InspectionObservation
from core_app.payments import checkout, adjustments
from core_app.payments.mock import PaymentDenied
from core_app.payments.money import from_minor_units


@login_required
@role_required(["BUYER"], shopping=True)
@never_cache
@require_http_methods(["GET","POST"])
def payment(request, order_id):
    order=get_object_or_404(Order,buyer=request.user,pk=order_id,financial_version=1)
    intent=order.payment_intents.order_by("-created_at","-pk").first()
    if request.method=="POST":
        if not checkout.enabled():
            raise Http404
        try:
            action=request.POST.get("action")
            if action=="adjustment":
                kind=request.POST.get("kind","")
                raw=request.POST.get("observation","")
                source=int(raw) if kind=="qa" and raw else None
                adjustments.request_case(request.user,order.pk,kind,key=UUID(request.POST.get("key","")),source=source)
                messages.success(request,"Financial exception sent for independent review.")
            elif action=="retry":
                checkout.retry(request.user,order.pk)
            else:
                ref=UUID(request.POST.get("intent",""))
                if action=="submit":
                    checkout.submit(request.user,order.pk,ref,request.POST.get("network",""))
                elif action=="verify":
                    checkout.verify(request.user,order.pk,ref)
                elif action=="abandon":
                    checkout.abandon(request.user,order.pk,ref)
                else:
                    raise ValueError("Invalid payment action")
        except (ValueError,PaymentDenied):
            messages.error(request,"Payment action unavailable. Check the current status or contact support.")
        return redirect("buyer_payment",order_id=order.pk)
    cases=list(FinancialAdjustment.objects.filter(intent__order=order).order_by("-created_at"))
    for case in cases:
        case.display_amount=from_minor_units(case.amount_minor)
        case.display_kind=case.kind.replace("_"," ").title()
    refunded=sum((case.amount_minor for case in cases if case.state=="confirmed"),0)
    return render(request,"buyers_app/payment.html",{
        "order":order,"intent":intent,"amount":from_minor_units(intent.amount_minor) if intent else order.total,
        "funded":checkout.funded(order),"enabled":checkout.enabled() and order.status=="CREATED",
        "retry_allowed":order.payment_intents.count()<checkout.MAX_ORDER_ATTEMPTS,
        "adjustments":cases,"refunded":from_minor_units(refunded),
        "adjustment_key":uuid4(),"adjustment_allowed":checkout.enabled() and checkout.funded(order) and order.status!="CANCELLED" and not adjustments.financial_hold(order) and not adjustments.cancellation_hold(order),
        "cancel_request_allowed":order.status in ("CREATED","SELLER_CONFIRMED"),
        "cancel_refund_resolved":adjustments.cancellation_resolved(order) and order.status in ("CREATED","SELLER_CONFIRMED"),
        "qa_observations":InspectionObservation.objects.filter(line__plan__order=order,line__order_item__order=order,accepted__lt=F("line__requested")).exclude(condition="PASS").select_related("line__order_item") if order.status in ("QA_PARTIAL","QA_REJECTED","DISPUTED") else (),
    })
