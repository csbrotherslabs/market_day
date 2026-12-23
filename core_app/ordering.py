"""Measured cart, quoted orders and stock reservation (no payment settlement)."""
from decimal import Decimal
from uuid import uuid4
from django.core import signing
from django.db import transaction
from django.db.models import F, Q
from core_app.models import Order, OrderItem, Product
from core_app.grants import lock_actor, shopper_grants
from core_app.policies import scoped_grants
from django.core.exceptions import PermissionDenied
from core_app.order_tracking import record_order_created, set_order_status
from core_app.measurements import (
    decimal_text, effective_price, line_total, money,
    offer_measurement, quantity, MAX_QUANTITY,
)

QUOTE_SALT = "md1-c16-checkout"
DELIVERY_FEE = Decimal("15.00")


def cart_values(session):
    raw = session.get("cart", {})
    return raw.copy() if isinstance(raw, dict) else {}


def purchasable_products():
    return Product.objects.filter(
        active=True, seller__active=True, seller__user__is_active=True, store__active=True,
        store__market__active=True, store__seller_id=F("seller_id"),
    ).filter(Q(category__isnull=True) | Q(category__active=True)).filter(
        Q(store__market__country_ref_id="GH") |
        Q(store__market__country_ref__isnull=True, store__market__country__iexact="Ghana") |
        Q(store__market__country_ref__isnull=True, store__market__country__iexact="GH") |
        Q(store__market__country_ref__isnull=True, store__market__country="")
    ).select_related("catalog__category", "seller", "store__market")


def purchase_quantity(product, value):
    if product.catalog_id and (not product.catalog.active or not product.catalog.category.active):
        raise ValueError("Catalog product is unavailable.")
    amount = quantity(value, offer_measurement(product))
    if amount > product.available_qty:
        raise ValueError("Requested quantity exceeds available inventory.")
    return amount


def valid_cart_key(key):
    return (isinstance(key, str) and key.isascii() and key.isdigit()
            and len(key) <= 18 and str(int(key)) == key)


def priced_line(product, value):
    rule = offer_measurement(product)
    qty = purchase_quantity(product, value)
    price = effective_price(product)
    return {"product": product, "qty": qty, "unit_price": price,
            "line_total": line_total(price, qty), "minimum": rule.minimum,
            "increment": rule.increment}


def cart_totals(items):
    subtotal = money(sum((item["line_total"] for item in items), Decimal("0")))
    return subtotal, DELIVERY_FEE, money(subtotal + DELIVERY_FEE)


def cart_lines(cart, *, lock=False):
    if not cart or not all(valid_cart_key(key) for key in cart):
        raise ValueError("Your cart is empty or invalid.")
    products = purchasable_products().filter(pk__in=cart.keys()).order_by("pk")
    if lock:
        products = products.select_for_update(of=("self",))
    items = [priced_line(product, cart[str(product.pk)]) for product in products]
    if len(items) != len(cart):
        raise ValueError("One or more cart products are no longer available.")
    return items, *cart_totals(items)


def quote_snapshot(items, total):
    return {"lines": [[item["product"].pk, item["product"].store_id,
                       item["product"].seller_id, item["product"].store.market_id,
                       item["product"].unit, decimal_text(item["qty"]),
                       decimal_text(item["unit_price"])] for item in items],
            "total": decimal_text(total)}


def issue_quote(user, items, total):
    return signing.dumps({"buyer": user.pk, "key": str(uuid4()),
                          **quote_snapshot(items, total)}, salt=QUOTE_SALT)


@transaction.atomic
def place_order(user, cart, token, address, landmark, phone):
    try:
        quote = signing.loads(token, salt=QUOTE_SALT, max_age=900)
    except signing.BadSignature as exc:
        raise ValueError("Checkout quote expired. Review the current cart and try again.") from exc
    if quote["buyer"] != user.pk:
        raise ValueError("Invalid checkout quote.")
    # Serializes concurrent attempts by the same buyer; unique key is a second guard.
    lock_actor(user)
    if not shopper_grants(user).exists():
        raise PermissionDenied("Shopping access is not granted")
    previous = Order.objects.filter(buyer=user, checkout_key=quote["key"]).first()
    if previous:
        return previous, False
    if not address or not phone or len(address) > 255 or len(landmark) > 255 or len(phone) > 30:
        raise ValueError("Enter valid delivery address and phone.")
    items, subtotal, fee, total = cart_lines(cart, lock=True)
    if quote_snapshot(items, total) != {"lines": quote["lines"], "total": quote["total"]}:
        raise ValueError("Cart, price or availability changed. Review the current quote.")
    markets = {item["product"].store.market_id for item in items}
    if len(markets) != 1:
        raise ValueError("Please check out products from one market at a time.")
    order = Order.objects.create(buyer=user, market_id=markets.pop(), status="CREATED",
        checkout_key=quote["key"], delivery_address=address, delivery_landmark=landmark,
        delivery_phone=phone, subtotal=subtotal, delivery_fee=fee, total=total)
    record_order_created(order)
    for item in items:
        product, qty = item["product"], item["qty"]
        if not Product.objects.filter(pk=product.pk, available_qty__gte=qty).update(
                available_qty=F("available_qty") - qty):
            raise ValueError("Stock changed during checkout. Review your cart.")
        OrderItem.objects.create(order=order, product=product, seller=product.seller,
            qty_requested=qty, unit_snapshot=product.unit, reserved_qty=qty,
            unit_price=item["unit_price"], line_total=item["line_total"])
    return order, True


def cancel_locked_order(order):
    """Caller must hold order row lock. Only pre-QA cancellation releases stock."""
    if order.status == "CANCELLED":
        return
    if order.status not in ("CREATED", "SELLER_CONFIRMED"):
        raise ValueError("After QA handoff, cancellation requires exception handling.")
    for item in order.items.filter(reserved_qty__gt=0).order_by("product_id"):
        if not Product.objects.filter(pk=item.product_id, unit=item.unit_snapshot,
                available_qty__lte=MAX_QUANTITY - item.reserved_qty).update(
                    available_qty=F("available_qty") + item.reserved_qty):
            raise ValueError("Inventory cannot safely be restored; contact operations.")
        item.reserved_qty = Decimal("0")
        item.save(update_fields=["reserved_qty"])
    set_order_status(order, "CANCELLED")


def seller_transition(order, seller, action, *, actor=None):
    actor = seller.user if actor is None else actor
    if actor.pk != seller.user_id or not scoped_grants(actor, "SELLER").exists():
        raise PermissionDenied("Seller access is not granted")
    own = order.items.filter(seller=seller)
    if not own.exists():
        raise ValueError("Order not available to this seller.")
    if action == "cancel":
        if order.items.exclude(seller=seller).exists():
            raise ValueError("Contact operations to cancel a multi-seller order.")
        cancel_locked_order(order)
        return
    if order.status not in ("CREATED", "SELLER_CONFIRMED"):
        raise ValueError("Order is no longer awaiting seller action.")
    if action == "confirm":
        own.filter(seller_stage="PENDING").update(seller_stage="CONFIRMED")
    elif action == "qa_pending":
        # Historic already-confirmed orders had no line-level stage.
        if order.status == "SELLER_CONFIRMED":
            own.filter(seller_stage="PENDING").update(seller_stage="CONFIRMED")
        if own.filter(seller_stage="PENDING").exists():
            raise ValueError("Confirm your products first.")
        own.update(seller_stage="READY")
    else:
        raise ValueError("Invalid seller action.")
    if not order.items.exclude(seller_stage="READY").exists():
        set_order_status(order, "QA_PENDING")
    elif not order.items.filter(seller_stage="PENDING").exists():
        set_order_status(order, "SELLER_CONFIRMED")



