"""Nearby markets from coarse shopping context, independent from checkout coverage."""
from decimal import Decimal
from math import cos, radians
from django.conf import settings
from core_app.geo import Coordinate, distance_m
from core_app.models import GeoLocation
from core_app.catalog_policy import ghana_markets

RADIUS_M = 15000
MAX_CANDIDATES = 500


def nearby_market_ids(point, radius_m=RADIUS_M):
    """Confirmed market reference points only; bounding box then exact radius.
    Fail closed rather than return a truncated, falsely ranked candidate set.
    Ghana-only, no polar/antimeridian cases.
    """
    if not isinstance(point, Coordinate) or not 1 <= radius_m <= 50000 or not (
        3 <= point.latitude <= 13 and -5 <= point.longitude <= 3):
        return []
    lat_span = Decimal(str(radius_m / 110000))
    lon_span = Decimal(str(radius_m / (110000 * cos(radians(float(point.latitude))))))
    qs = GeoLocation.objects.filter(kind="MARKET", country_id="GH", country__active=True,
        market__in=ghana_markets(), market__country_ref_id="GH",
        latitude__range=(point.latitude-lat_span, point.latitude+lat_span),
        longitude__range=(point.longitude-lon_span, point.longitude+lon_span))
    # Optional extension path prefilters at a slightly larger radius; Python is authoritative.
    if getattr(settings, "MD7_POSTGIS_ENABLED", False):
        from core_app.postgis import nearby_prefilter
        qs = nearby_prefilter(qs, point, radius_m)
    rows = list(qs.order_by("pk").values_list("market_id","latitude","longitude")[:MAX_CANDIDATES+1])
    if len(rows) > MAX_CANDIDATES:
        return []
    found = []
    for market_id, latitude, longitude in rows:
        distance = distance_m(point, Coordinate(latitude,longitude))
        if distance <= radius_m:
            found.append((distance,market_id))
    return [market_id for _,market_id in sorted(found)]


def shopping_point(request):
    # Only the newly selected coarse reference is used; never import old precise profile GPS.
    raw = request.session.get("md7_shopping_point")
    if not isinstance(raw, list) or len(raw) != 2:
        return None
    try:
        return Coordinate(*raw)
    except Exception:
        return None


def reverse_geocode_coordinates(latitude, longitude):
    """Local reference resolution for shopping context; no external GPS transfer."""
    ids = nearby_market_ids(Coordinate(latitude,longitude))
    market = ghana_markets().filter(pk=ids[0]).first() if ids else None
    if not market:
        return {"city":"Unknown Location"}
    # Store coarse reference, not the exact device coordinates.
    return {"city":market.city,"region":market.region,"country":"Ghana",
            "latitude":None,"longitude":None,"reference_market":market.pk}

def request_nearby_ids(request):
    if not hasattr(request,"_md7_nearby_ids"):
        point = shopping_point(request)
        request._md7_nearby_ids = nearby_market_ids(point) if point is not None else None
    return request._md7_nearby_ids


def rank_markets(request, queryset):
    from django.db.models import Case, When, Value, IntegerField
    ids = request_nearby_ids(request)
    if not ids:
        return queryset.order_by("name","pk")
    return queryset.order_by(Case(*[When(pk=pk,then=Value(i)) for i,pk in enumerate(ids)],
        default=Value(len(ids)),output_field=IntegerField()),"name","pk")
