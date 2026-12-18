from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.db.models import Q
from core_app.decorators import role_required
from core_app.policies import seller_products, seller_stores
from core_app.measurements import measurement, offer_measurement, inventory_quantity
from core_app.ordering import seller_transition
from core_app.services import validate_price, set_seller_price, record_audit
from django.core.exceptions import ValidationError
from django.db import transaction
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
def dashboard(request):
    seller_profile = _get_seller_profile(request.user)
    stores = SellerStore.objects.filter(seller=seller_profile).select_related('market').order_by('name')
    products = Product.objects.filter(seller=seller_profile).select_related('store')[:6]
    orders = Order.objects.filter(items__seller=seller_profile).distinct()[:8]
    return render(request, 'sellers_app/dashboard.html', {
        'seller_profile': seller_profile,
        'stores': stores,
        'products': products,
        'orders': orders,
        'store_templates': STORE_TEMPLATES,
    })


@login_required
@role_required(['SELLER'])
def store_setup(request, store_id=None):
    seller_profile = _get_seller_profile(request.user)
    store = None
    if store_id is not None:
        store = get_object_or_404(seller_stores(request.user), id=store_id)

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
        elif not markets.filter(id=form_values['market']).exists():
            errors['market'] = 'Select a valid active market.'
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
def product_list(request):
    seller_profile = _get_seller_profile(request.user)
    base_products = Product.objects.filter(seller=seller_profile).select_related('store', 'store__market', 'category')
    stores = SellerStore.objects.filter(seller=seller_profile).order_by('name')

    query = request.GET.get('q', '').strip()
    store_id = request.GET.get('store', '').strip()
    status = request.GET.get('status', 'all')
    sort = request.GET.get('sort', 'newest')

    products = base_products
    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(store__name__icontains=query)
            | Q(category__name__icontains=query)
        )
    if store_id.isdigit():
        products = products.filter(store_id=int(store_id))
    if status == 'active':
        products = products.filter(active=True, available_qty__gt=0)
    elif status == 'out':
        products = products.filter(available_qty=0)
    elif status == 'inactive':
        products = products.filter(active=False)

    if sort == 'name':
        products = products.order_by('name')
    elif sort == 'price-low':
        products = products.order_by('price', '-created_at')
    elif sort == 'price-high':
        products = products.order_by('-price', '-created_at')
    elif sort == 'stock-low':
        products = products.order_by('available_qty', 'name')
    else:
        products = products.order_by('-created_at')

    return render(request, 'sellers_app/products.html', {
        'products': products,
        'stores': stores,
        'query': query,
        'selected_store': store_id,
        'status': status,
        'sort': sort,
        'result_count': products.count(),
        'total_products': base_products.count(),
        'active_products': base_products.filter(active=True, available_qty__gt=0).count(),
        'out_of_stock_products': base_products.filter(available_qty=0).count(),
        'inactive_products': base_products.filter(active=False).count(),
    })


@login_required
@role_required(['SELLER'])
@transaction.atomic
def add_product(request):
    seller_profile = _get_seller_profile(request.user)
    categories = Category.objects.filter(active=True)
    stores = SellerStore.objects.filter(seller=seller_profile, active=True).select_related('market').order_by('name')

    if request.method == 'POST':
        catalog_id = request.POST.get('catalog', '')
        catalog = CatalogProduct.objects.filter(pk=catalog_id, active=True, category__active=True).first() if catalog_id.isdigit() and len(catalog_id) <= 18 else None
        price = request.POST.get('price', '').strip()
        available_qty = request.POST.get('available_qty', '0').strip()
        description = request.POST.get('description', '').strip()
        store_id = request.POST.get('store') or None

        store = SellerStore.objects.filter(id=store_id, seller=seller_profile, active=True).first() if store_id and str(store_id).isdigit() and len(str(store_id)) <= 18 else None
        if not stores.exists():
            messages.error(request, 'Create a store before adding products.')
        elif not store:
            messages.error(request, 'Select one of your stores.')
        elif not catalog or not price or request.FILES:
            messages.error(request, 'Select an approved catalog product and enter a price. Custom images are not accepted.')
        else:
            try:
                parsed_price = validate_price(price)
                parsed_qty = inventory_quantity(available_qty or "0", measurement(catalog.unit, catalog.code))
            except (InvalidOperation, ValueError, ValidationError):
                messages.error(request, 'Enter valid price and inventory quantities; reload if inventory changed.')
            else:
                product = Product(
                    seller=seller_profile,
                    store=store,
                    catalog=catalog,
                    category=catalog.category,
                    name=catalog.name,
                    description=description,
                    price=parsed_price,
                    unit=catalog.unit,
                    available_qty=parsed_qty,
                    active=True,
                )
                product.save()
                record_audit(request.user, 'product.created', product)
                messages.success(request, f'Product added to {store.name}.')
                return redirect('seller_products')

    return render(request, 'sellers_app/add_product.html', {'catalog_products': CatalogProduct.objects.filter(active=True, category__active=True).order_by('name'), 'stores': stores})


@login_required
@role_required(['SELLER'])
@transaction.atomic
def edit_product(request, product_id):
    seller_profile = _get_seller_profile(request.user)
    product = get_object_or_404(seller_products(request.user).select_for_update(), id=product_id)
    categories = Category.objects.filter(active=True)
    stores = SellerStore.objects.filter(seller=seller_profile, active=True).select_related('market').order_by('name')

    if request.method == 'POST':
        store_id = request.POST.get('store') or None
        store = SellerStore.objects.filter(id=store_id, seller=seller_profile, active=True).first() if store_id and str(store_id).isdigit() and len(str(store_id)) <= 18 else None
        if request.FILES:
            messages.error(request, 'Custom product images are not accepted.')
        elif not store:
            messages.error(request, 'Select one of your stores.')
        else:
            try:
                parsed_price = validate_price(request.POST.get('price', product.price))
                if product.discount_price is not None and product.discount_price >= parsed_price:
                    raise ValueError
                rule = offer_measurement(product)
                parsed_qty = inventory_quantity(request.POST.get("available_qty", product.available_qty), rule)
                if (parsed_qty != product.available_qty or "stock_before" in request.POST) and ("stock_before" not in request.POST or inventory_quantity(request.POST["stock_before"], rule) != product.available_qty):
                    raise ValueError("Stock changed while editing. Reload before saving.")
                if store.pk != product.store_id and OrderItem.objects.filter(product=product,
                        reserved_qty__gt=0, order__status__in=("CREATED", "SELLER_CONFIRMED", "QA_PENDING")).exists():
                    raise ValueError("Cannot move stock with a pending reservation.")
            except (InvalidOperation, ValueError, ValidationError):
                messages.error(request, 'Enter valid price and inventory quantities; reload if inventory changed.')
            else:
                product.store = store
                product = set_seller_price(request.user, product.pk, parsed_price)
                product.store = store
                product.available_qty = parsed_qty
                product.description = request.POST.get('description', product.description).strip()
                product.active = request.POST.get('active') == 'on'
                product.save()
                messages.success(request, 'Product updated successfully.')
                return redirect('seller_products')

    return render(request, 'sellers_app/edit_product.html', {
        'product': product,
        'stock_step': '0.001' if product.unit in ('kg', 'litre') else '1',
        'categories': categories,
        'stores': stores,
    })


@login_required
@role_required(['SELLER'])
def order_list(request):
    seller_profile = _get_seller_profile(request.user)
    orders = Order.objects.filter(items__seller=seller_profile).distinct()
    return render(request, 'sellers_app/orders.html', {'orders': orders})


@login_required
@role_required(['SELLER'])
@transaction.atomic
def order_detail(request, order_id):
    seller_profile = _get_seller_profile(request.user)
    orders = Order.objects.filter(pk__in=Order.objects.filter(items__seller=seller_profile).values("pk"))
    if request.method == "POST":
        orders = orders.select_for_update()
    order = get_object_or_404(orders, pk=order_id)
    if request.method == "POST":
        try:
            with transaction.atomic():
                seller_transition(order, seller_profile, request.POST.get("action"))
                record_audit(request.user, "order.seller.transition", order)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Order updated.")
        return redirect("seller_order_detail", order_id=order.pk)
    return render(request, "sellers_app/order_detail.html", {
        "order": order, "seller_items": order.items.filter(seller=seller_profile).select_related("product")})
