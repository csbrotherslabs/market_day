"""Shared marketplace eligibility and explicit legacy catalog association."""
import re
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q

from core_app.measurements import RULES, inventory_quantity, measurement
from core_app.models import CatalogProduct, Market, OrderItem, Product, SellerStore
from core_app.grants import lock_actor
from core_app.policies import seller_products
from core_app.services import record_audit


def ghana_markets():
    return Market.objects.filter(active=True).filter(
        Q(country_ref_id="GH") | Q(country_ref__isnull=True, country__iexact="Ghana") |
        Q(country_ref__isnull=True, country__iexact="GH") | Q(country_ref__isnull=True, country="")
    )


def eligible_catalog():
    return CatalogProduct.objects.filter(active=True, category__active=True, unit__in=RULES)


def eligible_stores():
    return SellerStore.objects.filter(active=True, seller__active=True,
        seller__user__is_active=True, market__in=ghana_markets())


def eligible_offers(*, require_stock=True):
    offers = Product.objects.filter(active=True, price__gte=0, store__in=eligible_stores(),
        store__seller_id=F("seller_id")).filter(Q(category__isnull=True) | Q(category__active=True)).filter(
        Q(catalog__isnull=True) | Q(catalog__active=True, catalog__category__active=True,
            catalog__unit__in=RULES, unit=F("catalog__unit"), category_id=F("catalog__category_id")))
    if require_stock:
        half_kg = Q(unit="kg", catalog__code__in=("plantain", "rice"))
        offers = offers.filter(
            (half_kg & Q(available_qty__gte=Decimal("0.5"))) |
            (Q(unit="kg", available_qty__gte=Decimal("0.25")) & (Q(catalog__isnull=True) | ~half_kg)) |
            Q(unit="litre", available_qty__gte=Decimal("0.5")) |
            (~Q(unit__in=("kg", "litre")) & Q(available_qty__gte=1)))
    return offers.select_related("seller", "seller__user", "seller__user__profile",
        "store", "store__market", "category", "catalog")


def normalize(value):
    return " ".join(value.casefold().split())


def legacy_candidates(product):
    if product.catalog_id or product.unit not in RULES:
        return []
    candidates = eligible_catalog().filter(unit=product.unit)
    if product.category_id:
        candidates = candidates.filter(category_id=product.category_id)
    name = normalize(product.name)
    return [c for c in candidates.order_by("name", "pk") if name and name in
            {normalize(c.name), *(normalize(a) for a in re.split(r"[,;|]", c.aliases))}]


@transaction.atomic
def associate_legacy_offer(actor, product_id, catalog_id):
    """Explicit owner selection; never convert stock or rewrite order history."""
    lock_actor(actor)
    product = seller_products(actor).select_for_update(of=("self",)).filter(pk=product_id).first()
    if not product or not product.seller.active:
        raise PermissionDenied("Seller access is not granted.")
    if product.catalog_id or OrderItem.objects.filter(product=product).exists():
        raise ValueError("An established identity or order history cannot be remapped.")
    catalog = eligible_catalog().select_for_update(of=("self",)).filter(pk=catalog_id).first()
    if not catalog or catalog.pk not in {c.pk for c in legacy_candidates(product)}:
        raise ValueError("Choose an exact name or approved alias with the same measurement and category.")
    if not eligible_stores().filter(pk=product.store_id, seller_id=product.seller_id).exists():
        raise ValueError("Select an eligible owned store before associating this listing.")
    inventory_quantity(product.available_qty, measurement(catalog.unit, catalog.code))
    product.catalog = catalog
    product.category_id = catalog.category_id
    product.save(update_fields=["catalog", "category"])
    record_audit(actor, "product.catalog.associated", product)
    return product
