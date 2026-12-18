from django.db.models import F, Q
from django.db.models.functions import Mod
from django.utils import timezone
from .models import Category, Market, Product, SellerStore

def location(request):
    profile = getattr(request.user, 'profile', None) if request.user.is_authenticated else None
    source = {key: getattr(profile, 'current_' + key, '') for key in ('city', 'region', 'country')} if profile and profile.current_city else {key: request.session.get('current_' + key, '') for key in ('city', 'region', 'country')}
    return {key: (value or '').strip() for key, value in source.items()}

def scoped_markets(request):
    loc = location(request)
    markets = Market.objects.filter(active=True).filter(Q(country_ref_id='GH') | Q(country_ref__isnull=True, country__iexact='Ghana') | Q(country_ref__isnull=True, country__iexact='GH') | Q(country_ref__isnull=True, country=''))
    if loc['country'] and loc['country'].casefold() not in ('ghana', 'gh'):
        return markets.none()
    if loc['city']:
        markets = markets.filter(city__iexact=loc['city'])
    if loc['region']:
        markets = markets.filter(region__iexact=loc['region'])
    return markets

def scoped_products(request):
    return Product.objects.filter(active=True, available_qty__gt=0, store__active=True,
        seller__active=True, seller__user__is_active=True, store__market__in=scoped_markets(request),
        store__seller_id=F('seller_id')).filter(Q(category__isnull=True) | Q(category__active=True)).select_related(
        'seller', 'seller__user', 'seller__user__profile', 'store', 'store__market', 'category', 'catalog')

def daily_selection(products):
    day = timezone.localdate().toordinal()
    return products.annotate(daily_rank=Mod(F('pk') * 7919 + day * 104729, 100003)).order_by('daily_rank', 'pk')

def homepage_context(request):
    loc = location(request)
    markets = scoped_markets(request)
    products = scoped_products(request)
    recent = products.order_by('-created_at', '-pk')
    stores = SellerStore.objects.filter(active=True, seller__active=True, seller__user__is_active=True,
        market__in=markets, products__in=products).distinct().select_related('market', 'seller').order_by('-created_at', '-pk')
    categories = list(Category.objects.filter(active=True, product__in=products).distinct().order_by('name')[:12])
    from .models import CatalogProduct
    images = CatalogProduct.objects.filter(category__in=categories, active=True, image_approved=True).exclude(image='').order_by('category_id', 'pk')
    by_category = {}
    for item in images.iterator():
        if item.category_id not in by_category:
            by_category[item.category_id] = item.image
    for category in categories:
        category.catalog_image = by_category.get(category.pk)
    return {
        'selected_city': loc['city'], 'selected_region': loc['region'],
        'location_set': any(loc.values()), 'no_city_match': bool(any(loc.values()) and not markets.exists()),
        'markets': markets.order_by('name')[:8],
        'categories': categories,
        'daily_products': daily_selection(products)[:8],
        'featured_products': recent.filter(featured=True)[:8],
        'discounted_products': recent.filter(discount_price__gte=0, discount_price__lt=F('price'))[:8],
        'fresh_products': recent[:8],
        'popular_products': products.order_by('-available_qty', '-pk')[:8],
        'promoted_products': recent.filter(promoted=True)[:8],
        'featured_stores': stores[:6],
        'wholesale_products': recent.filter(is_wholesale=True)[:8],
        'made_in_ghana_products': recent.filter(made_in_ghana=True)[:8],
        'new_products': recent[:8],
    }
