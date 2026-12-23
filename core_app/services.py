from decimal import Decimal, InvalidOperation
from uuid import uuid4
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from core_app.models import AuditEvent
from core_app.policies import seller_products
from core_app.grants import lock_actor

@transaction.atomic
def set_seller_price(actor, product_id, price):
    lock_actor(actor)
    product = get_object_or_404(seller_products(actor).select_for_update(), pk=product_id)
    amount = validate_price(price)
    if product.discount_price is not None and product.discount_price >= amount:
        raise ValidationError("Price must exceed existing discount price")
    if product.price != amount:
        product.price = amount
        product.save(update_fields=["price"])
        record_audit(actor, "product.price.updated", product)
    return product

def validate_offer_prices(price, discount):
    amount = validate_price(price)
    reduced = None if discount in (None, "") else validate_price(discount)
    if reduced is not None and reduced >= amount:
        raise ValidationError("Discount must be less than regular price")
    return amount, reduced


@transaction.atomic
def set_seller_offer_prices(actor, product_id, price, discount):
    lock_actor(actor)
    product = get_object_or_404(seller_products(actor).select_for_update(), pk=product_id)
    amount, reduced = validate_offer_prices(price, discount)
    changes = []
    for field, value, action in (
        ("price", amount, "product.price.updated"),
        ("discount_price", reduced, "product.discount.updated"),
    ):
        if getattr(product, field) != value:
            setattr(product, field, value)
            changes.append(field)
            record_audit(actor, action, product)
    if changes:
        product.save(update_fields=changes)
    return product


def validate_price(price):
    try:
        amount = Decimal(str(price))
        if not amount.is_finite() or amount < 0 or amount > Decimal("99999999.99") or amount != amount.quantize(Decimal("0.01")):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ValidationError("Invalid price")
    return amount

def record_audit(actor, action, target, *, reason=""):
    return AuditEvent.objects.create(actor=actor, action=action, target_type=target._meta.object_name,
                                     target_id=str(target.pk), correlation_id=uuid4(), reason=reason)

