"""Development-only ephemeral, consent-bound GPS; never custody or delivery evidence."""
import hashlib
import json
import time
from math import ceil, atan2, cos, sin, radians, degrees
from uuid import uuid4
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from core_app import custody
from core_app.geo import Coordinate, decimal_value, distance_m
from core_app.delivery_zones import valid_destination
from core_app.grants import actor_role, shopper_grants
from core_app.models import CustodyDispatch, Order, DeliveryAssignment

TTL = 90
FRESH_SECONDS = 35
SESSION_SECONDS = 1800
MIN_INTERVAL = 10


class TrackingUnavailable(Exception):
    pass


class RedisTrackingStore:
    """Single latest sample per driver, CAS across workers; no SQL or queue of fixes."""
    def __init__(self, url):
        import redis
        self.client = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2,
                                          decode_responses=True, retry_on_timeout=False)

    def read(self, driver_id):
        from redis.exceptions import RedisError
        try:
            raw = self.client.get(f"md7:tracking:v1:{driver_id}")
            return json.loads(raw) if raw else None
        except (RedisError, ValueError):
            raise TrackingUnavailable from None

    def change(self, driver_id, operation):
        from redis.exceptions import RedisError, WatchError
        key = f"md7:tracking:v1:{driver_id}"
        for _ in range(3):
            try:
                with self.client.pipeline() as pipe:
                    pipe.watch(key)
                    raw = pipe.get(key)
                    updated, result = operation(json.loads(raw) if raw else None)
                    pipe.multi()
                    if updated is None:
                        pipe.delete(key)
                    else:
                        pipe.set(key, json.dumps(updated, separators=(",", ":")), ex=TTL)
                    pipe.execute()
                    return result
            except WatchError:
                continue
            except (RedisError, json.JSONDecodeError):
                raise TrackingUnavailable from None
        raise TrackingUnavailable


def enabled():
    return custody.enabled() and bool(settings.MD7_TRACKING_REDIS_URL)


def store():
    if not enabled():
        raise TrackingUnavailable
    return RedisTrackingStore(settings.MD7_TRACKING_REDIS_URL)


def binding(session_key):
    if not session_key:
        raise PermissionDenied
    return hashlib.sha256(session_key.encode()).hexdigest()


def eligible(order):
    if not custody.enabled() or order.status != "OUT_FOR_DELIVERY" or order.fulfillment_version != 1:
        raise PermissionDenied
    if not valid_destination(order.destination_snapshot, order.market_id):
        raise PermissionDenied
    d = CustodyDispatch.objects.filter(
        assignment__order=order, version=F("assignment__dispatch_version"),
        driver_id=F("assignment__driver_id"), assignment__status="ACCEPTED",
        assignment__picked_up_at__isnull=False, receipt__isnull=False, issue__isnull=True,
        decision__accepted=True, receipt__actor_id=F("driver_id"),
        receipt__created_at=F("assignment__picked_up_at"),
    ).select_related("driver__profile", "assignment", "release").first()
    if not d or not custody.driver_applications().filter(user_id=d.driver_id, market_id=order.market_id).exists():
        raise PermissionDenied
    return d


def driver_context(actor, order_id):
    order = Order.objects.filter(pk=order_id, deliveryassignment__driver=actor).first()
    if not order or actor_role(actor) != "DRIVER":
        raise PermissionDenied
    d = eligible(order)
    if d.driver_id != actor.pk:
        raise PermissionDenied
    return order, d


def buyer_context(actor, order_id):
    order = Order.objects.filter(pk=order_id, buyer=actor).first()
    if not order or not shopper_grants(actor).exists():
        raise PermissionDenied
    return order, eligible(order)


def destination(order):
    data = order.destination_snapshot
    return Coordinate(data["latitude"], data["longitude"])


def _matches(state, d, generation):
    return (state and state.get("dispatch") == d.pk and state.get("version") == d.version
            and state.get("generation") == generation and time.time() < state.get("expires", 0))


def _owned(state, d, user, session_key, nonce):
    if (not _matches(state, d, user.profile.session_generation)
            or state["binding"] != binding(session_key) or state["nonce"] != nonce):
        raise PermissionDenied


@transaction.atomic
def start(actor, order_id, session_key, consent, ops_consent=False):
    if consent is not True or type(ops_consent) is not bool:
        raise ValidationError("Explicit consent required.")
    # Match custody mutation lock order. No private coordinate accepted before scope check.
    fresh = User.objects.select_for_update().get(pk=actor.pk)
    fresh._workspace_context = getattr(actor, "_workspace_context", None)
    if fresh.profile.session_generation != actor.profile.session_generation:
        raise PermissionDenied
    Order.objects.select_for_update(of=("self",)).filter(pk=order_id, deliveryassignment__driver=fresh).first()
    order, d = driver_context(fresh, order_id)
    now = time.time()
    state = {"dispatch": d.pk, "version": d.version, "generation": fresh.profile.session_generation,
             "binding": binding(session_key), "nonce": uuid4().hex, "expires": now + SESSION_SECONDS,
             "started": now, "seq": 0, "sample": None, "ops_consent": ops_consent}
    def replace(old):
        if old and now - old.get("started", 0) < 5:
            raise ValidationError("Wait before starting another session.")
        return state, {"session": state["nonce"], "expires_in": SESSION_SECONDS}
    return store().change(fresh.pk, replace)


def direction(first, second):
    """Compass guidance only, not a turn-by-turn instruction."""
    a,b=radians(float(first.latitude)),radians(float(second.latitude))
    delta=radians(float(second.longitude-first.longitude))
    bearing=(degrees(atan2(sin(delta)*cos(b),cos(a)*sin(b)-sin(a)*cos(b)*cos(delta)))+360)%360
    return ("N","NE","E","SE","S","SW","W","NW")[round(bearing/45)%8]


def _sample(data, now):
    if not isinstance(data, dict) or set(data) != {"session", "seq", "latitude", "longitude", "accuracy", "observed_at"}:
        raise ValidationError("Invalid observation.")
    seq, observed = data["seq"], data["observed_at"]
    if type(seq) is not int or not 1 <= seq <= 1000000 or type(observed) is not int:
        raise ValidationError("Invalid observation.")
    if not (now - 30 <= observed / 1000 <= now + 5):
        raise ValidationError("Observation is stale or future-dated.")
    point = Coordinate(data["latitude"], data["longitude"])
    accuracy = ceil(decimal_value(data["accuracy"], 0, 1000, ".001"))
    return {"lat": str(point.latitude), "lng": str(point.longitude), "accuracy": accuracy,
            "observed": observed, "received": now}


@transaction.atomic
def ingest(actor, order_id, session_key, data):
    fresh = User.objects.select_for_update().get(pk=actor.pk)
    fresh._workspace_context = getattr(actor, "_workspace_context", None)
    if fresh.profile.session_generation != actor.profile.session_generation:
        raise PermissionDenied
    Order.objects.select_for_update(of=("self",)).filter(pk=order_id, deliveryassignment__driver=fresh).first()
    order, d = driver_context(fresh, order_id)
    now = time.time()
    sample = _sample(data, now)
    point = Coordinate(sample["lat"], sample["lng"])
    target = destination(order)
    sample["distance"] = distance_m(point, target)
    sample["direction"] = direction(point, target)
    def update(state):
        _owned(state, d, fresh, session_key, data["session"])
        prior = state["sample"]
        if data["seq"] <= state["seq"] or (prior and sample["observed"] <= prior["observed"]):
            raise ValidationError("Duplicate or out-of-order observation.")
        if prior and now - prior["received"] < MIN_INTERVAL:
            raise ValidationError("Wait for the next tracking interval.")
        # Reject implausible jumps; accuracy is self-reported, never proof.
        if prior:
            elapsed = (sample["observed"] - prior["observed"]) / 1000
            moved = distance_m(Coordinate(prior["lat"], prior["lng"]), Coordinate(sample["lat"], sample["lng"]))
            if moved > 55 * elapsed + prior["accuracy"] + sample["accuracy"]:
                raise ValidationError("Inconsistent GPS observation.")
        sample["eta"] = None
        if prior and prior["accuracy"] <= 50 and sample["accuracy"] <= 50:
            elapsed = (sample["observed"] - prior["observed"]) / 1000
            progress = prior["distance"] - sample["distance"]
            if 8 <= elapsed <= 45 and progress > prior["accuracy"] + sample["accuracy"]:
                speed = progress / elapsed
                if 0.8 <= speed <= 25:
                    # Straight-line observed closing-rate projection, not road ETA.
                    minutes = sample["distance"] / speed / 60
                    if minutes <= 60:
                        sample["eta"] = [max(1, int(minutes * 0.7)), max(2, int(minutes * 1.8) + 2)]
        state.update(seq=data["seq"], sample=sample)
        return state, projection(sample, driver=True, now=now)
    return store().change(fresh.pk, update)


def stop(actor, order_id, session_key, nonce):
    # Consent withdrawal is possible even after custody ends. Only the matching
    # browser and exact order/driver session can delete; old tabs cannot stop new ones.
    def remove(state):
        if (not state or state["binding"] != binding(session_key) or state["nonce"] != nonce
                or not CustodyDispatch.objects.filter(pk=state["dispatch"], driver=actor,
                        assignment__order_id=order_id).exists()):
            raise PermissionDenied
        return None, {"state": "STOPPED"}
    return store().change(actor.pk, remove)


def projection(sample, *, driver=False, now=None):
    now = time.time() if now is None else now
    if sample is None:
        return {"state": "WAITING"}
    age = max(0, int(now - sample["received"]), int(now - sample["observed"] / 1000))
    if age > FRESH_SECONDS or now - sample["observed"] / 1000 > FRESH_SECONDS:
        return {"state": "STALE", "age_seconds": age}
    if sample["accuracy"] > 100:
        return {"state": "LOW_ACCURACY", "age_seconds": age}
    distance = sample["distance"]
    near = distance + sample["accuracy"] <= 150
    result = {"state": "NEARBY" if near else "LIVE", "age_seconds": age,
              "eta_minutes": sample["eta"], "estimate_kind": "straight-line closing-rate, not road ETA"}
    if driver:
        result.update(distance_m=distance, accuracy_m=sample["accuracy"], compass=sample.get("direction") if distance > sample["accuracy"] else None)
    elif distance <= 2000:
        # Only the explicitly selected stop; coarse ~1.1 km grid, no history,
        # exact location, heading, route, other stops, or device identifiers.
        result["coarse_position"] = [round(float(sample["lat"]), 2), round(float(sample["lng"]), 2)]
    return result


def buyer_update(actor, order_id):
    _, d = buyer_context(actor, order_id)
    state = store().read(d.driver_id)
    if not _matches(state, d, d.driver.profile.session_generation):
        return {"state": "NOT_SHARING"}
    return projection(state["sample"])


def revoke_browser(actor, session_key):
    """Best-effort immediate withdrawal on logout; expiry bounds store outages."""
    if not enabled() or not actor or not actor.is_authenticated or not session_key:
        return
    token = binding(session_key)
    def remove(state):
        if not state or state.get("binding") != token:
            raise PermissionDenied
        return None, None
    try:
        store().change(actor.pk, remove)
    except (PermissionDenied, TrackingUnavailable):
        pass
