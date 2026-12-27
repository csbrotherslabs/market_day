from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.db.models import Case, F, Q, Sum, Value, When, IntegerField
from core_app.decorators import role_required
from core_app.policies import seller_products, seller_stores, scoped_grants
from core_app.grants import lock_actor
from core_app.catalog_policy import eligible_catalog, eligible_stores, legacy_candidates, associate_legacy_offer
from django.core.exceptions import PermissionDenied
from core_app.measurements import measurement, offer_measurement, inventory_quantity
from core_app.ordering import seller_transition
from core_app.inventory import require_stock_revision, set_seller_stock, pending_reservations
from core_app.services import (validate_offer_prices, set_seller_offer_prices, record_audit,
                               create_seller_offer, require_price_revision)
from django.views.decorators.cache import never_cache
from .workspace import inventory, stock_metrics, orders_for, order_metrics, stores_for, page_context, OPEN, commercial_inventory, history_context, order_queue_metrics, seller_order_filters, search_seller_orders, seller_order_previews, SELLER_ORDER_FILTERS, EXCEPTIONS
from django.core.exceptions import ValidationError
from django.db import transaction
from core_app.discovery import bounded_id, normalize_query, search_offers
from core_app.models import Category, Market, Order, Product, SellerProfile, SellerStore, CatalogProduct, OrderItem


STORE_TEMPLATES = {
    'fresh_simple': {
        'name': 'Fresh & Simple',
        'badge': 'Most Popular',
        'complexity': 'Simple',
        'description': 'A clean, modern storefront focused on freshness and easy shopping.',
        'features': ['Hero banner + logo', 'Product grid', 'Category menu', 'Store information'],
        'required_fields': ['tagline'],
    },
    'boutique': {
        'name': 'Boutique',
        'badge': 'Brand Focused',
        'complexity': 'Moderate',
        'description': 'A polished storefront for specialty foods, spices, herbs, and distinctive brands.',
        'features': ['Hero banner + logo', 'Featured categories', 'About section', 'Contact information'],
        'required_fields': ['tagline', 'about_story', 'contact_phone'],
    },
    'story_impact': {
        'name': 'Story & Impact',
        'badge': 'Community',
        'complexity': 'Moderate',
        'description': 'Tell your story, mission, and community impact while showcasing your products.',
        'features': ['Hero banner + logo', 'Our story section', 'Product categories', 'Impact information'],
        'required_fields': ['tagline', 'about_story', 'impact_statement', 'contact_phone'],
    },
    'modern_market': {
        'name': 'Modern Market',
        'badge': 'Feature Rich',
        'complexity': 'Advanced',
        'description': 'A versatile storefront with promotions, featured products, and stronger merchandising.',
        'features': ['Hero banner + logo', 'Promotions section', 'Category showcase', 'Featured products'],
        'required_fields': ['tagline', 'promotion_text', 'featured_category', 'contact_phone'],
    },
    'premium_showcase': {
        'name': 'Premium Showcase',
        'badge': 'Premium',
        'complexity': 'Advanced',
        'description': 'A premium presentation for established sellers who want deeper brand storytelling.',
        'features': ['Hero banner + logo', 'Featured collections', 'Customer trust section', 'Brand story'],
        'required_fields': ['tagline', 'about_story', 'featured_collection', 'quality_promise', 'contact_phone'],
    },
    'creative_unique': {
        'name': 'Creative & Unique',
        'badge': 'Most Customizable',
        'complexity': 'Expert',
        'description': 'A visually rich storefront with flexible storytelling and custom merchandising areas.',
        'features': ['Hero banner + logo', 'Gallery / highlights', 'Custom headline', 'About / story section'],
        'required_fields': ['tagline', 'custom_headline', 'about_story', 'gallery_intro', 'contact_phone', 'social_handle'],
    },
}

STORE_FIELD_LABELS = {
    'tagline': 'Store tagline',
    'about_story': 'About your store / brand story',
    'impact_statement': 'Community impact statement',
    'promotion_text': 'Promotion message',
    'featured_category': 'Featured category',
    'featured_collection': 'Featured collection title',
    'quality_promise': 'Quality promise',
    'custom_headline': 'Custom hero headline',
    'gallery_intro': 'Gallery / highlights introduction',
    'contact_phone': 'Customer contact phone',
    'social_handle': 'Social media handle',
}


def _get_seller_profile(user):
    profile, created = SellerProfile.objects.get_or_create(user=user)
    return profile


def _store_form_context(store=None, selected_template='', markets=None, errors=None, form_values=None):
    template = STORE_TEMPLATES.get(selected_template)
    return {
        'store': store,
        'markets': markets or Market.objects.filter(active=True),
        'store_templates': STORE_TEMPLATES,
        'selected_template_key': selected_template,
        'selected_template': template,
        'errors': errors or {},
        'form_values': form_values or {},
        'field_labels': STORE_FIELD_LABELS,
    }


def _merged_store_values(store, posted=None):
    values = dict(store.template_data or {})
    if posted is not None:
        for field in STORE_FIELD_LABELS:
            if field in posted:
                values[field] = posted.get(field, '').strip()
    return values


@login_required
@role_required(['SELLER'])
@never_cache
def dashboard(request):
    seller = _get_seller_profile(request.user)
    if not seller.active:
        raise PermissionDenied
    products = inventory(seller)
    orders = orders_for(seller)
    stores = stores_for(seller)
    return render(request, "sellers_app/dashboard.html", {
        "stock": stock_metrics(products), "metrics": order_metrics(orders),
        "alerts": commercial_inventory(products.filter(stock_state__in=("Low stock", "Out of stock"))).select_related("catalog", "store").order_by("stock_state", "name", "pk")[:6],
        "orders": seller_order_previews(orders.filter(status__in=OPEN).filter(
            Q(seller_group_stage__in=("PENDING", "CONFIRMED")) |
            Q(seller_decomposition_version=0, pending__gt=0) |
            Q(seller_decomposition_version=0, confirmed__gt=0)), seller)[:6],
        "stores": stores[:4], "store_count": stores.count(),
    })


@login_required
@role_required(["SELLER"])
@never_cache
def store_list(request):
    seller = _get_seller_profile(request.user)
    return render(request, "sellers_app/stores.html", page_context(request, stores_for(seller), 12))


@login_required
@role_required(['SELLER'])
@transaction.atomic
@never_cache
def store_setup(request, store_id=None):
    if request.method == "POST":
        lock_actor(request.user)
        if not scoped_grants(request.user, "SELLER").filter(scope="OWNED").exists():
            raise PermissionDenied
    seller_profile = _get_seller_profile(request.user)
    if not seller_profile.active:
        raise PermissionDenied
    store = None
    if store_id is not None:
        rows = seller_stores(request.user)
        if request.method == "POST":
            rows = rows.select_for_update(of=("self",), no_key=True)
        store = get_object_or_404(rows, id=store_id)

    markets = Market.objects.filter(active=True).order_by('name')
    selected_template = (
        request.POST.get('template_key', '').strip()
        if request.method == 'POST'
        else request.GET.get('template', '').strip()
    )
    if store and not selected_template:
        selected_template = store.template_key or 'fresh_simple'

    if store is None and request.method == 'GET' and selected_template not in STORE_TEMPLATES:
        return render(request, 'sellers_app/store_setup.html', _store_form_context(
            store=store,
            selected_template='',
            markets=markets,
        ))

    if selected_template not in STORE_TEMPLATES:
        messages.error(request, 'Select a valid store design.')
        return render(request, 'sellers_app/store_setup.html', _store_form_context(
            store=store,
            selected_template='',
            markets=markets,
        ))

    template_config = STORE_TEMPLATES[selected_template]

    if request.method == 'POST':
        form_values = {
            'name': request.POST.get('name', '').strip(),
            'market': request.POST.get('market', '').strip(),
            'stall_number': request.POST.get('stall_number', '').strip(),
            'description': request.POST.get('description', '').strip(),
        }
        for field in STORE_FIELD_LABELS:
            form_values[field] = request.POST.get(field, '').strip()

        errors = {}
        if not form_values['name']:
            errors['name'] = 'Store name is required.'
        if not form_values['market']:
            errors['market'] = 'Market is required.'
        elif not form_values['market'].isascii() or not form_values['market'].isdigit() or len(form_values['market']) > 18 or not markets.filter(id=form_values['market']).exists():
            errors['market'] = 'Select a valid active market.'
        if store and "market" not in errors and str(store.market_id) != form_values["market"]:
            # Store lock precedes its offer locks, matching checkout. No new reservation
            # can sneak between this check and market update.
            list(Product.objects.filter(store=store).order_by("pk").select_for_update(of=("self",)).values_list("pk", flat=True))
            if pending_reservations(product__store=store).exists():
                errors["market"] = "Cannot move a store with outstanding reservations."
        if not form_values['description']:
            errors['description'] = 'Store description is required.'

        for field in template_config['required_fields']:
            if not form_values.get(field):
                errors[field] = f'{STORE_FIELD_LABELS[field]} is required for this design.'

        if store is None and not request.FILES.get('store_image'):
            errors['store_image'] = 'A hero/banner image is required.'
        if store is None and not request.FILES.get('logo_image'):
            errors['logo_image'] = 'A store logo is required.'

        if errors:
            messages.error(request, 'Complete all required fields before creating your store.')
            return render(request, 'sellers_app/store_setup.html', _store_form_context(
                store=store,
                selected_template=selected_template,
                markets=markets,
                errors=errors,
                form_values=form_values,
            ))

        if store is None:
            store = SellerStore(seller=seller_profile)

        store.market_id = form_values['market']
        store.name = form_values['name']
        store.stall_number = form_values['stall_number']
        store.description = form_values['description']
        store.template_key = selected_template
        store.template_data = {
            field: form_values.get(field, '')
            for field in STORE_FIELD_LABELS
            if form_values.get(field, '')
        }
        store.active = request.POST.get('active') == 'on' if store.pk else True
        if request.FILES.get('store_image'):
            store.store_image = request.FILES['store_image']
        if request.FILES.get('logo_image'):
            store.logo_image = request.FILES['logo_image']
        store.save()

        messages.success(request, f'{store.name} was saved with the {template_config["name"]} design.')
        return redirect('seller_dashboard')

    form_values = {}
    if store:
        form_values = {
            'name': store.name,
            'market': str(store.market_id or ''),
            'stall_number': store.stall_number,
            'description': store.description,
            **(store.template_data or {}),
        }

    return render(request, 'sellers_app/store_setup.html', _store_form_context(
        store=store,
        selected_template=selected_template,
        markets=markets,
        form_values=form_values,
    ))


@login_required
@role_required(['SELLER'])
@never_cache
def change_store_design(request, store_id):
    seller_profile = _get_seller_profile(request.user)
    store = get_object_or_404(seller_stores(request.user), id=store_id)
    current_key = store.template_key or 'fresh_simple'

    selected_key = (
        request.POST.get('template_key', '').strip()
        if request.method == 'POST'
        else request.GET.get('template', '').strip()
    )

    if request.method == 'GET' and not selected_key:
        return render(request, 'sellers_app/change_store_design.html', {
            'store': store,
            'store_templates': STORE_TEMPLATES,
            'current_template_key': current_key,
            'current_template': STORE_TEMPLATES.get(current_key, STORE_TEMPLATES['fresh_simple']),
            'selected_template_key': '',
            'selected_template': None,
            'field_labels': STORE_FIELD_LABELS,
            'form_values': store.template_data or {},
            'errors': {},
        })

    if selected_key not in STORE_TEMPLATES:
        messages.error(request, 'Select a valid store design.')
        return redirect('seller_store_change_design', store_id=store.id)

    selected_template = STORE_TEMPLATES[selected_key]
    form_values = _merged_store_values(store, request.POST if request.method == 'POST' else None)
    missing_fields = [f for f in selected_template['required_fields'] if not form_values.get(f)]
    errors = {}

    if request.method == 'POST':
        for field in selected_template['required_fields']:
            if not form_values.get(field):
                errors[field] = f'{STORE_FIELD_LABELS[field]} is required for this design.'

        if not store.store_image and not request.FILES.get('store_image'):
            errors['store_image'] = 'A hero/banner image is required for this design.'
        if not store.logo_image and not request.FILES.get('logo_image'):
            errors['logo_image'] = 'A store logo is required for this design.'

        if errors:
            messages.error(request, 'Complete the missing requirements before publishing the new design.')
            missing_fields = [f for f in selected_template['required_fields'] if errors.get(f)]
        else:
            existing_data = dict(store.template_data or {})
            for field in STORE_FIELD_LABELS:
                value = form_values.get(field, '')
                if value:
                    existing_data[field] = value
            store.template_data = existing_data
            store.template_key = selected_key
            if request.FILES.get('store_image'):
                store.store_image = request.FILES['store_image']
            if request.FILES.get('logo_image'):
                store.logo_image = request.FILES['logo_image']
            store.save(update_fields=['template_data', 'template_key', 'store_image', 'logo_image'])
            messages.success(request, f'{store.name} is now using the {selected_template["name"]} design.')
            return redirect('seller_dashboard')

    return render(request, 'sellers_app/change_store_design.html', {
        'store': store,
        'store_templates': STORE_TEMPLATES,
        'current_template_key': current_key,
        'current_template': STORE_TEMPLATES.get(current_key, STORE_TEMPLATES['fresh_simple']),
        'selected_template_key': selected_key,
        'selected_template': selected_template,
        'field_labels': STORE_FIELD_LABELS,
        'form_values': form_values,
        'missing_fields': missing_fields,
        'errors': errors,
    })


@login_required
@role_required(['SELLER'])
@never_cache
def product_list(request):
    seller = _get_seller_profile(request.user)
    if not seller.active:
        raise PermissionDenied
    base = inventory(seller)
    products = commercial_inventory(base).select_related("store", "store__market", "category", "catalog")
    query = normalize_query(request.GET.get("q", ""))[:100]
    store_id = request.GET.get("store", "")
    status = request.GET.get("status", "all")
    sort = request.GET.get("sort", "newest")
    errors = []
    if query:
        products = search_offers(products, query)
    if store_id:
        parsed = bounded_id(store_id)
        if parsed is None or not seller_stores(request.user).filter(pk=parsed).exists():
            errors.append("Select one of your stores.")
            products = products.none()
            store_id = ""
        else:
            products = products.filter(store_id=parsed)
            store_id = str(parsed)
    if status == "active":
        products = products.filter(active=True)
    elif status in ("out", "low", "inactive"):
        products = products.filter(stock_state={"out":"Out of stock","low":"Low stock","inactive":"Inactive"}[status])
    elif status == "discounted":
        products = products.filter(active=True, discount_price__gte=0, discount_price__lt=F("price"))
    elif status == "unmapped":
        products = products.filter(catalog__isnull=True)
    elif status == "reserved":
        products = products.filter(Q(reserved__gt=0) | Q(reservation_review=True))
    elif status != "all":
        status = "all"
    products = products.annotate(stock_priority=Case(
        When(stock_state="Out of stock", then=Value(0)), When(stock_state="Low stock", then=Value(1)),
        When(stock_state="In stock", then=Value(2)), default=Value(3), output_field=IntegerField()))
    sorts = {"name": ("name", "pk"), "price-low": ("current_price", "pk"), "price-high": ("-current_price", "pk"),
             "stock-low": ("stock_priority", "name", "pk"), "newest": ("-created_at", "-pk")}
    sort = sort if sort in sorts else "newest"
    products = products.order_by(*sorts[sort])
    from django.http import QueryDict
    params = QueryDict(mutable=True)
    params.update({"q": query, "store": store_id, "status": status, "sort": sort})
    return render(request, "sellers_app/products.html", {
        **page_context(request, products), "page_query": params.urlencode(), "stock": stock_metrics(base),
        "stores": stores_for(seller), "query": query, "selected_store": store_id, "status": status, "sort": sort,
        "filter_errors": errors,
    })


@login_required
@role_required(['SELLER'])
@transaction.atomic
@never_cache
def add_product(request):
    if request.method == 'POST':
        lock_actor(request.user)
        if not scoped_grants(request.user, "SELLER").filter(scope="OWNED").exists():
            raise PermissionDenied
    seller_profile = _get_seller_profile(request.user)
    if not seller_profile.active:
        raise PermissionDenied
    stores = eligible_stores().filter(seller=seller_profile).select_related('market').order_by('name')

    if request.method == 'POST':
        catalog_id = request.POST.get('catalog', '')
        catalog = eligible_catalog().select_for_update(of=("self",)).filter(pk=catalog_id).first() if catalog_id.isascii() and catalog_id.isdigit() and len(catalog_id) <= 18 else None
        price = request.POST.get('price', '').strip()
        available_qty = request.POST.get('available_qty', '0').strip()
        description = request.POST.get('description', '').strip()
        store_id = request.POST.get('store') or None

        store = eligible_stores().filter(id=store_id, seller=seller_profile).first() if store_id and str(store_id).isascii() and str(store_id).isdigit() and len(str(store_id)) <= 18 else None
        if not stores.exists():
            messages.error(request, 'Create a store before adding products.')
        elif not store:
            messages.error(request, 'Select one of your stores.')
        elif not catalog or not price or request.FILES:
            messages.error(request, 'Select an approved catalog product and enter a price. Custom images are not accepted.')
        else:
            try:
                parsed_price, discount = validate_offer_prices(price, request.POST.get("discount_price"))
                parsed_qty = inventory_quantity(available_qty or "0", measurement(catalog.unit, catalog.code))
            except (InvalidOperation, ValueError, ValidationError) as exc:
                messages.error(request, str(exc) if isinstance(exc, (ValueError, ValidationError)) else 'Enter valid price and inventory quantities.')
            else:
                product = Product(
                    seller=seller_profile,
                    store=store,
                    catalog=catalog,
                    category=catalog.category,
                    name=catalog.name,
                    description=description,
                    price=parsed_price,
                    discount_price=discount,
                    unit=catalog.unit,
                    available_qty=parsed_qty,
                    active=True,
                )
                create_seller_offer(request.user, product)
                messages.success(request, f'Product added to {store.name}.')
                return redirect('seller_products')

    catalog_products = list(eligible_catalog().select_related("category").order_by("name", "pk"))
    for item in catalog_products:
        rule = measurement(item.unit, item.code)
        item.purchase_minimum = rule.minimum
        item.purchase_increment = rule.increment
    return render(request, 'sellers_app/add_product.html', {
        'catalog_products': catalog_products, 'stores': stores,
        'values': {key: request.POST.get(key, '') for key in ('store','catalog','price','discount_price','available_qty','description')} if request.method == 'POST' else {'available_qty': '0'},
    })


@login_required
@role_required(['SELLER'])
@transaction.atomic
@never_cache
def edit_product(request, product_id):
    if request.method == 'POST':
        lock_actor(request.user)
        if not scoped_grants(request.user, "SELLER").filter(scope="OWNED").exists():
            raise PermissionDenied
    seller_profile = _get_seller_profile(request.user)
    if not seller_profile.active:
        raise PermissionDenied
    products = seller_products(request.user).select_related("catalog", "store", "category")
    if request.method == "POST":
        products = products.select_for_update(of=("self",))
    product = get_object_or_404(products, id=product_id)
    categories = Category.objects.filter(active=True)
    stores = eligible_stores().filter(seller=seller_profile).select_related('market').order_by('name')

    if request.method == 'POST':
        if request.POST.get("action") == "associate_catalog":
            catalog_id = request.POST.get("catalog", "")
            try:
                if request.FILES or not catalog_id.isascii() or not catalog_id.isdigit() or len(catalog_id) > 18:
                    raise ValueError("Choose a valid catalog identity.")
                associate_legacy_offer(request.user, product.pk, catalog_id)
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Catalog identity associated. Price and stock are unchanged.")
            return redirect("edit_product", product_id=product.pk)
        store_id = request.POST.get('store') or None
        store = eligible_stores().filter(id=store_id, seller=seller_profile).first() if store_id and str(store_id).isascii() and str(store_id).isdigit() and len(str(store_id)) <= 18 else None
        if request.FILES:
            messages.error(request, 'Custom product images are not accepted.')
        elif not store:
            messages.error(request, 'Select one of your stores.')
        else:
            try:
                require_price_revision(product, request.POST.get("price_revision"))
                parsed_price, discount = validate_offer_prices(request.POST.get("price", product.price), request.POST.get("discount_price", product.discount_price))
                if product.catalog_id and request.POST.get("active") == "on" and not eligible_catalog().filter(
                        pk=product.catalog_id, unit=product.unit, category_id=product.category_id).exists():
                    raise ValueError("Catalog identity is unavailable or inconsistent. Deactivate the listing and contact support.")
                rule = offer_measurement(product)
                parsed_qty = inventory_quantity(request.POST.get("available_qty", product.available_qty), rule)
                require_stock_revision(product, request.POST.get("stock_revision"), request.POST.get("stock_before"))
                if store.pk != product.store_id and pending_reservations(product=product).exists():
                    raise ValueError("Cannot move stock with a pending reservation.")
            except (InvalidOperation, ValueError, ValidationError) as exc:
                messages.error(request, str(exc) if isinstance(exc, (ValueError, ValidationError)) else 'Enter valid price and inventory quantities.')
            else:
                try:
                    with transaction.atomic():
                        if product.store_id != store.pk or product.active != (request.POST.get("active") == "on"):
                            record_audit(request.user, "product.listing.updated", product)
                        product.store = store
                        product.description = request.POST.get('description', product.description).strip()
                        product.active = request.POST.get('active') == 'on'
                        product.save(update_fields=["store", "description", "active"])
                        set_seller_stock(request.user, product.pk, parsed_qty, expected_revision=request.POST.get("stock_revision"),
                                         expected_qty=request.POST.get("stock_before"))
                        set_seller_offer_prices(request.user, product.pk, parsed_price, discount,
                                                expected_revision=request.POST.get("price_revision"))
                except (ValidationError, ValueError) as exc:
                    messages.error(request, str(exc))
                    product.refresh_from_db()
                else:
                    messages.success(request, 'Product updated successfully.')
                    return redirect('seller_products')

    return render(request, 'sellers_app/edit_product.html', {
        'product': product,
        **history_context(product),
        'pending_qty': pending_reservations(product=product, seller=product.seller, unit_snapshot=product.unit).aggregate(total=Sum('reserved_qty'))['total'] or Decimal('0'),
        'reservation_review': pending_reservations(product=product, seller=product.seller).exclude(unit_snapshot=product.unit).exists(),
        'stock_step': '0.001' if product.unit in ('kg', 'litre') else '1',
        'categories': categories,
        'legacy_candidates': legacy_candidates(product) if not product.catalog_id and not OrderItem.objects.filter(product=product).exists() else [],
        'stores': stores,
    })


@login_required
@role_required(['SELLER'])
@never_cache
def order_list(request):
    seller = _get_seller_profile(request.user)
    if not seller.active:
        raise PermissionDenied
    orders = orders_for(seller)
    status = request.GET.get("status", "all")
    if status not in SELLER_ORDER_FILTERS:
        status = "all"
    search = request.GET.get("q", "").strip()[:100]
    selected = search_seller_orders(seller_order_filters(orders, status), seller, search)
    return render(request, "sellers_app/orders.html", {
        **page_context(request, seller_order_previews(selected, seller)),
        "status": status, "search": search, "filters": SELLER_ORDER_FILTERS,
        "metrics": order_queue_metrics(orders),
    })


@login_required
@role_required(['SELLER'])
@transaction.atomic
@never_cache
def order_detail(request, order_id):
    if request.method == "POST":
        lock_actor(request.user)
        if not scoped_grants(request.user, "SELLER").filter(scope="OWNED").exists():
            raise PermissionDenied
    seller_profile = _get_seller_profile(request.user)
    if not seller_profile.active:
        raise PermissionDenied
    orders = Order.objects.filter(pk__in=Order.objects.filter(items__seller=seller_profile).values("pk"))
    if request.method == "POST":
        orders = orders.select_for_update()
    order = get_object_or_404(orders, pk=order_id)
    if request.method == "POST":
        # New forms carry the master revision and the seller's own stage. The
        # existing command remains authoritative and old clients remain compatible.
        expected_revision = request.POST.get("expected_revision")
        expected_stage = request.POST.get("expected_stage")
        if expected_revision is not None and expected_revision != str(order.lifecycle_revision):
            messages.error(request, "Order changed. Reload and review before taking action.")
            return redirect("seller_order_detail", order_id=order.pk)
        if expected_stage is not None:
            actual_stage = order.seller_orders.filter(seller=seller_profile).values_list("stage", flat=True).first()
            if actual_stage != expected_stage:
                messages.error(request, "Your preparation stage changed. Review the current order.")
                return redirect("seller_order_detail", order_id=order.pk)
        try:
            with transaction.atomic():
                changed = seller_transition(order, seller_profile, request.POST.get("action"), actor=request.user)
                if changed:
                    record_audit(request.user, "order.seller.transition", order)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Order updated.")
        return redirect("seller_order_detail", order_id=order.pk)
    group = None
    own_items = order.items.filter(seller=seller_profile)
    if order.seller_decomposition_version:
        group = order.seller_orders.filter(seller=seller_profile).first()
    # Every displayed line is scoped to this seller even if a recorded group
    # is incomplete. An inconsistent group disables actions, never widens scope.
    items = list(own_items.select_related("product", "product__catalog").order_by("pk"))
    open_order = order.status in OPEN
    pending = any(item.seller_stage == "PENDING" for item in items)
    group_consistent = (not order.seller_decomposition_version or (
        group is not None and bool(items) and group.subtotal == sum(
            (item.line_total for item in items), Decimal("0")) and
        all(item.seller_order_id == group.pk for item in items) and
        (group.stage == "CANCELLED" or all(item.seller_stage == group.stage for item in items))))
    from core_app.payments.checkout import funded
    payment_verified = bool(order.financial_version and funded(order))
    can_act = open_order and group_consistent and (not order.financial_version or payment_verified)
    own_stage = group.stage if group else ("PENDING" if pending else
        "CONFIRMED" if any(item.seller_stage == "CONFIRMED" for item in items) else "READY")
    from core_app.procurement_workspace import party_progress
    procurement_progress=party_progress(order,seller_id=seller_profile.pk)
    from core_app.fulfillment_workspace import party_progress as fulfillment_progress
    return render(request, "sellers_app/order_detail.html", {
        "procurement_progress":procurement_progress,
        "fulfillment_progress":fulfillment_progress(order),
        "order": order, "seller_items": items, "seller_group": group, "payment_verified": payment_verified,
        "incoming": seller_order_filters(orders_for(seller_profile), "incoming").exclude(
            pk=order.pk).values("pk", "created_at")[:5],
        "own_value": group.subtotal if group else sum((item.line_total for item in items), Decimal("0")),
        "can_confirm": can_act and (group.stage == "PENDING" if group else pending),
        "can_handoff": can_act and (group.stage == "CONFIRMED" if group else ((not pending or order.status == "SELLER_CONFIRMED") and any(item.seller_stage != "READY" for item in items))),
        "can_cancel": can_act and not order.procurement_version and not order.items.exclude(seller=seller_profile).exists(),
        "own_stage": own_stage, "group_consistent": group_consistent, "is_exception": order.status in EXCEPTIONS,
        "can_contact_operations": order.status in EXCEPTIONS or not group_consistent,
    })

