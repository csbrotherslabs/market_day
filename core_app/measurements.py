"""Canonical quantity and money primitives; no implicit unit conversion."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from dataclasses import dataclass

@dataclass(frozen=True)
class Measurement:
    unit: str
    minimum: Decimal
    increment: Decimal

RULES = {
    'kg': Measurement('kg', Decimal('0.25'), Decimal('0.25')),
    'litre': Measurement('litre', Decimal('0.5'), Decimal('0.5')),
    'piece': Measurement('piece', Decimal('1'), Decimal('1')),
}
MAX_QUANTITY = Decimal('2147483647')
MAX_MONEY = Decimal('99999999.99')

def measurement(unit):
    try:
        return RULES[unit]
    except KeyError as exc:
        raise ValueError('Unsupported standardized unit') from exc

def quantity(value, rule, *, inventory=False):
    try:
        if isinstance(value, (float, bool)):
            raise ValueError('Use decimal text or integer quantities')
        amount = Decimal(value)
        if not amount.is_finite() or not 0 <= amount <= MAX_QUANTITY:
            raise ValueError('Quantity out of range')
        if amount != amount.quantize(Decimal('0.001')):
            raise ValueError('Quantity precision exceeds three decimal places')
        if inventory:
            if rule.unit == 'piece' and amount != amount.to_integral_value():
                raise ValueError('Pieces must be whole numbers')
        elif amount < rule.minimum or (amount - rule.minimum) % rule.increment:
            raise ValueError('Quantity does not meet purchase rules')
        return amount
    except (InvalidOperation, TypeError, OverflowError) as exc:
        raise ValueError('Invalid quantity') from exc

def money(value):
    try:
        if isinstance(value, (float, bool)):
            raise ValueError('Use decimal money')
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0:
            raise ValueError('Invalid monetary amount')
        rounded = amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if rounded > MAX_MONEY:
            raise ValueError('Monetary amount exceeds storage capacity')
        return rounded
    except (InvalidOperation, TypeError, OverflowError) as exc:
        raise ValueError('Invalid monetary amount') from exc

def line_total(unit_price, amount):
    return money(money(unit_price) * amount)
