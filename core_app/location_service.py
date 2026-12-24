"""MD7 scoped confirmed location lifecycle; no production activation."""
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q, Subquery
from django.utils import timezone

from core_app.geo import Coordinate, decimal_value, normalized_text
from core_app.grants import actor_role, grants_for, lock_actor, shopper_grants
from core_app.models import Country, GeoLocation, SellerStore, Market
from core_app.staff_mfa import approved_staff, mfa_satisfied
from core_app.services import record_audit


def _enabled():
    if settings.DJANGO_ENV not in ("development", "test"):
        raise PermissionDenied("Location foundation is not active.")


def _staff_locations(actor):
    if not mfa_satisfied(actor):
        return GeoLocation.objects.none()
    grants = approved_staff(actor, "ADMIN_STAFF").filter(
        source="APPROVED", scope="MARKET", capabilities__code="MARKET_READ")
    markets = grants.values("market_id")
    return GeoLocation.objects.filter(
        Q(market_id__in=Subquery(markets), market__active=True, market__country_ref=F("country_id")) |
        Q(store__market_id__in=Subquery(markets), store__active=True, store__seller__active=True, store__market__active=True, store__market__country_ref=F("country_id"))
    ).exclude(kind=GeoLocation.Kind.BUYER)


def scoped_locations(actor):
    _enabled()
    role = actor_role(actor)
    if role == "BUYER" and shopper_grants(actor).exists():
        return GeoLocation.objects.filter(kind="BUYER", owner_id=actor.pk)
    if role == "SELLER" and grants_for(actor, "SELLER").filter(scope="OWNED").exists():
        return GeoLocation.objects.filter(kind="STORE", store__seller__user_id=actor.pk, store__seller__active=True,
                                          store__active=True, store__market__active=True, store__market__country_ref=F("country_id"))
    if role == "ADMIN_STAFF":
        return _staff_locations(actor)
    return GeoLocation.objects.none()


def writable_markets(actor):
    if actor_role(actor) != "ADMIN_STAFF" or not mfa_satisfied(actor):
        return Market.objects.none()
    grants = approved_staff(actor, "ADMIN_STAFF").filter(source="APPROVED", scope="MARKET",
        capabilities__code="MARKET_READ").filter(capabilities__code="LOCATION_MANAGE")
    return Market.objects.filter(pk__in=Subquery(grants.values("market_id")), active=True, country_ref__active=True)


def writable_stores(actor):
    if actor_role(actor) != "SELLER" or not grants_for(actor, "SELLER").filter(scope="OWNED").exists():
        return SellerStore.objects.none()
    return SellerStore.objects.filter(seller__user_id=actor.pk, seller__active=True, active=True,
        market__active=True, market__country_ref__active=True)


def can_edit(actor, location):
    role = actor_role(actor)
    if role == "BUYER":
        return location.kind == "BUYER" and location.owner_id == actor.pk and shopper_grants(actor).exists()
    if role == "SELLER":
        return location.kind == "STORE" and writable_stores(actor).filter(pk=location.store_id).exists()
    return location.kind in ("MARKET", "COLLECTION", "QA", "HUB") and writable_markets(actor).filter(pk=location.market_id).exists()


@transaction.atomic
def confirm_location(actor, *, coordinate, country_code, label, source, confirmed, store_id=None,
                     accuracy_m=None, region="", district="", city="", community="", address="",
                     landmark="", digital_address="", instructions="", kind=None, market_id=None,
                     location_id=None, revision=None, make_default=False):
    """Create a selected point, never infer it from legacy coordinates or geocoder output."""
    _enabled()
    lock_actor(actor)
    if confirmed is not True or not isinstance(coordinate, Coordinate):
        raise ValidationError("Explicit location confirmation required.")
    if source not in GeoLocation.Source.values:
        raise ValidationError("Invalid location source.")
    if accuracy_m is not None:
        if source != "GPS":
            raise ValidationError("Accuracy is only applicable to device observations.")
        accuracy_m = decimal_value(accuracy_m, 0, 99999999, ".01")
    if not isinstance(country_code, str) or len(country_code) != 2:
        raise ValidationError("Invalid country.")
    country = Country.objects.filter(pk=country_code.upper(), active=True).first()
    if not country:
        raise ValidationError("Unsupported country.")
    role = actor_role(actor)
    if role == "BUYER" and store_id is None and market_id is None and kind in (None, "BUYER") and shopper_grants(actor).exists():
        scope = {"kind": "BUYER", "owner": actor}
    elif role == "SELLER" and kind in (None, "STORE") and market_id is None and isinstance(store_id, int) and not isinstance(store_id, bool) and grants_for(actor, "SELLER").filter(scope="OWNED").exists():
        store = SellerStore.objects.select_for_update(of=("self",)).filter(
            pk=store_id, seller__user_id=actor.pk, seller__active=True, active=True,
            market__active=True, market__country_ref=country).first()
        if not store:
            raise PermissionDenied("Location unavailable.")
        if location_id is None and GeoLocation.objects.filter(store=store, kind="STORE").exists():
            raise ValidationError("Store location already recorded; edit the existing location.")
        scope = {"kind": "STORE", "store": store}
    elif role == "ADMIN_STAFF" and store_id is None and kind in ("MARKET", "COLLECTION", "QA", "HUB"):
        market = writable_markets(actor).select_for_update(of=("self",)).filter(pk=market_id, country_ref=country).first()
        if not market:
            raise PermissionDenied("Location unavailable.")
        scope = {"kind": kind, "market": market}
        if location_id is None and kind == "MARKET" and GeoLocation.objects.filter(**scope).exists():
            raise ValidationError("Market location already recorded; edit the existing location.")
    else:
        raise PermissionDenied("Location unavailable.")
    values = {key: normalized_text(value, limit, required=key == "label") for key, value, limit in (
        ("label", label, 100), ("region", region, 120), ("district", district, 120),
        ("city", city, 120), ("community", community, 120), ("address", address, 255),
        ("landmark", landmark, 255), ("digital_address", digital_address, 40), ("instructions", instructions, 500))}
    if type(make_default) is not bool or (make_default and scope["kind"] != "BUYER"):
        raise ValidationError("Only buyer addresses may be default.")
    location = None
    if location_id is not None:
        location = GeoLocation.objects.select_for_update().filter(pk=location_id, **scope).first()
        if not location:
            raise PermissionDenied("Location unavailable.")
        if type(revision) is not int or location.revision != revision:
            raise ValidationError("Location changed. Reload before editing.")
    if make_default:
        others = GeoLocation.objects.filter(owner=actor, kind="BUYER", is_default=True)
        if location:
            others = others.exclude(pk=location.pk)
        others.update(is_default=False, revision=F("revision") + 1)
    values.update(country=country, latitude=coordinate.latitude, longitude=coordinate.longitude,
        source=source, accuracy_m=accuracy_m, confirmed_at=timezone.now(), is_default=make_default)
    if location is None:
        location = GeoLocation.objects.create(**scope, **values)
        action = "geo.location.confirmed"
    else:
        for key, value in values.items():
            setattr(location, key, value)
        location.revision += 1
        location.save(update_fields=[*values, "revision"])
        action = "geo.location.revised"
    record_audit(actor, action, location)
    return location


@transaction.atomic
def address_action(actor, location_id, revision, action):
    _enabled()
    lock_actor(actor)
    if actor_role(actor) != "BUYER" or not shopper_grants(actor).exists():
        raise PermissionDenied("Location unavailable.")
    location = GeoLocation.objects.select_for_update().filter(pk=location_id, owner=actor, kind="BUYER").first()
    if not location:
        raise PermissionDenied("Location unavailable.")
    if type(revision) is not int or revision != location.revision:
        raise ValidationError("Location changed. Reload before editing.")
    if action == "default":
        if not location.is_default:
            GeoLocation.objects.filter(owner=actor, kind="BUYER", is_default=True).update(
                is_default=False, revision=F("revision") + 1)
            location.is_default = True
            location.revision += 1
            location.save(update_fields=["is_default", "revision"])
            record_audit(actor, "geo.location.default", location)
    elif action == "delete":
        record_audit(actor, "geo.location.deleted", location)
        location.delete()
    else:
        raise ValidationError("Invalid action.")


def locations_in_bounds(actor, *, country_code, kind, southwest, northeast):
    """Bounded internal viewport query, scope first; handles antimeridian crossing."""
    if (not isinstance(southwest, Coordinate) or not isinstance(northeast, Coordinate)
            or southwest.latitude > northeast.latitude or kind not in GeoLocation.Kind.values
            or not isinstance(country_code, str) or len(country_code) != 2):
        raise ValidationError("Invalid location bounds.")
    longitude = (Q(longitude__gte=southwest.longitude, longitude__lte=northeast.longitude)
                 if southwest.longitude <= northeast.longitude else
                 Q(longitude__gte=southwest.longitude) | Q(longitude__lte=northeast.longitude))
    return scoped_locations(actor).filter(longitude, country_id=country_code.upper(), kind=kind,
        latitude__gte=southwest.latitude, latitude__lte=northeast.latitude).order_by("pk")[:100]
