"""Provider-neutral geocoding contract; no enabled remote adapter or private cache in A."""
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Protocol

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError

from core_app.geo import Coordinate, normalized_text


class GeocodingUnavailable(Exception):
    """Safe error: never include provider bodies, search text, coordinates or credentials."""


@dataclass(frozen=True, slots=True)
class Candidate:
    coordinate: Coordinate
    label: str
    country_code: str

    def __post_init__(self):
        if not isinstance(self.coordinate, Coordinate):
            raise ValidationError("Invalid candidate.")
        object.__setattr__(self, "label", normalized_text(self.label, 255, required=True))
        if not isinstance(self.country_code, str) or len(self.country_code) != 2 or not self.country_code.isascii() or not self.country_code.isalpha():
            raise ValidationError("Invalid candidate country.")
        object.__setattr__(self, "country_code", self.country_code.upper())


class Adapter(Protocol):
    def forward(self, query: str, *, timeout: float, limit: int) -> list[Candidate]: ...
    def reverse(self, coordinate: Coordinate, *, timeout: float) -> Candidate | None: ...


class Geocoder:
    """Explicit synthetic adapter injection only; process-local budget, no retries/cache.
    Adapter must enforce transport deadline; distributed quotas and provider approval are future gates.
    """
    def __init__(self, adapter: Adapter | None = None, *, calls_per_minute=20):
        if type(calls_per_minute) is not int or not 1 <= calls_per_minute <= 60:
            raise ValueError("Invalid geocoding budget.")
        self._adapter = adapter
        self._limit = calls_per_minute
        self._lock = Lock()
        self._window = monotonic()
        self._count = 0

    def _request(self, method, value, **kwargs):
        if settings.DJANGO_ENV not in ("development", "test"):
            raise PermissionDenied("Geocoding not active.")
        if self._adapter is None:
            raise GeocodingUnavailable("Geocoding unavailable; choose a pin manually.")
        with self._lock:
            now = monotonic()
            if now - self._window >= 60:
                self._window, self._count = now, 0
            if self._count >= self._limit:
                raise GeocodingUnavailable("Geocoding temporarily unavailable.")
            self._count += 1
        try:
            return getattr(self._adapter, method)(value, timeout=3.0, **kwargs)
        except Exception:
            # Adapter failures are translated at the provider boundary; no retries or
            # chained error which could expose query/coordinates in a traceback.
            raise GeocodingUnavailable("Geocoding temporarily unavailable.") from None

    def forward(self, query):
        query = normalized_text(query, 120, required=True)
        results = self._request("forward", query, limit=5)
        if not isinstance(results, list) or len(results) > 5 or not all(isinstance(c, Candidate) for c in results):
            raise GeocodingUnavailable("Invalid geocoding response.")
        return tuple(results)

    def reverse(self, coordinate):
        if not isinstance(coordinate, Coordinate):
            raise ValidationError("Invalid coordinate.")
        result = self._request("reverse", coordinate)
        if result is not None and not isinstance(result, Candidate):
            raise GeocodingUnavailable("Invalid geocoding response.")
        # Result always describes a suggestion; never replaces the confirmed pin.
        return result
