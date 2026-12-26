"""Auditable available-stock transitions. Physical on-hand is not inferred."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from core_app.grants import lock_actor
from core_app.measurements import inventory_quantity, offer_measurement
from core_app.models import OrderItem, StockMovement
from core_app.policies import seller_products


def require_stock_revision(product, expected_revision, expected_qty):
    value = str(expected_revision)
    if (not value.isascii() or not value.isdigit() or len(value) > 19 or int(value) != product.stock_revision
            or expected_qty is None or inventory_quantity(expected_qty, offer_measurement(product)) != product.available_qty):
        raise ValidationError("Stock changed while editing. Reload before saving.")


def pending_reservations(**filters):
    # Post-QA exceptions are not evidence that product returned to the shelf.
    return OrderItem.objects.filter(reserved_qty__gt=0, **filters).exclude(order__status__in=("CANCELLED", "DELIVERED"))


def _record(product, kind, previous, actor, item=None):
    return StockMovement.objects.create(product=product, order_item=item, revision=product.stock_revision,
        kind=kind, before_qty=previous, after_qty=product.available_qty, unit=product.unit,
        seller_id_snapshot=product.seller_id, store_id_snapshot=product.store_id,
        market_id_snapshot=product.store.market_id if product.store_id else None,
        actor_id_snapshot=actor.pk if actor is not None else None)


def record_opening(product, actor):
    """Called only inside the actual seller listing creation transaction."""
    product.available_qty = inventory_quantity(product.available_qty, offer_measurement(product))
    return _record(product, "OPENING", None, actor)


def _move(product, target, kind, actor, item=None):
    """Caller owns the offer row lock within an atomic transaction."""
    previous = inventory_quantity(product.available_qty, offer_measurement(product))
    target = inventory_quantity(target, offer_measurement(product))
    latest = product.stock_movements.first()
    if ((latest is None and product.stock_revision != 0) or
            (latest is not None and (latest.revision, latest.after_qty, latest.unit, latest.seller_id_snapshot) !=
             (product.stock_revision, previous, product.unit, product.seller_id))):
        raise ValueError("Recorded stock history is inconsistent. Contact support.")
    if previous == target:
        return None
    product.available_qty = target
    product.stock_revision += 1
    product.save(update_fields=["available_qty", "stock_revision"])
    return _record(product, kind, previous, actor, item)


@transaction.atomic
def set_seller_stock(actor, product_id, target, *, expected_revision, expected_qty):
    from core_app.services import record_audit
    lock_actor(actor)
    product = get_object_or_404(seller_products(actor).filter(seller__active=True).select_for_update(of=("self",)), pk=product_id)
    require_stock_revision(product, expected_revision, expected_qty)
    if _move(product, target, "ADJUSTMENT", actor):
        record_audit(actor, "product.stock.updated", product)
    return product


def reserve_item(product, item, actor):
    if (item.product_id != product.pk or item.seller_id != product.seller_id or item.unit_snapshot != product.unit
            or item.reserved_qty != item.qty_requested or item.reserved_qty <= 0 or item.reserved_qty > product.available_qty):
        raise ValueError("Stock changed during checkout. Review your cart.")
    _move(product, product.available_qty - item.reserved_qty, "RESERVE", actor, item)


def release_item(product, item, actor):
    qty = item.reserved_qty
    if (qty <= 0 or item.product_id != product.pk or item.seller_id != product.seller_id or item.unit_snapshot != product.unit
            or not product.store_id or item.order.market_id != product.store.market_id):
        raise ValueError("Inventory cannot safely be restored; contact operations.")
    reserve = item.stock_movements.filter(kind="RESERVE").first()
    if item.stock_movements.filter(kind__in=("RELEASE", "LEGACY_RELEASE")).exists():
        raise ValueError("Reservation history is inconsistent; contact operations.")
    if reserve and (reserve.before_qty - reserve.after_qty != qty or reserve.product_id != product.pk
                    or reserve.unit != product.unit or reserve.seller_id_snapshot != product.seller_id
                    or reserve.store_id_snapshot != product.store_id or reserve.market_id_snapshot != item.order.market_id):
        raise ValueError("Reservation history is inconsistent; contact operations.")
    _move(product, product.available_qty + qty, "RELEASE" if reserve else "LEGACY_RELEASE", actor, item)
    item.reserved_qty = Decimal("0")
    item.save(update_fields=["reserved_qty"])
