from decimal import Decimal, InvalidOperation
from uuid import uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from core_app.models import AuditEvent, OfferPriceEvent
from core_app.policies import seller_products, scoped_grants
from core_app.grants import lock_actor


def validate_price(price):
    try:
        if isinstance(price, (float, bool)) or not isinstance(price, (str, int, Decimal)):
            raise ValueError
        if len(str(price)) > 64:
            raise ValueError
        amount = Decimal(str(price))
        if not amount.is_finite() or amount < 0 or amount > Decimal("99999999.99") or amount != amount.quantize(Decimal("0.01")):
            raise ValueError
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise ValidationError("Enter a valid nonnegative price with no more than two decimal places.") from None


def validate_offer_prices(price, discount):
    amount = validate_price(price)
    reduced = None if discount in (None, "") else validate_price(discount)
    if reduced is not None and reduced >= amount:
        raise ValidationError("Discount must be less than regular price")
    return amount, reduced


def require_price_revision(product, expected_revision):
    value = str(expected_revision)
    if not value.isascii() or not value.isdigit() or len(value) > 19 or int(value) != product.price_revision:
        raise ValidationError("Price changed or your edit is outdated. Reload the listing before saving.")


def record_audit(actor, action, target, *, reason="", correlation_id=None):
    return AuditEvent.objects.create(actor=actor, action=action, target_type=target._meta.object_name,
                                     target_id=str(target.pk), correlation_id=correlation_id or uuid4(), reason=reason)


def _record_price_event(actor, product, before_price, before_discount, correlation_id):
    event = OfferPriceEvent.objects.create(
        product=product, revision=product.price_revision, actor_id_snapshot=actor.pk,
        seller_id_snapshot=product.seller_id, store_id_snapshot=product.store_id,
        market_id_snapshot=product.store.market_id if product.store_id else None,
        catalog_code=product.catalog.code if product.catalog_id else "", unit=product.unit,
        before_price=before_price, before_discount=before_discount,
        after_price=product.price, after_discount=product.discount_price,
        correlation_id=correlation_id,
    )
    from core_app.communications.notifications import capture_price
    capture_price(event)
    return event


@transaction.atomic
def create_seller_offer(actor, product):
    """Create a seller-owned catalog offer and its first actual observation."""
    from core_app.catalog_policy import eligible_catalog, eligible_stores
    lock_actor(actor)
    if product.pk or product.seller.user_id != actor.pk or not product.seller.active or not scoped_grants(
            actor, "SELLER").filter(scope="OWNED").exists():
        raise PermissionDenied("Seller access is not granted.")
    if not eligible_stores().filter(pk=product.store_id, seller_id=product.seller_id).exists() or not eligible_catalog().filter(
            pk=product.catalog_id, unit=product.unit, category_id=product.category_id).select_for_update(of=("self",)).exists():
        raise ValidationError("Select an eligible owned store and catalog identity.")
    product.price, product.discount_price = validate_offer_prices(product.price, product.discount_price)
    from core_app.inventory import record_opening
    from core_app.measurements import inventory_quantity, offer_measurement
    product.available_qty = inventory_quantity(product.available_qty, offer_measurement(product))
    product.price_revision = 0
    product.stock_revision = 0
    product.save(force_insert=True)
    record_opening(product, actor)
    key = uuid4()
    _record_price_event(actor, product, None, None, key)
    record_audit(actor, "product.created", product, correlation_id=key)
    return product


def _locked_offer(actor, product_id):
    lock_actor(actor)
    return get_object_or_404(seller_products(actor).filter(seller__active=True).select_for_update(of=("self",)), pk=product_id)


def _apply_prices(actor, product, price, discount, expected_revision):
    require_price_revision(product, expected_revision)
    amount, reduced = validate_offer_prices(price, discount)
    before = (product.price, product.discount_price)
    latest = product.price_events.first()
    if ((latest is None and product.price_revision != 0) or
            (latest is not None and (latest.revision, latest.after_price, latest.after_discount) !=
             (product.price_revision, *before))):
        raise ValidationError("Recorded price history is inconsistent. Contact support before editing.")
    if before == (amount, reduced):
        return product
    key = uuid4()
    product.price, product.discount_price = amount, reduced
    product.price_revision += 1
    product.save(update_fields=["price", "discount_price", "price_revision"])
    _record_price_event(actor, product, *before, key)
    if before[0] != amount:
        record_audit(actor, "product.price.updated", product, correlation_id=key)
    if before[1] != reduced:
        record_audit(actor, "product.discount.updated", product, correlation_id=key)
    return product


@transaction.atomic
def set_seller_price(actor, product_id, price, *, expected_revision=None):
    product = _locked_offer(actor, product_id)
    return _apply_prices(actor, product, price, product.discount_price, expected_revision)


@transaction.atomic
def set_seller_offer_prices(actor, product_id, price, discount, *, expected_revision=None):
    product = _locked_offer(actor, product_id)
    return _apply_prices(actor, product, price, discount, expected_revision)
