from core_app.catalog_policy import eligible_offers, ghana_markets
from core_app.discovery import bounded_id, filters, filter_context, paginate, category_options, store_options
from decimal import Decimal
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
from core_app.measurements import decimal_text, offer_measurement
from core_app.ordering import MAX_CART_ITEMS, purchasable_products, purchase_quantity, cart_lines, prepare_quote, place_order
from core_app.quotations import quote_token
from core_app.cart import read_cart, write_cart, expected_revision, quote_context
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache
from buyers_app.shopping import shopping_context, checkout_context
from buyers_app.forms import DeliveryForm, SupportForm, CancellationRequestForm, OrderRatingForm
from buyers_app.purchases import (own_orders, account_context, history_query, detail_context, FILTERS, OPEN_CASE, CANCELLATION)
from django.core.paginator import Paginator
from django.db import transaction
from core_app.services import record_audit
from django.db.models import F, Q, Case, When
from django.shortcuts import get_object_or_404, redirect, render
from core_app.decorators import role_required
from core_app.models import Dispute, Market, Product, Rating

SHOPPER_ROLES = ["BUYER"]


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def dashboard(request):
    return render(request, "buyers_app/dashboard.html", account_context(request.user))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
def market_products(request, market_id):
    market = get_object_or_404(ghana_markets(), id=market_id)
    base_products = eligible_offers().filter(store__market=market)

    products, values, errors = filters(request, base_products)
    return render(request, "buyers_app/market_products.html", {
        **paginate(request, products, values), **filter_context(values, errors),
        "market": market, "categories": category_options(base_products), "stores": store_options(base_products),
        "comparison_enabled": True, "comparison_market": market.pk,
    })


def _cart_return(request):
    target = request.META.get("HTTP_REFERER", "")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect("buyer_cart")


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def add_to_cart(request, product_id):
    product = get_object_or_404(purchasable_products(), pk=product_id)
    state = read_cart(request)
    cart = state.items.copy()
    key = str(product.pk)
    ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
    try:
        if state.needs_reset:
            raise ValueError("Review and clear the invalid cart before adding products.")
        if key not in cart and len(cart) >= MAX_CART_ITEMS:
            raise ValueError(f"Your cart can contain up to {MAX_CART_ITEMS} products. Remove a product first.")
        requested = purchase_quantity(product, request.POST.get("qty", offer_measurement(product).minimum))
        previous = purchase_quantity(product, cart[key]) if key in cart else Decimal("0")
        amount = purchase_quantity(product, previous + requested)
    except ValueError as exc:
        if ajax:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return _cart_return(request)
    cart[key] = decimal_text(amount)
    state = write_cart(request, state, cart)
    if ajax:
        return JsonResponse({"ok": True, "product_id": product.pk, "product_name": product.name,
                             "cart_count": len(cart), "cart_revision": state.revision, "product_qty": cart[key]})
    messages.success(request, f"{product.name} added to cart.")
    return _cart_return(request)


def _cart_context(state):
    return shopping_context(state.items, revision=state.revision, needs_reset=state.needs_reset)


def _cart_response(request, state, *, error="", conflict=False):
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        context = _cart_context(state)
        return JsonResponse({"ok": not error, "error": error, "cart_count": len(state.items),
            "cart_revision": state.revision,
            "html": render_to_string("buyers_app/includes/cart_content.html", context, request=request)},
            status=409 if conflict else 400 if error else 200)
    if error:
        messages.error(request, error)
    return redirect("buyer_cart")


def _stale_cart(request, state):
    return _cart_response(request, state, conflict=True,
        error="Your cart changed in another tab. Review the updated cart before trying again.")


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def remove_from_cart(request, product_id):
    state = read_cart(request)
    if not expected_revision(request, state):
        return _stale_cart(request, state)
    cart = state.items.copy()
    cart.pop(str(product_id), None)
    return _cart_response(request, write_cart(request, state, cart, needs_reset=state.needs_reset))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def clear_cart(request):
    state = read_cart(request)
    if not expected_revision(request, state):
        return _stale_cart(request, state)
    return _cart_response(request, write_cart(request, state, {}))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def update_cart(request, product_id):
    state = read_cart(request)
    if not expected_revision(request, state):
        return _stale_cart(request, state)
    cart = state.items.copy()
    key = str(product_id)
    if key not in cart:
        return _cart_response(request, state, error="This item is no longer in your cart.")
    product = purchasable_products().filter(pk=product_id).first()
    if not product:
        return _cart_response(request, state, error="This product is no longer available.")
    try:
        cart[key] = decimal_text(purchase_quantity(product, request.POST.get("qty")))
    except ValueError as exc:
        return _cart_response(request, state, error=str(exc))
    return _cart_response(request, write_cart(request, state, cart, needs_reset=state.needs_reset))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def cart_view(request):
    return render(request, "buyers_app/cart.html", _cart_context(read_cart(request)))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def checkout(request):
    from core_app.delivery_zones import enabled, requires_destination
    from core_app.payments.checkout import enabled as payment_enabled
    from core_app.payments.mock import PaymentDenied
    from core_app.models import GeoLocation
    from core_app.geo import Coordinate
    from core_app.mapbox_adapter import road_estimate, GeocodingUnavailable
    state = read_cart(request)
    cart = state.items if not state.needs_reset else {}
    saved = GeoLocation.objects.filter(owner=request.user, kind="BUYER", country_id="GH", country__active=True).order_by("-is_default","label","pk") if enabled() else GeoLocation.objects.none()
    raw = request.POST.get("destination_id", "") if request.method == "POST" else ""
    destination_id = bounded_id(raw) if raw else None
    action = request.POST.get("action", "place") if request.method == "POST" else ""
    error = ""
    if raw and destination_id is None:
        error = "Select a valid saved address."
    selected = saved.filter(pk=destination_id).first() if destination_id is not None else None
    if destination_id is not None and selected is None:
        error = "Saved address unavailable."
    initial = {"delivery_phone": request.user.profile.phone}
    if selected:
        initial.update(delivery_address=selected.address or selected.digital_address,
                       delivery_landmark=selected.landmark, delivery_area="")
    if action in ("preview","estimate"):
        initial["delivery_phone"] = request.POST.get("delivery_phone","")[:30] or initial["delivery_phone"]
    form = DeliveryForm(request.POST if request.method == "POST" and action == "place" else None, initial=initial)
    if selected:
        for key in ("delivery_address", "delivery_area", "delivery_landmark"):
            form.fields[key].disabled = True
    if request.method == "POST" and action == "place" and not error and form.is_valid():
        try:
            order, created = place_order(request.user, cart, request.POST.get("quote", ""),
                form.cleaned_data["full_address"], form.cleaned_data["delivery_landmark"],
                form.cleaned_data["delivery_phone"], cart_context=quote_context(request, state), destination_id=destination_id)
        except (ValueError, PaymentDenied) as exc:
            error = str(exc)
        else:
            if created:
                write_cart(request, state, {})
            if order.financial_version:
                return redirect("buyer_payment",order_id=order.id)
            messages.success(request, f"Order #{order.id} placed successfully.")
            return redirect("buyer_order_detail", order_id=order.id)
    try:
        items, subtotal, fee, total = cart_lines(cart)
        if len({item["product"].store.market_id for item in items}) != 1:
            raise ValueError("Please check out products from one market at a time.")
    except ValueError as exc:
        messages.error(request, error or str(exc))
        return redirect("buyer_cart")
    market_id = items[0]["product"].store.market_id
    required = requires_destination(market_id)
    record = None
    if not error or action == "place":
        try:
            record = prepare_quote(request.user, items, total, cart_context=quote_context(request, state), destination_id=destination_id)
        except ValueError as exc:
            error = str(exc)
    terms = record.snapshot.get("destination") if record else None
    estimate = None
    if action == "estimate" and terms and request.POST.get("route_consent") == "on":
        from django.core.cache import cache
        try:
            if not cache.add(f"md7-road-cooldown:{request.user.pk}",1,timeout=10):
                raise GeocodingUnavailable("Wait before requesting another estimate.")
            origin = GeoLocation.objects.get(kind="MARKET", market_id=market_id, country_id="GH")
            estimate = road_estimate(Coordinate(origin.latitude,origin.longitude),
                                     Coordinate(terms["latitude"],terms["longitude"]))
        except (GeoLocation.DoesNotExist, GeocodingUnavailable):
            error = "Road estimate unavailable. Coverage and order total are unchanged."
    context = checkout_context(items, subtotal, fee, total)
    context.update({"quote": quote_token(record) if record else "", "quote_expires_at": record.expires_at if record else None,
                    "delivery_form": form, "checkout_error": error, "saved_addresses": saved[:100],
                    "selected_destination": destination_id, "geo_checkout": enabled(),
                    "destination_required": required, "destination_terms": terms, "road_estimate": estimate, "mock_payment": payment_enabled()})
    return render(request, "buyers_app/checkout.html", context)


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def order_history(request):
    selected = request.GET.get("status", "all")
    if selected not in FILTERS:
        selected = "all"
    search = request.GET.get("q", "").strip()[:100]
    paginator = Paginator(history_query(request.user, selected, search), 8)
    page = paginator.get_page(request.GET.get("page"))
    return render(request, "buyers_app/orders.html", {"orders": page, "page_obj": page,
        "filters": FILTERS, "selected": selected, "search": search})


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def order_detail(request, order_id):
    order = get_object_or_404(own_orders(request.user).select_related(
        "market", "deliveryassignment__driver", "qareport", "checkout_quote").prefetch_related(
        "items__product__catalog", "seller_orders"), pk=order_id)
    context = detail_context(order, request.user)
    from core_app.procurement_workspace import party_progress
    context["procurement_progress"] = party_progress(order)
    from core_app.fulfillment_workspace import party_progress as fulfillment_progress
    context["fulfillment_progress"] = fulfillment_progress(order,buyer=True)
    if context["procurement_progress"] and order.status == "SELLER_CONFIRMED":
        context["status_description"] = "Preparing and coordinating collection before quality inspection."
    context.update({"assignment": getattr(order, "deliveryassignment", None),
                    "qa_report": getattr(order, "qareport", None)})
    return render(request, "buyers_app/order_detail.html", context)


def _support_request(request, order_id, *, cancellation=False):
    order = get_object_or_404(own_orders(request.user), pk=order_id)
    if cancellation and order.financial_version:
        from core_app.payments import checkout, adjustments
        if checkout.enabled() and checkout.funded(order) and not adjustments.cancellation_resolved(order):
            return redirect("buyer_payment",order_id=order.pk)
    form_type = CancellationRequestForm if cancellation else SupportForm
    form = form_type(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            order = get_object_or_404(own_orders(request.user).select_for_update(), pk=order_id)
            active = Dispute.objects.filter(order=order, opened_by=request.user, status__in=OPEN_CASE)
            existing = active.filter(category=CANCELLATION) if cancellation else active.exclude(category=CANCELLATION)
            if existing.exists():
                messages.info(request, "Your request is already being reviewed.")
                return redirect("buyer_order_detail", order_id=order.pk)
            if cancellation and order.status not in ("CREATED", "SELLER_CONFIRMED"):
                form.add_error(None, "Cancellation is no longer available before fulfillment. Contact support for review.")
            else:
                case = Dispute.objects.create(order=order, opened_by=request.user,
                    category=CANCELLATION if cancellation else form.cleaned_data["category"],
                    details=form.cleaned_data["details"])
                record_audit(request.user, "order.cancellation.requested" if cancellation else "order.support.requested", case)
                messages.success(request, "Request submitted for operations review.")
                return redirect("buyer_order_detail", order_id=order.pk)
    unavailable = ""
    if request.method == "GET":
        active = Dispute.objects.filter(order=order, opened_by=request.user, status__in=OPEN_CASE)
        existing = active.filter(category=CANCELLATION) if cancellation else active.exclude(category=CANCELLATION)
        if existing.exists():
            unavailable = "A request is already being reviewed. View your order for its current status."
        elif cancellation and order.status not in ("CREATED", "SELLER_CONFIRMED"):
            unavailable = "Cancellation is no longer available before fulfillment. Contact support for review."
    return render(request, "buyers_app/create_dispute.html", {"order": order, "form": form,
        "cancellation": cancellation, "unavailable": unavailable})


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def create_dispute(request, order_id):
    return _support_request(request, order_id)


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def request_cancellation(request, order_id):
    return _support_request(request, order_id, cancellation=True)


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def create_rating(request, order_id):
    order = get_object_or_404(own_orders(request.user), pk=order_id)
    form = OrderRatingForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            order = get_object_or_404(own_orders(request.user).select_for_update(), pk=order_id)
            if Rating.objects.filter(order=order, buyer=request.user).exists():
                messages.info(request, "You have already rated this order.")
                return redirect("buyer_order_detail", order_id=order.pk)
            if order.status != "DELIVERED":
                form.add_error(None, "You can rate an order after delivery is recorded.")
            else:
                sellers = list(order.items.values_list("seller_id", flat=True).distinct()[:2])
                assignment = getattr(order, "deliveryassignment", None)
                rating = Rating.objects.create(order=order, buyer=request.user,
                    seller_id=sellers[0] if len(sellers) == 1 else None,
                    driver_id=assignment.driver_id if assignment and assignment.status == "COMPLETED" else None,
                    score=form.cleaned_data["score"], comment=form.cleaned_data["comment"])
                record_audit(request.user, "order.rating.created", rating)
                messages.success(request, "Thank you for your rating.")
                return redirect("buyer_order_detail", order_id=order.pk)
    return render(request, "buyers_app/create_rating.html", {"order": order, "form": form})
