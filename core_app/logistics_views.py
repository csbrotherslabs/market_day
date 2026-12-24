"""Market-scoped logistics intelligence; only allowlisted messages mutate."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from core_app import logistics


def market_param(request):
    raw = request.GET.get("market")
    if raw is None:
        return None
    if not (raw.isascii() and raw.isdigit() and 0 < len(raw) <= 18):
        raise PermissionDenied
    return int(raw)


@never_cache
@require_GET
def command_center(request):
    if not request.user.is_authenticated:
        raise PermissionDenied
    market = logistics.selected_market(request.user, market_param(request))
    days = 30 if request.GET.get("days") == "30" else 7
    page = Paginator(logistics.active_rows(market), 20).get_page(request.GET.get("page"))
    response = render(request,"core_app/logistics_command.html", {
        "market":market, "markets":logistics.markets(request.user)[:100],
        "days":days, "metrics":logistics.summary(market,days), "page":page,
        "zones":logistics.zones(market), "runs":logistics.active_runs(market)})
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_GET
def fleet_status(request):
    if not request.user.is_authenticated:
        raise PermissionDenied
    market = logistics.selected_market(request.user, market_param(request))
    return JsonResponse({"rows":logistics.fleet(market)})


@never_cache
@require_POST
def send_message(request, order_id, role):
    if not request.user.is_authenticated or role not in ("BUYER","DRIVER"):
        raise PermissionDenied
    # Validate actor's role/scope before parsing the posted data.
    logistics.communication_context(request.user,order_id,role)
    try:
        fields = {"csrfmiddlewaretoken","key","version","dispatch_id","code"}
        if set(request.POST) != fields or any(len(request.POST.getlist(k)) != 1 for k in fields):
            raise ValidationError("Invalid message.")
        logistics.send_message(request.user,order_id,role=role,code=request.POST["code"],key=request.POST["key"],
            version=int(request.POST["version"]),dispatch_id=int(request.POST["dispatch_id"]))
        messages.success(request,"Delivery message recorded.")
    except (ValidationError,ValueError,IntegrityError):
        messages.error(request,"Message not recorded. Verify assignment and wait before retrying.")
    return redirect("buyer_live_tracking" if role=="BUYER" else "driver_navigation",order_id=order_id)
