from decimal import Decimal, DecimalException
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum, F, Case, When
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.debug import sensitive_post_parameters
from .models import (
    Category,
    DeliveryAssignment,
    Dispute,
    DriverProfile,
    Market,
    Order,
    OrderItem,
    Product,
    Profile,
    QAProfile,
    QAReport,
    SellerProfile,
    SellerStore,
)
from .utils.uploads import reverse_geocode_coordinates
from .account_forms import AccountSettingsForm, RegistrationForm
from .auth_security import allowed, issue_challenge, public_origin, email_verified
from .grants import WORKSPACE_SESSION_KEY, workspace_roles, lock_actor
from .services import record_audit


def _get_user_city(request):
    if request.user.is_authenticated and hasattr(request.user, 'profile') and request.user.profile.current_city:
        return request.user.profile.current_city
    return request.session.get('current_city', '')


def _redirect_authenticated_user(user):
    # The marketplace is the common landing page for every authenticated role.
    # Role-specific workspaces remain available from account/navigation menus.
    return redirect('home')


def home(request):
    from .merchandising import homepage_context
    return render(request, 'core_app/home.html', homepage_context(request))


MARKETPLACE_COLLECTIONS = {
    'daily': ('Products of the day', 'Daily rotating selection of available products.'),
    'all': ('Browse products', 'Explore available marketplace inventory.'),
    'featured': ('Featured Products', 'Products selected for extra visibility on Market Day.'),
    'deals': ("Today's Deals", 'Current products with seller discounts.'),
    'fresh': ('Fresh From the Market', 'Recently listed products currently in stock.'),
    'popular': ('Well-stocked products', 'Available inventory worth discovering.'),
    'promoted': ('Promoted Products', 'Sponsored placements from Market Day sellers.'),
    'wholesale': ('Wholesale & Bulk Deals', 'Larger quantities for traders, restaurants and businesses.'),
    'made-in-ghana': ('Made in Ghana', 'Products from Ghanaian producers and businesses.'),
    'new': ('New on Market Day', 'Recently added marketplace products.'),
}


def _marketplace_products(request):
    from .merchandising import scoped_products
    return scoped_products(request)


def _apply_product_filters(request, products):
    query = request.GET.get('q', '').strip()[:120]
    market_id = request.GET.get('market', '').strip()
    sort = request.GET.get('sort', 'recommended')
    if query:
        products = products.filter(
            Q(name__icontains=query) | Q(catalog__name__icontains=query) | Q(catalog__aliases__icontains=query) | Q(description__icontains=query) |
            Q(store__name__icontains=query) | Q(store__market__name__icontains=query)
        )
    if market_id.isdigit():
        products = products.filter(store__market_id=int(market_id))
    category_id = request.GET.get('category', '').strip()
    if category_id.isdigit():
        products = products.filter(category_id=int(category_id))
    if request.GET.get('deals') == '1':
        products = products.filter(discount_price__gte=0, discount_price__lt=F('price'))
    if request.GET.get('ghana') == '1':
        products = products.filter(made_in_ghana=True)
    if request.GET.get('wholesale') == '1':
        products = products.filter(is_wholesale=True)
    if sort == 'price-low':
        products = products.annotate(effective_offer_price=Case(When(discount_price__gte=0, discount_price__lt=F('price'), then=F('discount_price')), default=F('price'))).order_by('effective_offer_price', '-created_at')
    elif sort == 'price-high':
        products = products.annotate(effective_offer_price=Case(When(discount_price__gte=0, discount_price__lt=F('price'), then=F('discount_price')), default=F('price'))).order_by('-effective_offer_price', '-created_at')
    elif sort == 'newest':
        products = products.order_by('-created_at')
    else:
        products = products.order_by('-featured', '-promoted', '-available_qty', '-created_at')
    return products, query, sort


def public_storefront(request, store_id):
    store = get_object_or_404(
        SellerStore.objects.select_related('seller', 'seller__user', 'market'),
        id=store_id,
        active=True,
        seller__active=True,
    )
    base_products = Product.objects.filter(
        store=store, active=True, available_qty__gt=0
    ).select_related('seller', 'seller__user', 'seller__user__profile', 'store', 'store__market', 'category', 'catalog')
    categories = (
        base_products.filter(category__isnull=False)
        .values('category_id', 'category__name')
        .distinct()
        .order_by('category__name')
    )
    products, query, sort = _apply_product_filters(request, base_products)
    return render(request, 'core_app/public_storefront.html', {
        'store': store,
        'seller': store.seller,
        'products': products,
        'categories': categories,
        'query': query,
        'sort': sort,
        'selected_category': request.GET.get('category', '').strip(),
        'deals': request.GET.get('deals') == '1',
        'ghana': request.GET.get('ghana') == '1',
        'wholesale': request.GET.get('wholesale') == '1',
        'result_count': products.count(),
    })


def product_collection(request, collection):
    if collection not in MARKETPLACE_COLLECTIONS:
        raise Http404
    products = _marketplace_products(request)
    if collection == 'daily':
        from .merchandising import daily_selection
        products = daily_selection(products)
    elif collection == 'featured':
        products = products.filter(featured=True)
    elif collection == 'deals':
        products = products.filter(discount_price__gte=0, discount_price__lt=F('price'))
    elif collection == 'promoted':
        products = products.filter(promoted=True)
    elif collection == 'wholesale':
        products = products.filter(is_wholesale=True)
    elif collection == 'made-in-ghana':
        products = products.filter(made_in_ghana=True)
    elif collection == 'popular':
        products = products.order_by('-available_qty', '-created_at')
    else:
        products = products.order_by('-created_at')
    collection_products_base = products
    collection_product_count = collection_products_base.count()
    collection_market_count = collection_products_base.values('store__market_id').distinct().count()
    collection_store_count = collection_products_base.values('store_id').distinct().count()
    collection_hero_product = collection_products_base.filter(catalog__image_approved=True).exclude(catalog__image='').order_by('-featured', '-created_at').first()
    products, query, sort = _apply_product_filters(request, collection_products_base)
    if collection == 'daily' and sort == 'recommended':
        products = daily_selection(products)
    title, subtitle = MARKETPLACE_COLLECTIONS[collection]
    return render(request, 'core_app/product_listing.html', {
        'page_title': title,
        'collection_product_count': collection_product_count,
        'collection_market_count': collection_market_count,
        'collection_store_count': collection_store_count,
        'collection_hero_product': collection_hero_product,
        'page_subtitle': subtitle,
        'products': products[:60],
        'markets': Market.objects.filter(active=True).order_by('name'),
        'query': query,
        'sort': sort,
        'collection': collection,
        'is_sponsored_collection': collection == 'promoted',
    })


def category_products(request, category_id):
    category = get_object_or_404(Category, id=category_id, active=True)
    category_products_base = _marketplace_products(request).filter(category=category)
    category_product_count = category_products_base.count()
    category_market_count = category_products_base.values('store__market_id').distinct().count()
    category_store_count = category_products_base.values('store_id').distinct().count()
    category_hero_product = category_products_base.filter(catalog__image_approved=True).exclude(catalog__image='').order_by('-featured', '-created_at').first()
    products, query, sort = _apply_product_filters(request, category_products_base)
    return render(request, 'core_app/product_listing.html', {
        'page_title': category.name,
        'page_subtitle': 'Browse available products in this category.',
        'products': products[:60],
        'category_product_count': category_product_count,
        'category_market_count': category_market_count,
        'category_store_count': category_store_count,
        'category_hero_product': category_hero_product,
        'markets': Market.objects.filter(active=True).order_by('name'),
        'query': query,
        'sort': sort,
        'category': category,
    })


@sensitive_post_parameters("password")
def login_view(request):
    if request.user.is_authenticated:
        return _redirect_authenticated_user(request.user)

    if request.method == 'POST':
        login_value = request.POST.get('username', '').strip(' ')
        password = request.POST.get('password', '')
        user = authenticate(request, username=login_value, password=password)
        if user:
            login(request, user)
            messages.success(request, f'Welcome back, {user.first_name or user.username}.')
            return _redirect_authenticated_user(user)
        messages.error(request, 'Invalid username/email or password.')
    return render(request, 'core_app/login.html')


@sensitive_post_parameters("password", "confirm_password")
def register_view(request):
    if request.user.is_authenticated:
        return _redirect_authenticated_user(request.user)

    form = RegistrationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and not allowed(request, "register", request.POST.get("email", "")):
        messages.error(request, "Account could not be created. Try again later.")
        return render(request, "core_app/register.html", {"form": RegistrationForm()})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=data["username"], email=data["email"], password=data["password"],
                    first_name=data["first_name"], last_name=data["last_name"],
                )
                # Only buyer self-service is permitted; personnel activation follows MD2.D.
                profile = user.profile
                profile.phone = data["phone"]
                profile.save(update_fields=["phone"])
                issue_challenge(user, profile, user.email, "verify", public_origin(request))
        except IntegrityError:
            # Validation is advisory; the database is the final concurrent arbiter.
            form.add_error(None, "Account could not be created. Check your identifiers and try again.")
        else:
            login(request, user)
            messages.success(request, "Account created. Check your email to verify your address.")
            return _redirect_authenticated_user(user)
    return render(request, "core_app/register.html", {"form": form, "errors": form.errors})


@login_required
@require_POST
def logout_view(request):
    logout(request)
    messages.success(request, 'You have been logged out.')
    return redirect('login')


@login_required
@require_POST
@transaction.atomic
def switch_workspace(request):
    lock_actor(request.user)
    role = request.POST.get("role", "")
    if role not in workspace_roles(request.user):
        messages.error(request, "Workspace is not available.")
        return redirect("profile")
    request.session[WORKSPACE_SESSION_KEY] = role
    record_audit(request.user, "identity.workspace.selected", request.user, reason=role)
    messages.success(request, "Workspace updated.")
    return redirect("profile")


@login_required
@sensitive_post_parameters("current_password")
def profile_view(request):
    if request.method == "POST":
        try:
            with transaction.atomic():
                # Revalidate the password and identity against the locked account.
                user = User.objects.select_for_update().get(pk=request.user.pk)
                profile = Profile.objects.select_for_update().get(user=user)
                form = AccountSettingsForm(request.POST, request.FILES, user=user)
                if form.is_valid():
                    data = form.cleaned_data
                    profile.refresh_from_db()
                    changing_email = data["email"] != user.email.strip().lower()
                    if changing_email and not allowed(request, "email-change", user.pk):
                        messages.error(request, "Unable to request email change. Try again later.")
                        return redirect("/accounts/profile/?view=settings")
                    for field in ("first_name", "last_name"):
                        setattr(user, field, data[field])
                    user.save(update_fields=["first_name", "last_name"])
                    if changing_email:
                        issue_challenge(user, profile, data["email"], "change", public_origin(request))
                        messages.info(request, "Confirm the new email address using the link sent to it. Your current email remains unchanged.")
                    profile.phone = data["phone"]
                    profile.theme_preference = data["theme_preference"]
                    fields = ["phone", "theme_preference"]
                    if data["profile_image"]:
                        profile.profile_image = data["profile_image"]
                        fields.append("profile_image")
                    profile.save(update_fields=fields)
                    messages.success(request, "Account information updated successfully.")
                else:
                    for errors in form.errors.values():
                        for error in errors:
                            messages.error(request, error)
        except IntegrityError:
            messages.error(request, "Account update could not be completed. Check your identifiers and try again.")
        return redirect("/accounts/profile/?view=settings")
    profile = request.user.profile
    from core_app.staff_mfa import eligible as staff_mfa_eligible
    from core_app.models import StaffMFA
    from core_app.grants import grants_for
    eligible = staff_mfa_eligible(request.user)
    return render(request, 'core_app/profile.html', {
        'profile': profile,
        'settings_view': request.GET.get('view') == 'settings',
        'email_verified': email_verified(request.user, profile),
        'staff_mfa_eligible': eligible,
        'staff_mfa_enabled': eligible and StaffMFA.objects.filter(user=request.user, enabled_at__isnull=False).exists(),
        'can_govern': grants_for(request.user, 'STAFF_GOVERNOR').filter(source='APPROVED', scope='GLOBAL').exists(),
    })


def market_detail(request, market_id):
    market = get_object_or_404(Market, id=market_id, active=True)
    products = Product.objects.filter(seller__market=market, active=True).select_related('seller', 'category')
    return render(request, 'core_app/market_detail.html', {'market': market, 'products': products})


def _save_location(request, geo):
    values = {f"current_{key}": geo[key] for key in ("city", "region", "country", "latitude", "longitude")}
    if request.user.is_authenticated:
        Profile.objects.filter(user=request.user).update(**values)
    # A manual selection replaces coordinates in both stores; never combine
    # a new city with a previous precise position.
    request.session.update({key: str(value) if isinstance(value, Decimal) else value for key, value in values.items()})


@require_POST
def location_update(request):
    try:
        coordinates = []
        for name, bound in (("latitude", 90), ("longitude", 180)):
            raw = request.POST.get(name, "")
            if len(raw) > 32:
                raise ValueError
            value = Decimal(raw)
            if not value.is_finite() or value < -bound or value > bound:
                raise ValueError
            coordinates.append(value.quantize(Decimal("0.000001")))
    except (DecimalException, ValueError):
        return JsonResponse({"error": "Enter valid location coordinates."}, status=400)
    geo = reverse_geocode_coordinates(*coordinates)
    if not geo["city"] or geo["city"] == "Unknown Location":
        return JsonResponse({"error": "Location unavailable. Enter your city manually."}, status=503)
    for field in ("city", "region", "country"):
        geo[field] = str(geo[field] or "")[:120]
    _save_location(request, geo)
    response = JsonResponse(geo)
    response["Cache-Control"] = "private, no-store"
    return response


@require_POST
def manual_location_update(request):
    geo = {key: request.POST.get(key, "").strip() for key in ("city", "region", "country")}
    if not geo["city"] or any(len(value) > 120 for value in geo.values()):
        return JsonResponse({"error": "Enter a city and use at most 120 characters per field."}, status=400)
    geo.update(latitude=None, longitude=None)
    _save_location(request, geo)
    response = JsonResponse(geo)
    response["Cache-Control"] = "private, no-store"
    return response
