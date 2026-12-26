"""Private same-origin GPS control and buyer projection endpoints."""
import json
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from core_app import delivery_tracking as tracking, logistics
from core_app.models import Order
from core_app.grants import shopper_grants


def unavailable():
    return JsonResponse({"state": "UNAVAILABLE"}, status=503)


@never_cache
@require_GET
def driver_page(request, order_id):
    if not request.user.is_authenticated:
        raise PermissionDenied
    order, d = tracking.driver_context(request.user, order_id)
    from core_app.delivery_zones import valid_destination
    dest = order.destination_snapshot
    preview = {}
    if valid_destination(dest, order.market_id):
        preview["destination"] = [float(dest["latitude"]), float(dest["longitude"])]
        if order.market.latitude is not None and order.market.longitude is not None:
            preview["market"] = [float(order.market.latitude), float(order.market.longitude)]
    return render(request, "core_app/tracking_driver.html", {"preview": preview, "order": order, "destination": order.destination_snapshot,
        "tracking_enabled": tracking.enabled(), "dispatch": d, "communication": logistics.communication_panel(request.user, order, "DRIVER")})


@never_cache
@require_POST
def control(request, order_id, action):
    if not request.user.is_authenticated:
        raise PermissionDenied
    if not tracking.enabled():
        return unavailable()
    if request.content_type != "application/json":
        return JsonResponse({"state": "INVALID"}, status=400)
    try:
        if not 0 < int(request.META.get("CONTENT_LENGTH", 0)) <= 2048:
            raise ValueError
        raw = request.body
        if len(raw) > 2048:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        args = request.user, order_id, request.session.session_key
        if action == "start" and set(data) in ({"consent"}, {"consent", "ops_consent"}):
            result = tracking.start(*args, data["consent"], data.get("ops_consent", False))
        elif action == "update":
            result = tracking.ingest(*args, data)
        elif action == "stop" and set(data) == {"session"}:
            result = tracking.stop(*args, data["session"])
        else:
            raise ValueError
        return JsonResponse(result)
    except (ValueError, TypeError, ValidationError):
        return JsonResponse({"state": "INVALID"}, status=400)
    except tracking.TrackingUnavailable:
        return unavailable()


@never_cache
@require_GET
def buyer_page(request, order_id):
    if not request.user.is_authenticated or not shopper_grants(request.user).exists():
        raise PermissionDenied
    order = Order.objects.filter(pk=order_id, buyer=request.user).first()
    if not order:
        raise PermissionDenied
    from core_app.delivery_zones import valid_destination
    from core_app.fulfillment_workspace import party_progress as fulfillment
    from core_app.procurement_workspace import party_progress as procurement
    point = ([float(order.destination_snapshot["latitude"]), float(order.destination_snapshot["longitude"])]
             if valid_destination(order.destination_snapshot, order.market_id) else None)
    communication = logistics.communication_panel(request.user, order, "BUYER")
    return render(request, "core_app/tracking_buyer.html", {"order": order, "tracking_enabled": tracking.enabled() and communication is not None,
        "map_destination": point, "events": logistics.timeline(order), "fulfillment": fulfillment(order, buyer=True),
        "procurement": procurement(order), "communication": communication})


@never_cache
@require_GET
def buyer_status(request, order_id):
    if not request.user.is_authenticated:
        raise PermissionDenied
    try:
        return JsonResponse(tracking.buyer_update(request.user, order_id))
    except tracking.TrackingUnavailable:
        return unavailable()
