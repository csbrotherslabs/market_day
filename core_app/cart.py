"""Session-scoped authoritative carts; callers hold the shopper actor lock for writes."""
from dataclasses import dataclass
from django.core.exceptions import PermissionDenied
from django.utils.crypto import salted_hmac

from core_app.models import ShoppingCart
from core_app.ordering import MAX_CART_ITEMS, cart_quantity_text, valid_cart_key
from core_app.measurements import decimal_text
from decimal import Decimal


@dataclass
class CartState:
    items: dict
    revision: int = 0
    needs_reset: bool = False


def normalize(raw):
    """Bound storage; preserve recoverable offer IDs, never silently clamp quantities."""
    if not isinstance(raw, dict) or len(raw) > MAX_CART_ITEMS:
        return CartState({}, needs_reset=True)
    items, invalid = {}, False
    for key, value in raw.items():
        if not valid_cart_key(key):
            invalid = True
            continue
        try:
            items[key] = decimal_text(Decimal(cart_quantity_text(value)))
        except ValueError:
            items[key] = ""  # explicit recovery/removal required
    return CartState(items, needs_reset=invalid)


def read_cart(request):
    if hasattr(request, "_shopping_cart"):
        return request._shopping_cart
    row = ShoppingCart.objects.filter(session_id=request.session.session_key).first()
    if row is not None:
        if row.buyer_id != request.user.pk:
            raise PermissionDenied("Cart access is not granted.")
        state = normalize(row.items)
        state.revision = row.revision
        state.needs_reset = state.needs_reset or row.needs_reset
    else:
        state = normalize(request.session.get("cart", {}))
    request._shopping_cart = state
    return state


def write_cart(request, state, items, *, needs_reset=False):
    """The role-required POST transaction holds the actor lock; never trust the session mirror."""
    if state.items == items and state.needs_reset == needs_reset:
        return state
    revision = state.revision + 1
    ShoppingCart.objects.update_or_create(session_id=request.session.session_key,
        defaults={"buyer_id": request.user.pk, "items": items, "revision": revision, "needs_reset": needs_reset})
    state = CartState(items, revision, needs_reset)
    request._shopping_cart = state
    # Compatibility with existing session consumers and session rotation only.
    request.session["cart"] = items.copy()
    return state


def expected_revision(request, state):
    return request.POST.get("cart_revision") == str(state.revision)


def quote_context(request, state):
    # Never include the actual authenticated session key in a client-visible quote.
    return [salted_hmac("md4-cart-scope", request.session.session_key).hexdigest(), state.revision]
