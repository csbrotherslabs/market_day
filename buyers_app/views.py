from decimal import Decimal
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
from core_app.measurements import decimal_text, offer_measurement
from core_app.ordering import cart_values, purchasable_products, purchase_quantity, cart_lines, issue_quote, place_order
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


def _get_cart(session):
    return cart_values(session)


def _save_cart(session, cart):
    session['cart'] = cart
    session.modified = True


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def dashboard(request):
    return render(request, "buyers_app/dashboard.html", account_context(request.user))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
def market_products(request, market_id):
    market = get_object_or_404(Market, id=market_id, active=True)
    base_products = Product.objects.filter(
        store__market=market,
        store__active=True,
        seller__active=True,
        active=True,
        available_qty__gt=0,
    ).select_related('seller', 'seller__user', 'store', 'store__market', 'category', 'catalog', 'seller__user__profile')

    categories = (
        base_products.filter(category__isnull=False)
        .values('category_id', 'category__name')
        .distinct()
        .order_by('category__name')
    )
    stores = (
        base_products.filter(store__isnull=False)
        .values('store_id', 'store__name')
        .distinct()
        .order_by('store__name')
    )

    query = request.GET.get('q', '').strip()
    category_id = request.GET.get('category', '').strip()
    store_id = request.GET.get('store', '').strip()
    sort = request.GET.get('sort', 'recommended')
    deals = request.GET.get('deals') == '1'
    ghana = request.GET.get('ghana') == '1'
    wholesale = request.GET.get('wholesale') == '1'

    products = base_products
    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(store__name__icontains=query)
            | Q(seller__stall_name__icontains=query)
            | Q(category__name__icontains=query)
        )
    if category_id.isdigit():
        products = products.filter(category_id=int(category_id))
    if store_id.isdigit():
        products = products.filter(store_id=int(store_id))
    if deals:
        products = products.filter(discount_price__isnull=False, discount_price__lt=F('price'))
    if ghana:
        products = products.filter(made_in_ghana=True)
    if wholesale:
        products = products.filter(is_wholesale=True)

    if sort == 'price-low':
        products = products.annotate(effective_offer_price=Case(When(discount_price__gte=0, discount_price__lt=F('price'), then=F('discount_price')), default=F('price'))).order_by('effective_offer_price', '-created_at')
    elif sort == 'price-high':
        products = products.annotate(effective_offer_price=Case(When(discount_price__gte=0, discount_price__lt=F('price'), then=F('discount_price')), default=F('price'))).order_by('-effective_offer_price', '-created_at')
    elif sort == 'newest':
        products = products.order_by('-created_at')
    elif sort == 'rating':
        products = products.order_by('-seller__rating_avg', '-featured', '-created_at')
    else:
        products = products.order_by('-featured', '-promoted', '-seller__rating_avg', '-available_qty', '-created_at')

    return render(request, 'buyers_app/market_products.html', {
        'market': market,
        'products': products,
        'categories': categories,
        'stores': stores,
        'query': query,
        'selected_category': category_id,
        'selected_store': store_id,
        'sort': sort,
        'deals': deals,
        'ghana': ghana,
        'wholesale': wholesale,
        'result_count': products.count(),
    })


def _cart_return(request):
    target = request.META.get("HTTP_REFERER", "")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect("buyer_cart")


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
def add_to_cart(request, product_id):
    product = get_object_or_404(purchasable_products(), pk=product_id)
    cart = _get_cart(request.session)
    key = str(product.pk)
    ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
    try:
        requested = purchase_quantity(product, request.POST.get("qty", offer_measurement(product).minimum))
        previous = purchase_quantity(product, cart[key]) if key in cart else Decimal("0")
        amount = purchase_quantity(product, previous + requested)
    except ValueError as exc:
        if ajax:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return _cart_return(request)
    cart[key] = decimal_text(amount)
    _save_cart(request.session, cart)
    if ajax:
        return JsonResponse({"ok": True, "product_id": product.pk, "product_name": product.name,
                             "cart_count": len(cart), "product_qty": cart[key]})
    messages.success(request, f"{product.name} added to cart.")
    return _cart_return(request)


def _cart_response(request, cart, *, error=""):
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        context = shopping_context(cart)
        return JsonResponse({"ok": not error, "error": error, "cart_count": len(cart),
            "html": render_to_string("buyers_app/includes/cart_content.html", context, request=request)},
            status=400 if error else 200)
    if error:
        messages.error(request, error)
    return redirect("buyer_cart")


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def remove_from_cart(request, product_id):
    cart = _get_cart(request.session)
    cart.pop(str(product_id), None)
    _save_cart(request.session, cart)
    return _cart_response(request, cart)


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def clear_cart(request):
    _save_cart(request.session, {})
    return _cart_response(request, {})


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@require_POST
@never_cache
def update_cart(request, product_id):
    cart = _get_cart(request.session)
    key = str(product_id)
    if key not in cart:
        return _cart_response(request, cart, error="This item is no longer in your cart.")
    product = purchasable_products().filter(pk=product_id).first()
    if not product:
        return _cart_response(request, cart, error="This product is no longer available.")
    try:
        cart[key] = decimal_text(purchase_quantity(product, request.POST.get("qty")))
    except ValueError as exc:
        return _cart_response(request, cart, error=str(exc))
    _save_cart(request.session, cart)
    return _cart_response(request, cart)


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def cart_view(request):
    return render(request, "buyers_app/cart.html", shopping_context(_get_cart(request.session)))


@login_required
@role_required(SHOPPER_ROLES, shopping=True)
@never_cache
def checkout(request):
    cart = _get_cart(request.session)
    form = DeliveryForm(request.POST if request.method == "POST" else None,
                        initial={"delivery_phone": request.user.profile.phone})
    error = ""
    if request.method == "POST" and form.is_valid():
        try:
            order, created = place_order(request.user, cart, request.POST.get("quote", ""),
                form.cleaned_data["full_address"], form.cleaned_data["delivery_landmark"],
                form.cleaned_data["delivery_phone"])
        except ValueError as exc:
            error = str(exc)
        else:
            if created:
                _save_cart(request.session, {})
            messages.success(request, f"Order #{order.id} placed successfully.")
            return redirect("buyer_order_detail", order_id=order.id)
    try:
        items, subtotal, fee, total = cart_lines(cart)
        if len({item["product"].store.market_id for item in items}) != 1:
            raise ValueError("Please check out products from one market at a time.")
    except ValueError as exc:
        messages.error(request, error or str(exc))
        return redirect("buyer_cart")
    context = checkout_context(items, subtotal, fee, total)
    context.update({"quote": issue_quote(request.user, items, total), "delivery_form": form,
                    "checkout_error": error})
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
        "market", "deliveryassignment__driver", "qareport").prefetch_related(
        "items__product__catalog", "items__seller"), pk=order_id)
    context = detail_context(order, request.user)
    context.update({"assignment": getattr(order, "deliveryassignment", None),
                    "qa_report": getattr(order, "qareport", None)})
    return render(request, "buyers_app/order_detail.html", context)


def _support_request(request, order_id, *, cancellation=False):
    order = get_object_or_404(own_orders(request.user), pk=order_id)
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
    return render(request, "buyers_app/create_dispute.html", {"order": order, "form": form,
        "cancellation": cancellation})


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
