from core_app.catalog_policy import eligible_offers, eligible_stores, ghana_markets, eligible_catalog
from core_app.discovery import (bounded_id, category_options, effective_price_expression, filters, filter_context, normalize_query, paginate, summary, store_options)
from core_app.merchandising import scoped_markets, location
from decimal import Decimal, DecimalException
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction, models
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
from .geo_discovery import reverse_geocode_coordinates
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


def _listing(request, base, *, collection=None, category=None, market=None):
    products, values, errors = filters(request, base, daily=collection == "daily")
    if values["sort"] == "recommended" and not values["q"]:
        if collection in ("fresh", "new"):
            products = products.order_by("-created_at", "pk")
        elif collection == "popular":
            products = products.order_by("-available_qty", "-created_at", "pk")
    stats = summary(products)
    page = paginate(request, products, values, total=stats["total"])
    # One query for the hero, three aggregate counts in one statement.
    hero = products.filter(catalog__image_approved=True).exclude(catalog__image="").order_by("-featured", "-created_at", "pk").first()
    title, subtitle = MARKETPLACE_COLLECTIONS[collection] if collection else (
        (category.name, "Browse available products in this category.") if category else
        (market.name, f"{market.city} · {market.region}"))
    return render(request, "core_app/product_listing.html", {
        **page, **filter_context(values, errors), "page_title": title, "page_subtitle": subtitle,
        "collection": collection, "category": category, "market": market,
        "collection_product_count": stats["total"], "collection_market_count": stats["markets"],
        "collection_store_count": stats["stores"], "collection_hero_product": hero,
        "category_product_count": stats["total"], "category_market_count": stats["markets"],
        "category_store_count": stats["stores"], "category_hero_product": hero,
        "markets": scoped_markets(request).order_by("name", "pk")[:100] if not market else [],
        "categories": category_options(base) if not category else [],
        "stores": store_options(base) if market else [],
        "comparison_enabled": True, "comparison_market": market.pk if market else values.get("market", ""),
        "is_sponsored_collection": collection == "promoted",
    })


def public_storefront(request, store_id):
    store = get_object_or_404(eligible_stores().select_related("seller", "seller__user", "seller__user__profile", "market"), id=store_id)
    base = eligible_offers().filter(store=store)
    products, values, errors = filters(request, base)
    return render(request, "core_app/public_storefront.html", {
        **paginate(request, products, values), **filter_context(values, errors),
        "store": store, "seller": store.seller, "categories": category_options(base),
        "comparison_enabled": True, "comparison_market": store.market_id,
    })


def product_collection(request, collection):
    if collection not in MARKETPLACE_COLLECTIONS:
        raise Http404
    products = _marketplace_products(request)
    if collection in ("featured", "promoted"):
        products = products.filter(**{collection: True})
    elif collection == "deals":
        products = products.filter(discount_price__gte=0, discount_price__lt=F("price"))
    elif collection == "wholesale":
        products = products.filter(is_wholesale=True)
    elif collection == "made-in-ghana":
        products = products.filter(made_in_ghana=True)
    return _listing(request, products, collection=collection)


def category_products(request, category_id):
    category = get_object_or_404(Category, id=category_id, active=True)
    return _listing(request, _marketplace_products(request).filter(category=category), category=category)


def compare_products(request, catalog_id):
    catalog = get_object_or_404(eligible_catalog().select_related("category"), pk=catalog_id)
    market = None
    market_raw = request.GET.get("market", "")
    if market_raw:
        market_id = bounded_id(market_raw)
        if market_id is None:
            raise Http404
        market = get_object_or_404(ghana_markets(), pk=market_id)
    # A direct chosen Ghana market is explicit browsing; otherwise use location scope.
    base = eligible_offers().filter(store__market=market) if market else _marketplace_products(request)
    base = base.filter(catalog=catalog, unit=catalog.unit)
    products, values, errors = filters(request, base, comparison=True)
    comparison = products.annotate(comparison_price=effective_price_expression()).aggregate(
        offers=models.Count("pk"), shops=models.Count("store_id", distinct=True),
        lowest=models.Min("comparison_price"), highest=models.Max("comparison_price"))
    return render(request, "core_app/compare_products.html", {
        **paginate(request, products, values, total=comparison["offers"]), **filter_context(values, errors),
        "comparison": comparison, "catalog": catalog, "market": market, "comparison_enabled": False, "comparison_view": True,
        "comparison_market": market.pk if market else "",
    })


def market_directory(request):
    all_markets = request.GET.get("scope") == "all"
    base = ghana_markets() if all_markets else scoped_markets(request)
    query = normalize_query(request.GET.get("q", ""))
    if query:
        base = base.filter(Q(name__icontains=query) | Q(city__icontains=query) | Q(region__icontains=query))
    available = eligible_offers().filter(store__market_id=models.OuterRef("pk"))
    base = base.annotate(has_offers=models.Exists(available))
    from core_app.geo_discovery import rank_markets, request_nearby_ids
    base = base.order_by("name", "pk") if all_markets else rank_markets(request,base)
    page = paginate(request, base, {"scope": "all" if all_markets else "local", "q": query})
    return render(request, "core_app/market_directory.html", {**page, "query": query, "all_markets": all_markets, "selected_location": location(request), "nearby_mode": not all_markets and request_nearby_ids(request) is not None})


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
    from core_app.communications.otp import otp_enabled
    return render(request, 'core_app/login.html', {'phone_otp': otp_enabled()})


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
            login(request, user, backend="core_app.auth_backends.UsernameOrEmailBackend")
            messages.success(request, "Account created. Check your email to verify your address.")
            return _redirect_authenticated_user(user)
    from core_app.communications.phone_identity import enabled as phone_enabled
    return render(request, "core_app/register.html", {"form": form, "errors": form.errors, "phone_preview": phone_enabled()})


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
    from core_app.communications.phone_identity import enabled as phone_enabled, eligible as phone_eligible
    from core_app.communications.notifications import enabled as notifications_enabled
    return render(request, 'core_app/profile.html', {
        'profile': profile,
        'phone_preview': phone_enabled() and phone_eligible(request.user),
        'notification_preview': notifications_enabled(),
        'settings_view': request.GET.get('view') == 'settings',
        'email_verified': email_verified(request.user, profile),
        'staff_mfa_eligible': eligible,
        'staff_mfa_enabled': eligible and StaffMFA.objects.filter(user=request.user, enabled_at__isnull=False).exists(),
        'can_govern': grants_for(request.user, 'STAFF_GOVERNOR').filter(source='APPROVED', scope='GLOBAL').exists(),
    })


def market_detail(request, market_id):
    market = get_object_or_404(ghana_markets(), id=market_id)
    return _listing(request, eligible_offers().filter(store__market=market), market=market)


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
    reference = geo.pop("reference_market", None)
    request.session.pop("md7_shopping_point", None)
    if reference:
        from core_app.models import GeoLocation
        point = GeoLocation.objects.filter(kind="MARKET", market_id=reference, country_id="GH").first()
        if point:
            request.session["md7_shopping_point"] = [str(point.latitude), str(point.longitude)]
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
    request.session.pop("md7_shopping_point", None)
    _save_location(request, geo)
    response = JsonResponse(geo)
    response["Cache-Control"] = "private, no-store"
    return response
