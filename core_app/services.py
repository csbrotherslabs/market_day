from decimal import Decimal, InvalidOperation
from uuid import uuid4
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from core_app.models import AuditEvent
from core_app.policies import seller_products

@transaction.atomic
def set_seller_price(actor, product_id, price):
    product = get_object_or_404(seller_products(actor).select_for_update(), pk=product_id)
    try:
        amount = Decimal(str(price))
        if not amount.is_finite() or amount < 0 or amount > Decimal("99999999.99") or amount != amount.quantize(Decimal("0.01")):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ValidationError("Invalid price")
    if product.discount_price is not None and product.discount_price >= amount:
        raise ValidationError("Price must exceed existing discount price")
    product.price = amount
    product.save(update_fields=["price"])
    AuditEvent.objects.create(actor=actor, action="product.price.updated", target_type="Product",
                              target_id=str(product.pk), correlation_id=uuid4())
    return product
