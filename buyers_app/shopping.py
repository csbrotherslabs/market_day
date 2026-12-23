"""Read-only shopping presentation; checkout remains owned by core_app.ordering."""
from decimal import Decimal, ROUND_HALF_UP
from core_app.measurements import offer_measurement, decimal_text
from core_app.ordering import cart_totals, priced_line, purchasable_products, valid_cart_key, MAX_CART_ITEMS


def decorate_line(item):
    product = item["product"]
    maximum = item["minimum"] + ((product.available_qty - item["minimum"]) // item["increment"]) * item["increment"]
    item["maximum"] = maximum
    item["can_decrease"] = item["qty"] > item["minimum"]
    item["can_increase"] = item["qty"] + item["increment"] <= maximum
    item["quantity_text"] = decimal_text(item["qty"])
    original = (product.price * item["qty"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    item["saving"] = original - item["line_total"]
    return item


def group_lines(items):
    groups = {}
    for item in items:
        product = item["product"]
        group = groups.setdefault(product.store_id, {"store": product.store, "market": product.store.market,
                                                     "seller": product.seller, "items": []})
        group["items"].append(decorate_line(item))
    return list(groups.values())


def shopping_context(cart, *, revision=0, needs_reset=False):
    if not isinstance(cart, dict) or len(cart) > MAX_CART_ITEMS:
        cart, needs_reset = {}, True
    keys = [key for key in cart if valid_cart_key(key)]
    products = {str(product.pk): product for product in
                purchasable_products().filter(pk__in=keys).order_by("pk")}
    items, unavailable = [], []
    malformed = needs_reset
    for key, value in cart.items():
        if not valid_cart_key(key):
            malformed = True
            continue
        product = products.get(key)
        if not product:
            unavailable.append({"id": key, "reason": "This product is no longer available."})
            continue
        try:
            items.append(priced_line(product, value))
        except ValueError as exc:
            row = {"id": key, "product": product, "reason": str(exc)}
            # Restore a valid minimum only on an explicit customer action.
            try:
                rule = offer_measurement(product)
                priced_line(product, rule.minimum)
                row["recovery_quantity"] = decimal_text(rule.minimum)
            except ValueError:
                pass
            unavailable.append(row)
    groups = group_lines(items)
    mixed = len({group["market"].pk for group in groups}) > 1
    invalid = bool(unavailable or malformed)
    total_error = ""
    subtotal = fee = total = None
    if items and not invalid:
        try:
            subtotal, fee, total = cart_totals(items)
        except ValueError as exc:
            invalid = True
            total_error = str(exc)
    return {"items": items, "groups": groups, "unavailable": unavailable, "malformed": malformed,
            "invalid": invalid, "mixed_markets": mixed, "total_error": total_error,
            "subtotal": subtotal, "delivery_fee": fee, "total": total,
            "savings": sum((item["saving"] for item in items), Decimal("0")),
            "cart_size": len(cart), "cart_revision": revision, "can_checkout": bool(items and not invalid and not mixed)}


def checkout_context(items, subtotal, fee, total):
    return {"items": items, "groups": group_lines(items), "subtotal": subtotal, "delivery_fee": fee,
            "total": total, "savings": sum((item["saving"] for item in items), Decimal("0")),
            "cart_size": len(items), "market": items[0]["product"].store.market}

