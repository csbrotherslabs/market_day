from django.db.models import F, Q, Window
from django.db.models.functions import RowNumber
from django.db.models.functions import Mod
from django.utils import timezone
from .models import Category, Market, Product, SellerStore
from .catalog_policy import ghana_markets, eligible_offers

def location(request):
    profile = getattr(request.user, 'profile', None) if request.user.is_authenticated else None
    source = {key: getattr(profile, 'current_' + key, '') for key in ('city', 'region', 'country')} if profile and profile.current_city else {key: request.session.get('current_' + key, '') for key in ('city', 'region', 'country')}
    return {key: (value or '').strip() for key, value in source.items()}

def scoped_markets(request):
    loc = location(request)
    markets = ghana_markets()
    if loc['country'] and loc['country'].casefold() not in ('ghana', 'gh'):
        return markets.none()
    from core_app.geo_discovery import request_nearby_ids
    ids = request_nearby_ids(request)
    if ids is not None:
        return markets.filter(pk__in=ids)
    if loc['city']:
        markets = markets.filter(city__iexact=loc['city'])
    if loc['region']:
        markets = markets.filter(region__iexact=loc['region'])
    return markets

def scoped_products(request):
    return eligible_offers().filter(store__market__in=scoped_markets(request))

def daily_selection(products):
    day = timezone.localdate().toordinal()
    return products.annotate(daily_rank=Mod(F('pk') * 7919 + day * 104729, 100003)).order_by('daily_rank', 'pk')

def diverse_offers(products, limit=8):
    # Partition by catalog identity; unmapped legacy offers remain independent.
    from django.db.models import Case, When, Value, IntegerField
    ordering = products.query.order_by or ('pk',)
    return products.annotate(
        identity_kind=Case(When(catalog_id__isnull=True, then=Value(0)), default=Value(1), output_field=IntegerField()),
        identity_id=Case(When(catalog_id__isnull=True, then=F('pk')), default=F('catalog_id')),
    ).annotate(identity_rank=Window(expression=RowNumber(),
        partition_by=[F('identity_kind'), F('identity_id')], order_by=list(ordering)
    )).filter(identity_rank=1)[:limit]

def homepage_context(request):
    loc = location(request)
    markets = scoped_markets(request)
    products = scoped_products(request)
    recent = products.order_by('-created_at', '-pk')
    stores = SellerStore.objects.filter(active=True, seller__active=True, seller__user__is_active=True,
        market__in=markets, products__in=products).distinct().select_related('market', 'seller').order_by('-created_at', '-pk')
    categories = list(Category.objects.filter(active=True, product__in=products).distinct().order_by('name')[:12])
    from .models import CatalogProduct
    # Select just the first approved image per visible category, even on a large catalog.
    images = CatalogProduct.objects.filter(
        category__in=categories, active=True, image_approved=True
    ).exclude(image='').annotate(
        image_rank=Window(RowNumber(), partition_by=[F("category_id")], order_by=F("pk").asc())
    ).filter(image_rank=1).only("category_id", "image")
    by_category = {item.category_id: item.image for item in images}
    for category in categories:
        category.catalog_image = by_category.get(category.pk)
    from core_app.geo_discovery import rank_markets
    return {
        'selected_city': loc['city'], 'selected_region': loc['region'],
        'location_set': any(loc.values()), 'no_city_match': bool(any(loc.values()) and not markets.exists()),
        'markets': rank_markets(request, markets)[:8],
        'categories': categories,
        # Preserve eight entries on the animated daily rail; cap the remaining
        # homepage previews at five. Full collections remain available via See all.
        'daily_products': list(diverse_offers(daily_selection(products))),
        'featured_products': diverse_offers(recent.filter(featured=True), 5),
        'discounted_products': diverse_offers(recent.filter(discount_price__gte=0, discount_price__lt=F('price')), 5),
        'promoted_products': diverse_offers(recent.filter(promoted=True), 5),
        'featured_stores': stores[:6],
        'market_finds': diverse_offers(recent, 5),
        'bulk_finds': diverse_offers(recent.filter(is_wholesale=True), 5),
        'ghana_finds': diverse_offers(recent.filter(made_in_ghana=True), 5),
    }

