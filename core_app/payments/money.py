"""GHS-only transaction amounts, distinct from quantities and calculation rounding."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from re import fullmatch

from core_app.measurements import MAX_MONEY

CENT = Decimal("0.01")
CURRENCY = "GHS"
MAX_PESEWAS = int(MAX_MONEY * 100)


def _decimal(value):
    if type(value) not in (Decimal, int, str):
        raise ValueError("Use Decimal, integer or decimal text")
    if isinstance(value, str) and (len(value) > 40 or not fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)):
        raise ValueError("Invalid monetary text")
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise ValueError("Invalid monetary amount") from exc
    if not amount.is_finite() or not 0 <= amount <= MAX_MONEY:
        raise ValueError("Monetary amount outside supported range")
    return amount


def money(value, *, currency=CURRENCY):
    """Exact external/stored amount. Never round a mismatched provider amount."""
    if currency != CURRENCY:
        raise ValueError("Unsupported currency")
    amount = _decimal(value)
    with localcontext() as ctx:
        ctx.prec = 40
        rounded = amount.quantize(CENT)
        if amount != rounded:
            raise ValueError("Amount is not an exact pesewa")
    return rounded.copy_abs()


def round_calculation(value):
    """Explicit half-up calculation boundary, aligned with existing quote rules."""
    with localcontext() as ctx:
        ctx.prec = 40
        return money(_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP))


def to_minor_units(value, *, currency=CURRENCY):
    with localcontext() as ctx:
        ctx.prec = 40
        return int(money(value, currency=currency) * 100)


def from_minor_units(value, *, currency=CURRENCY):
    if type(value) is not int or not 0 <= value <= MAX_PESEWAS:
        raise ValueError("Invalid minor-unit amount")
    with localcontext() as ctx:
        ctx.prec = 40
        return money(Decimal(value).scaleb(-2), currency=currency)
