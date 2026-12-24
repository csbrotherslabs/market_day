"""Durable versioned quote evidence. No price, fee or reservation policy mutation."""
import hashlib
import json
from datetime import timedelta
from decimal import Decimal

from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from core_app.grants import lock_actor, shopper_grants
from core_app.measurements import decimal_text, line_total, money, MAX_QUANTITY
from core_app.models import CheckoutQuote

QUOTE_SALT = "md1-c16-checkout"
QUOTE_SECONDS = 900
QUOTE_VERSION = 2
CURRENCY = "GHS"


def quote_snapshot(items, subtotal, fee, total, *, destination=None):
    """Use observed identities, regular/effective prices and rounded amounts, not today's data later."""
    lines = []
    for item in items:
        product = item["product"]
        lines.append({
            "offer_id": product.pk, "seller_id": product.seller_id,
            "store_id": product.store_id, "store_name": product.store.name,
            "market_id": product.store.market_id, "market_name": product.store.market.name,
            "catalog_id": product.catalog_id, "catalog_code": product.catalog.code if product.catalog_id else None,
            "catalog_name": product.catalog.name if product.catalog_id else None,
            "product_name": product.name, "unit": product.unit,
            "quantity": decimal_text(item["qty"]), "regular_price": decimal_text(money(product.price)),
            "unit_price": decimal_text(item["unit_price"]), "line_total": decimal_text(item["line_total"]),
        })
    result = {"version": QUOTE_VERSION, "currency": CURRENCY, "lines": lines,
            "subtotal": decimal_text(subtotal), "delivery_fee": decimal_text(fee), "total": decimal_text(total)}
    if destination is not None:
        result["destination"] = destination
    return result


def fingerprint(snapshot, cart_context):
    raw = json.dumps([snapshot, cart_context], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


@transaction.atomic
def store_quote(user, snapshot, *, cart_context=None):
    lock_actor(user)
    if not shopper_grants(user).exists():
        raise PermissionDenied("Shopping access is not granted")
    now = timezone.now()
    digest = fingerprint(snapshot, cart_context)
    # Identical unconsumed session quote refreshes reuse the original expiry; no stock held.
    existing = CheckoutQuote.objects.filter(buyer=user, fingerprint=digest, expires_at__gt=now,
        placed_order__isnull=True).order_by("-issued_at").first()
    record = existing or CheckoutQuote(buyer=user, fingerprint=digest, snapshot=snapshot,
        cart_context=cart_context, issued_at=now, expires_at=now + timedelta(seconds=QUOTE_SECONDS))
    if not snapshot_valid(record):
        raise ValueError("Invalid checkout quotation. Review the current cart.")
    if existing is None:
        record.save(force_insert=True)
    return record


def quote_token(record):
    return signing.dumps({"version": QUOTE_VERSION, "buyer": record.buyer_id,
                          "key": str(record.pk), "fingerprint": record.fingerprint}, salt=QUOTE_SALT)


def snapshot_valid(record):
    """Validate stored evidence without consulting mutable seller offers."""
    try:
        snapshot = record.snapshot
        if (snapshot["version"] != QUOTE_VERSION or snapshot["currency"] != CURRENCY or
                record.fingerprint != fingerprint(snapshot, record.cart_context) or
                record.expires_at - record.issued_at != timedelta(seconds=QUOTE_SECONDS)):
            return False
        lines = snapshot["lines"]
        if not isinstance(lines, list) or not 1 <= len(lines) <= 100:
            return False
        seen = set()
        markets = set()
        amounts = []
        for row in lines:
            for field in ("offer_id", "seller_id", "store_id", "market_id"):
                if type(row[field]) is not int or row[field] <= 0:
                    return False
            if any(not isinstance(row[field], str) for field in ("product_name", "store_name", "market_name")):
                return False
            if row["catalog_id"] is not None:
                if (type(row["catalog_id"]) is not int or row["catalog_id"] <= 0 or
                        not isinstance(row["catalog_code"], str) or not isinstance(row["catalog_name"], str)):
                    return False
            elif row["catalog_code"] is not None or row["catalog_name"] is not None:
                return False
            if row["offer_id"] in seen or not isinstance(row["unit"], str) or not row["unit"].strip():
                return False
            seen.add(row["offer_id"])
            markets.add(row["market_id"])
            qty = Decimal(row["quantity"])
            price = money(row["unit_price"])
            regular = money(row["regular_price"])
            amount = line_total(price, qty)
            if (not qty.is_finite() or not 0 < qty <= MAX_QUANTITY or qty != qty.quantize(Decimal(".001"))
                    or price > regular or Decimal(row["unit_price"]) != price or Decimal(row["regular_price"]) != regular
                    or Decimal(row["line_total"]) != amount):
                return False
            amounts.append(amount)
        if "destination" in snapshot:
            from core_app.delivery_zones import valid_destination
            if len(markets) != 1 or not valid_destination(snapshot["destination"], next(iter(markets))):
                return False
        subtotal = money(sum(amounts, Decimal(0)))
        fee = money(snapshot["delivery_fee"])
        return (len(markets) == 1 and Decimal(snapshot["subtotal"]) == subtotal and
                Decimal(snapshot["delivery_fee"]) == fee and Decimal(snapshot["total"]) == money(subtotal + fee))
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return False


def quote_matches_order(record, order):
    """Compare immutable terms against persisted transaction facts, not the live catalog."""
    try:
        snapshot = record.snapshot
        if (order.checkout_key != record.pk or order.buyer_id != record.buyer_id or
                order.destination_snapshot != snapshot.get("destination") or
                (order.subtotal, order.delivery_fee, order.total) != tuple(
                    Decimal(snapshot[field]) for field in ("subtotal", "delivery_fee", "total"))):
            return False
        if order.destination_snapshot is not None:
            from core_app.delivery_zones import legacy_address
            if (order.delivery_address, order.delivery_landmark) != legacy_address(order.destination_snapshot):
                return False
        expected = sorted((row["offer_id"], row["seller_id"], row["unit"], Decimal(row["quantity"]),
                           Decimal(row["unit_price"]), Decimal(row["line_total"])) for row in snapshot["lines"])
        actual = sorted((row.product_id, row.seller_id, row.unit_snapshot, row.qty_requested,
                         row.unit_price, row.line_total) for row in order.items.all())
        return expected == actual and {row["market_id"] for row in snapshot["lines"]} == {order.market_id}
    except (TypeError, KeyError, ValueError, ArithmeticError, AttributeError):
        return False
