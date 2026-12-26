"""Measured cart, quoted orders and stock reservation (no payment settlement)."""
from decimal import Decimal
from uuid import UUID
import re
from django.core import signing
from django.db import transaction
from django.utils import timezone
from core_app.quotations import QUOTE_SALT, QUOTE_SECONDS, QUOTE_VERSION, quote_snapshot, quote_token, store_quote, snapshot_valid
from django.db.models import F, Q
from core_app.models import CheckoutQuote, Order, OrderItem, Product, SellerStore, Market
from core_app.inventory import reserve_item, release_item
from core_app.grants import lock_actor, shopper_grants
from core_app.policies import scoped_grants
from django.core.exceptions import PermissionDenied
from core_app.order_tracking import record_order_created, set_order_status
from core_app.seller_orders import DECOMPOSITION_VERSION, create_groups, locked_groups, transition_group, cancel_groups
from core_app.measurements import (
    decimal_text, effective_price, line_total, money,
    offer_measurement, quantity, MAX_QUANTITY,
)

DELIVERY_FEE = Decimal("15.00")
MAX_CART_ITEMS = 100
_CART_QUANTITY = re.compile(r"[0-9]{1,10}(?:\.[0-9]{1,3})?\Z")


def cart_values(session):
    raw = session.get("cart", {})
    return raw.copy() if isinstance(raw, dict) else {}


def purchasable_products():
    from core_app.catalog_policy import eligible_offers
    return eligible_offers(require_stock=False).select_related("catalog__category")

def cart_quantity_text(value):
    """Bound untrusted decimal input before parsing; accept old integer sessions."""
    if isinstance(value, Decimal):
        if not value.is_finite() or not 0 <= value <= MAX_QUANTITY:
            raise ValueError("Quantity out of range.")
        value = decimal_text(value)
    elif type(value) is int:
        if not 0 <= value <= MAX_QUANTITY:
            raise ValueError("Quantity out of range.")
        value = str(value)
    if not isinstance(value, str) or len(value) > 14 or not _CART_QUANTITY.fullmatch(value):
        raise ValueError("Enter a decimal quantity with up to three decimal places.")
    return value


def purchase_quantity(product, value):
    if product.catalog_id and (not product.catalog.active or not product.catalog.category.active or product.category_id != product.catalog.category_id):
        raise ValueError("Catalog product is unavailable.")
    amount = quantity(cart_quantity_text(value), offer_measurement(product))
    if amount > product.available_qty:
        raise ValueError("Requested quantity exceeds available inventory.")
    return amount


def valid_cart_key(key):
    return (isinstance(key, str) and key.isascii() and key.isdigit()
            and len(key) <= 18 and int(key) > 0 and str(int(key)) == key)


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
    if not isinstance(cart, dict) or not cart or len(cart) > MAX_CART_ITEMS or not all(valid_cart_key(key) for key in cart):
        raise ValueError("Your cart is empty or invalid.")
    products = purchasable_products().filter(pk__in=cart.keys()).order_by("pk")
    locked_store_ids = None
    if lock:
        # Coordinate store market changes with checkout before acquiring offers.
        locked_store_ids = set(SellerStore.objects.filter(pk__in=products.values("store_id")).order_by("pk")
                               .select_for_update(of=("self",), no_key=True).values_list("pk", flat=True))
        locked_offer_ids = list(products.select_for_update(of=("self",)).values_list("pk", flat=True))
        products = purchasable_products().filter(pk__in=locked_offer_ids).order_by("pk")
    items = [priced_line(product, cart[str(product.pk)]) for product in products]
    if len(items) != len(cart) or (locked_store_ids is not None and any(item["product"].store_id not in locked_store_ids for item in items)):
        raise ValueError("One or more cart products are no longer available.")
    return items, *cart_totals(items)


@transaction.atomic
def prepare_quote(user, items, total, *, cart_context=None, destination_id=None):
    subtotal, fee, calculated = cart_totals(items)
    if calculated != total or not items or len(items) > MAX_CART_ITEMS:
        raise ValueError("Invalid checkout total. Review your cart.")
    if len({item["product"].store.market_id for item in items}) != 1:
        raise ValueError("Please check out products from one market at a time.")
    from core_app.delivery_zones import destination_terms
    lock_actor(user)
    if not shopper_grants(user).exists():
        raise PermissionDenied("Shopping access is not granted")
    market_id = items[0]["product"].store.market_id
    Market.objects.select_for_update().get(pk=market_id)
    destination = destination_terms(user, market_id, destination_id)
    return store_quote(user, quote_snapshot(items, subtotal, fee, calculated, destination=destination), cart_context=cart_context)


def issue_quote(user, items, total, *, cart_context=None):
    return quote_token(prepare_quote(user, items, total, cart_context=cart_context))


@transaction.atomic
def place_order(user, cart, token, address, landmark, phone, *, cart_context=None, procurement_version=0, fulfillment_version=0, destination_id=None):
    from django.conf import settings
    from core_app.payments.checkout import enabled as payment_enabled, create_intent_locked
    if type(procurement_version) is not int or procurement_version not in (0, 1) or (procurement_version and settings.DJANGO_ENV not in ("development", "test")):
        raise ValueError("Procurement checkout is not enabled.")
    if type(fulfillment_version) is not int or fulfillment_version not in (0, 1) or (fulfillment_version and procurement_version != 1):
        raise ValueError("Versioned inspection requires synthetic procurement.")
    try:
        if not isinstance(token, str) or len(token) > 64000:
            raise ValueError("Invalid checkout quote.")
        signed = signing.loads(token, salt=QUOTE_SALT, max_age=QUOTE_SECONDS)
        if not isinstance(signed, dict) or signed.get("buyer") != user.pk:
            raise ValueError("Invalid checkout quote.")
        key = UUID(signed["key"])
    except (signing.BadSignature, KeyError, ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Checkout quote expired or invalid. Review the current cart and try again.") from exc
    lock_actor(user)
    if not shopper_grants(user).exists():
        raise PermissionDenied("Shopping access is not granted")
    previous = Order.objects.filter(buyer=user, checkout_key=key).first()
    if signed.get("version") != QUOTE_VERSION:
        # Pre-MD4.C tokens can acknowledge an existing historical order but never create one.
        if (signed.get("version") is None and previous and previous.checkout_quote_id is None
                and previous.procurement_version == procurement_version and previous.fulfillment_version == fulfillment_version):
            return previous, False
        raise ValueError("Checkout quote expired or invalid. Review the current cart.")
    record = CheckoutQuote.objects.filter(pk=key, buyer=user).first()
    if (not record or record.expires_at <= timezone.now() or
            signed.get("fingerprint") != record.fingerprint or not snapshot_valid(record)):
        raise ValueError("Checkout quote expired or invalid. Review the current cart.")
    if previous:
        if previous.checkout_quote_id != record.pk or previous.procurement_version != procurement_version or previous.fulfillment_version != fulfillment_version:
            raise ValueError("Checkout quote is inconsistent. Contact support.")
        return previous, False
    if record.cart_context != cart_context:
        raise ValueError("Your cart changed. Review the current quote.")
    if (not all(isinstance(value, str) for value in (address, landmark, phone)) or
            not address.strip() or not phone.strip() or len(address) > 255 or len(landmark) > 255 or len(phone) > 30):
        raise ValueError("Enter valid delivery address and phone.")
    items, subtotal, fee, total = cart_lines(cart, lock=True)
    if record.expires_at <= timezone.now():
        raise ValueError("Checkout quote expired. Review the current cart.")
    markets = {item["product"].store.market_id for item in items}
    if len(markets) != 1:
        raise ValueError("Please check out products from one market at a time.")
    from core_app.delivery_zones import destination_terms, legacy_address
    market_id = markets.pop()
    Market.objects.select_for_update().get(pk=market_id)
    destination = destination_terms(user, market_id, destination_id)
    if quote_snapshot(items, subtotal, fee, total, destination=destination) != record.snapshot:
        raise ValueError("Cart, price, address or coverage changed. Review the current quote.")
    if destination is not None:
        address, landmark = legacy_address(destination)
    order = Order.objects.create(buyer=user, market_id=market_id, status="CREATED", destination_snapshot=destination,
        financial_version=int(payment_enabled()),
        checkout_key=record.pk, checkout_quote=record, seller_decomposition_version=DECOMPOSITION_VERSION, lifecycle_version=1, procurement_version=procurement_version, fulfillment_version=fulfillment_version,
        delivery_address=address, delivery_landmark=landmark,
        delivery_phone=phone, subtotal=subtotal, delivery_fee=fee, total=total)
    record_order_created(order, actor=user)
    groups = create_groups(order, record.snapshot)
    quoted_lines = {row["offer_id"]: row for row in record.snapshot["lines"]}
    for item in items:
        product, qty = item["product"], item["qty"]
        row = quoted_lines[product.pk]
        line = OrderItem.objects.create(order=order, product=product, seller=product.seller,
            seller_order=groups[product.seller_id], store_id_snapshot=row["store_id"],
            store_name_snapshot=row["store_name"], product_name_snapshot=row["product_name"],
            qty_requested=qty, unit_snapshot=product.unit, reserved_qty=qty,
            unit_price=item["unit_price"], line_total=item["line_total"])
        reserve_item(product, line, user)
    if procurement_version:
        from core_app.procurement import materialize_locked
        materialize_locked(order)
    if fulfillment_version:
        from core_app.qa_inspection import materialize
        materialize(order)
    from core_app.communications.notifications import capture_created_sellers
    if order.financial_version:
        create_intent_locked(order)
    else:
        capture_created_sellers(order)
    return order, True


@transaction.atomic
def cancel_locked_order(order, *, actor=None):
    """Only pre-QA cancellation releases stock, once under order and offer locks."""
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if order.procurement_version:
        from core_app.procurement_handoff import no_spend_cancellation, cancellation_actor
        if not cancellation_actor(actor,order) or not no_spend_cancellation(order):
            raise ValueError("Procurement cancellation requires explicit market authority and no active assignment, spending, custody or unresolved exception.")
    if order.status == "CANCELLED":
        return False
    from core_app.payments.checkout import require_cancellable
    require_cancellable(order)
    if order.status not in ("CREATED", "SELLER_CONFIRMED"):
        raise ValueError("After QA handoff, cancellation requires exception handling.")
    groups = locked_groups(order) if order.seller_decomposition_version else []
    lines = list(order.items.filter(reserved_qty__gt=0).order_by("product_id", "pk").select_for_update(of=("self",)))
    products = {p.pk: p for p in Product.objects.filter(pk__in=[i.product_id for i in lines]).order_by("pk").select_for_update(of=("self",))}
    for item in lines:
        release_item(products[item.product_id], item, actor)
    cancel_groups(order, groups, actor)
    set_order_status(order, "CANCELLED", action="CANCEL", actor=actor)
    return True


@transaction.atomic
def seller_transition(order, seller, action, *, actor=None):
    actor = seller.user if actor is None else actor
    lock_actor(actor)
    if (actor.pk != seller.user_id or not scoped_grants(actor, "SELLER").filter(scope="OWNED").exists()
            or not type(seller).objects.filter(pk=seller.pk, user=actor, active=True).exists()):
        raise PermissionDenied("Seller access is not granted")
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    own = order.items.filter(seller=seller)
    if not own.exists():
        raise ValueError("Order not available to this seller.")
    if action == "cancel":
        if order.items.exclude(seller=seller).exists():
            raise ValueError("Contact operations to cancel a multi-seller order.")
        return cancel_locked_order(order, actor=actor)
    from core_app.payments.checkout import require_funding
    require_funding(order)
    if order.seller_decomposition_version:
        return transition_group(order, seller, action, actor)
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
        set_order_status(order, "QA_PENDING", action="SELLER_PREPARE", actor=actor)
    elif not order.items.filter(seller_stage="PENDING").exists():
        set_order_status(order, "SELLER_CONFIRMED", action="SELLER_PREPARE", actor=actor)
    return True



