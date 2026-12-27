"""MD7 bounded WGS84 coordinates and straight-line distance, never road routing."""
from dataclasses import dataclass
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from math import atan2, cos, radians, sin, sqrt

from django.core.exceptions import ValidationError


def decimal_value(raw, lower, upper, scale):
    # Reject bools, non-finite numbers, unbounded inputs, and out-of-range values
    # before rounding (rather than rounding an invalid value onto the boundary).
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float, Decimal)):
        raise ValidationError("Invalid numeric value.")
    try:
        text = str(raw)
        if len(text) > 40:
            raise ValueError
        value = Decimal(text)
        if not value.is_finite() or not lower <= value <= upper:
            raise ValueError
        return value.quantize(Decimal(scale), rounding=ROUND_HALF_UP)
    except (DecimalException, ValueError):
        raise ValidationError("Invalid numeric value.") from None


@dataclass(frozen=True, slots=True)
class Coordinate:
    latitude: Decimal
    longitude: Decimal

    def __post_init__(self):
        object.__setattr__(self, "latitude", decimal_value(self.latitude, -90, 90, ".000001"))
        object.__setattr__(self, "longitude", decimal_value(self.longitude, -180, 180, ".000001"))


def distance_m(first: Coordinate, second: Coordinate) -> int:
    """Rounded approximate great-circle meters. Does not establish serviceability."""
    lat1, lat2 = radians(float(first.latitude)), radians(float(second.latitude))
    dlat = lat2 - lat1
    dlng = radians(float(second.longitude - first.longitude))
    a = sin(dlat / 2)**2 + cos(lat1) * cos(lat2) * sin(dlng / 2)**2
    a = min(1.0, max(0.0, a))
    return round(6371008.8 * 2 * atan2(sqrt(a), sqrt(1 - a)))


def normalized_text(raw, limit, *, required=False):
    if not isinstance(raw, str) or len(raw) > limit or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ValidationError("Invalid location text.")
    value = " ".join(raw.split())
    if required and not value:
        raise ValidationError("Location label required.")
    return value
