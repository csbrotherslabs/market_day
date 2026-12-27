"""Mapbox-specific wire parsing behind provider-independent result contracts.
Live transport disabled by default; tests inject synthetic JSON fixtures.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
import json
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from core_app.geo import Coordinate, decimal_value, normalized_text
from core_app.geocoding import Candidate, GeocodingUnavailable
from core_app.models import MapUsageDay


@dataclass(frozen=True)
class RoadEstimate:
    distance_m: int
    duration_s: int
    provider: str


class RoadProvider(Protocol):
    def estimate(self, origin: Coordinate, destination: Coordinate, *, timeout: float = 3.0) -> RoadEstimate: ...


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@transaction.atomic
def reserve_usage(endpoint, limit):
    if type(limit) is not int or not 1 <= limit <= 100000 or endpoint not in ("directions","geocoding"):
        raise GeocodingUnavailable("Mapping budget unavailable.")
    # One daily shared counter serializes all billable server calls, with per-operation reporting.
    counter, _ = MapUsageDay.objects.select_for_update().get_or_create(day=timezone.localdate(), endpoint="all")
    if counter.attempts >= limit:
        raise GeocodingUnavailable("Mapping budget reached.")
    counter.attempts += 1
    counter.save(update_fields=["attempts"])
    row, _ = MapUsageDay.objects.select_for_update().get_or_create(day=counter.day, endpoint=endpoint)
    row.attempts += 1
    row.save(update_fields=["attempts"])


def live_transport(path, params, *, timeout):
    if (settings.DJANGO_ENV != "development" or not settings.MD7_MAPBOX_LIVE or
            not settings.MD7_MAPBOX_SERVER_TOKEN.startswith(("pk.","sk."))):
        raise GeocodingUnavailable("Live Mapbox not enabled.")
    # Permanent geocoding and Search Box storage rights require separate commercial qualification.
    # Only Directions may be invoked live during development, with explicit request consent.
    if not path.startswith("/directions/v5/mapbox/driving/"):
        raise GeocodingUnavailable("Live search not enabled.")
    reserve_usage("directions", settings.MD7_MAPBOX_DAILY_LIMIT)
    try:
        url = "https://api.mapbox.com" + path + "?" + urlencode({**params,"access_token":settings.MD7_MAPBOX_SERVER_TOKEN})
        with build_opener(NoRedirect()).open(Request(url, headers={"Accept":"application/json"}), timeout=min(3, timeout)) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError
        return json.loads(raw)
    except Exception:
        # Do not propagate token-bearing URLs or provider bodies.
        raise GeocodingUnavailable("Mapping provider temporarily unavailable.") from None


class MapboxAdapter:
    def __init__(self, transport):
        self.transport = transport

    def _candidates(self, data, limit):
        try:
            features = data["features"]
            if not isinstance(features, list) or len(features) > limit:
                raise ValueError
            rows = []
            for row in features:
                props = row["properties"]
                code = props["context"]["country"]["country_code"].upper()
                lng, lat = row["geometry"]["coordinates"]
                if code == "GH":
                    rows.append(Candidate(Coordinate(lat,lng), props["full_address"], code))
            return rows
        except Exception:
            raise GeocodingUnavailable("Invalid search response.") from None

    def forward(self, query, *, timeout, limit):
        query = normalized_text(query, 120, required=True)
        if type(limit) is not int or not 1 <= limit <= 5:
            raise GeocodingUnavailable("Invalid search limit.")
        data = self.transport("/search/geocode/v6/forward",
            {"q":query,"country":"gh","limit":limit,"autocomplete":"false","permanent":"false"}, timeout=timeout)
        return self._candidates(data,limit)

    def reverse(self, coordinate, *, timeout):
        data = self.transport("/search/geocode/v6/reverse",
            {"longitude":str(coordinate.longitude),"latitude":str(coordinate.latitude),"country":"gh","limit":1,"permanent":"false"},timeout=timeout)
        result = self._candidates(data,1)
        return result[0] if result else None

    def estimate(self, origin, destination, *, timeout=3.0):
        if not isinstance(origin,Coordinate) or not isinstance(destination,Coordinate):
            raise GeocodingUnavailable("Invalid route coordinates.")
        path = "/directions/v5/mapbox/driving/" + ";".join(f"{p.longitude},{p.latitude}" for p in (origin,destination))
        try:
            data = self.transport(path,{"overview":"false","steps":"false","alternatives":"false"},timeout=timeout)
            if data["code"] != "Ok" or not isinstance(data["routes"],list) or len(data["routes"]) != 1:
                raise ValueError
            route = data["routes"][0]
            distance = decimal_value(route["distance"],0,10000000,"1")
            duration = decimal_value(route["duration"],0,10000000,"1")
            return RoadEstimate(int(distance),int(duration),"mapbox")
        except Exception:
            raise GeocodingUnavailable("Road estimate unavailable.") from None


def road_estimate(origin, destination, *, provider=None):
    # Inject a fake or alternate provider without changing fulfillment logic.
    return (provider or MapboxAdapter(live_transport)).estimate(origin,destination,timeout=3.0)
