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
from buyers_app.forms import DeliveryForm
from django.db.models import F, Q, Case, When
from django.shortcuts import get_object_or_404, redirect, render
from core_app.decorators import role_required
from core_app.models import Dispute, Market, Order, OrderItem, Product, Rating

SHOPPER_ROLES = ['BUYER', 'SELLER', 'DRIVER', 'QA', 'SUPER_USER', 'ADMIN_STAFF']


def _get_cart(session):
    return cart_values(session)


def _save_cart(session, cart):
    session['cart'] = cart
    session.modified = True


@login_required
@role_required(SHOPPER_ROLES)
def dashboard(request):
    orders = Order.objects.filter(buyer=request.user)[:6]
    markets = Market.objects.filter(active=True)[:6]
    return render(request, 'buyers_app/dashboard.html', {'orders': orders, 'markets': markets})


@login_required
@role_required(SHOPPER_ROLES)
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
@role_required(SHOPPER_ROLES)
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
@role_required(SHOPPER_ROLES)
@require_POST
@never_cache
def remove_from_cart(request, product_id):
    cart = _get_cart(request.session)
    cart.pop(str(product_id), None)
    _save_cart(request.session, cart)
    return _cart_response(request, cart)


@login_required
@role_required(SHOPPER_ROLES)
@require_POST
@never_cache
def clear_cart(request):
    _save_cart(request.session, {})
    return _cart_response(request, {})


@login_required
@role_required(SHOPPER_ROLES)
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
@role_required(SHOPPER_ROLES)
@never_cache
def cart_view(request):
    return render(request, "buyers_app/cart.html", shopping_context(_get_cart(request.session)))


@login_required
@role_required(SHOPPER_ROLES)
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
@role_required(SHOPPER_ROLES)
def order_history(request):
    orders = Order.objects.filter(buyer=request.user)
    return render(request, 'buyers_app/orders.html', {'orders': orders})


@login_required
@role_required(SHOPPER_ROLES)
@never_cache
def order_detail(request, order_id):
    order = get_object_or_404(Order.objects.select_related("market").prefetch_related("items__product__catalog", "items__seller"), id=order_id, buyer=request.user)
    assignment = getattr(order, 'deliveryassignment', None)
    qa_report = getattr(order, 'qareport', None)
    return render(request, 'buyers_app/order_detail.html', {'order': order, 'assignment': assignment, 'qa_report': qa_report})


@login_required
@role_required(SHOPPER_ROLES)
def create_dispute(request, order_id):
    order = get_object_or_404(Order, id=order_id, buyer=request.user)
    if request.method == 'POST':
        category = request.POST.get('category', '').strip()
        details = request.POST.get('details', '').strip()
        if not category or not details:
            messages.error(request, 'Category and details are required.')
        else:
            Dispute.objects.create(order=order, opened_by=request.user, category=category, details=details)
            order.status = 'DISPUTED'
            order.save(update_fields=['status'])
            messages.success(request, 'Dispute submitted successfully.')
            return redirect('buyer_order_detail', order_id=order.id)
    return render(request, 'buyers_app/create_dispute.html', {'order': order})


@login_required
@role_required(SHOPPER_ROLES)
def create_rating(request, order_id):
    order = get_object_or_404(Order, id=order_id, buyer=request.user)
    if request.method == 'POST':
        score = int(request.POST.get('score', 5) or 5)
        comment = request.POST.get('comment', '').strip()
        first_seller = order.items.first().seller if order.items.exists() else None
        driver = order.deliveryassignment.driver if hasattr(order, 'deliveryassignment') else None
        Rating.objects.create(order=order, buyer=request.user, seller=first_seller, driver=driver, score=score, comment=comment)
        messages.success(request, 'Thank you for your rating.')
        return redirect('buyer_order_detail', order_id=order.id)
    return render(request, 'buyers_app/create_rating.html', {'order': order})


