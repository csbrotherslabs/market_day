"""Private buyer checkout status and explicit synthetic actions."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from uuid import UUID

from core_app.decorators import role_required
from core_app.models import Order
from core_app.payments import checkout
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
            if action=="retry":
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
    return render(request,"buyers_app/payment.html",{
        "order":order,"intent":intent,"amount":from_minor_units(intent.amount_minor) if intent else order.total,
        "funded":checkout.funded(order),"enabled":checkout.enabled() and order.status=="CREATED",
        "retry_allowed":order.payment_intents.count()<checkout.MAX_ORDER_ATTEMPTS,
    })
