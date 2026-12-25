"""Internal radius coverage and immutable destination terms; no monetary changes."""
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from core_app.geo import Coordinate, distance_m, normalized_text, decimal_value
from core_app.grants import lock_actor, shopper_grants
from core_app.location_service import writable_markets
from core_app.models import DeliveryZone, GeoLocation, Market
from core_app.services import record_audit

MAX_ZONES = 100


def enabled():
    return settings.DJANGO_ENV in ("development", "test")


@transaction.atomic
def save_zone(actor, *, market_id, label, coordinate, radius_m, max_accuracy_m, active, zone_id=None, revision=None):
    if not enabled():
        raise PermissionDenied
    lock_actor(actor)
    market = writable_markets(actor).select_for_update(of=("self",)).filter(pk=market_id).first()
    if not market or market.country_ref_id != "GH":
        raise PermissionDenied("Zone unavailable.")
    if (not isinstance(coordinate, Coordinate) or type(radius_m) is not int or not 100 <= radius_m <= 100000
            or type(max_accuracy_m) is not int or not 1 <= max_accuracy_m <= 1000 or type(active) is not bool):
        raise ValidationError("Choose valid zone coverage and accuracy limits.")
    label = normalized_text(label, 100, required=True)
    if zone_id is None:
        if DeliveryZone.objects.filter(market=market).count() >= MAX_ZONES:
            raise ValidationError("Market zone limit reached.")
        zone = DeliveryZone(market=market)
    else:
        zone = DeliveryZone.objects.select_for_update().filter(pk=zone_id, market=market).first()
        if not zone:
            raise PermissionDenied
        if type(revision) is not int or zone.revision != revision:
            raise ValidationError("Zone changed. Reload before editing.")
        zone.revision += 1
    zone.label, zone.latitude, zone.longitude = label, coordinate.latitude, coordinate.longitude
    zone.radius_m, zone.max_accuracy_m, zone.active, zone.updated_by = radius_m, max_accuracy_m, active, actor
    zone.save()
    record_audit(actor, "geo.zone.saved", zone)
    return zone


def requires_destination(market_id):
    return enabled() and DeliveryZone.objects.filter(market_id=market_id).exists()


def destination_terms(actor, market_id, location_id):
    """Caller holds buyer and market row locks, making zone/address changes serial."""
    if not enabled():
        if location_id is not None:
            raise ValueError("Geographic checkout is not enabled.")
        return None
    zones = list(DeliveryZone.objects.filter(market_id=market_id).order_by("pk")[:MAX_ZONES+1])
    if location_id is None:
        if zones:
            raise ValueError("Select and confirm a saved delivery address for this market.")
        return None
    if not shopper_grants(actor).exists():
        raise PermissionDenied
    location = GeoLocation.objects.filter(pk=location_id, owner=actor, kind="BUYER", country_id="GH",
                                          country__active=True).first()
    if not location:
        raise ValueError("Saved address unavailable. Select your own confirmed address.")
    market = Market.objects.filter(pk=market_id, active=True, country_ref_id="GH", country_ref__active=True).first()
    if not market or not zones or len(zones) > MAX_ZONES:
        raise ValueError("Delivery coverage is not configured for this market.")
    if location.source == "GPS" and location.accuracy_m is None:
        raise ValueError("Device accuracy unavailable. Adjust the pin and confirm the address.")
    if not (location.address or location.digital_address):
        raise ValueError("Add a street or digital address to your saved destination.")
    point = Coordinate(location.latitude, location.longitude)
    matches = []
    for zone in zones:
        if not zone.active:
            continue
        distance = distance_m(point, Coordinate(zone.latitude, zone.longitude))
        accuracy = location.accuracy_m or Decimal(0)
        # GPS uncertainty must fit the configured coverage boundary; manual pin is user confirmed, not verified.
        if accuracy <= zone.max_accuracy_m and distance + accuracy <= zone.radius_m:
            matches.append((distance, zone.pk, zone))
    if not matches:
        raise ValueError("Address is outside active coverage or device accuracy is insufficient. Check your pin.")
    distance, _, zone = min(matches, key=lambda item: item[:2])
    return {"version": 1, "location_id": location.pk, "location_revision": location.revision,
            "market_id": market.pk, "country": "GH", "latitude": str(point.latitude), "longitude": str(point.longitude),
            "source": location.source, "accuracy_m": str(location.accuracy_m) if location.accuracy_m is not None else None,
            "confirmed_at": location.confirmed_at.isoformat(), "label": location.label, "region": location.region,
            "district": location.district, "city": location.city, "community": location.community,
            "address": location.address, "landmark": location.landmark, "digital_address": location.digital_address,
            "instructions": location.instructions, "zone_id": zone.pk, "zone_revision": zone.revision,
            "zone_latitude": str(zone.latitude), "zone_longitude": str(zone.longitude),
            "radius_m": zone.radius_m, "max_accuracy_m": zone.max_accuracy_m, "distance_m": distance}


def valid_destination(data, market_id):
    from django.utils.dateparse import parse_datetime
    try:
        if (data["version"] != 1 or data["market_id"] != market_id or data["country"] != "GH" or
                any(type(data[k]) is not int or data[k] < 1 for k in
                    ("location_id", "location_revision", "zone_id", "zone_revision"))):
            return False
        point, center = Coordinate(data["latitude"], data["longitude"]), Coordinate(data["zone_latitude"], data["zone_longitude"])
        distance = distance_m(point, center)
        if type(data["distance_m"]) is not int or distance != data["distance_m"]:
            return False
        radius, limit = data["radius_m"], data["max_accuracy_m"]
        if type(radius) is not int or not 100 <= radius <= 100000 or type(limit) is not int or not 1 <= limit <= 1000:
            return False
        source, accuracy = data["source"], data["accuracy_m"]
        if source not in GeoLocation.Source.values or (source == "GPS") != (accuracy is not None):
            return False
        accuracy = decimal_value(accuracy, 0, 99999999, ".01") if accuracy is not None else Decimal(0)
        when = parse_datetime(data["confirmed_at"])
        if when is None or when.utcoffset() is None or accuracy > limit or distance + accuracy > radius:
            return False
        for key, max_length in (("label",100),("region",120),("district",120),("city",120),("community",120),
                                ("address",255),("landmark",255),("digital_address",40),("instructions",500)):
            if normalized_text(data[key], max_length, required=key == "label") != data[key]:
                return False
        return bool(data["address"] or data["digital_address"])
    except (ValidationError, KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return False


def legacy_address(terms):
    # Retain a single bounded display address for older consumers; full address retained in snapshot.
    return terms["address"] or terms["digital_address"], terms["landmark"]
