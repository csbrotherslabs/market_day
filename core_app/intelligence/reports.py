"""Read-only aggregate projections. Missing values are never replaced by zero."""

from dataclasses import dataclass
from collections import defaultdict
from django.db.models import F
from .analytics import burst_hold
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog
from core_app.models import ReferenceSnapshot, PriceObservation
from .collection import ACCRA, authorize
from .references import Suppressed, _recheck


@dataclass(frozen=True)
class Reference:
    market_id: int
    product: str
    day: date
    as_of: datetime
    expires: datetime
    source: str
    unit: str
    ghs: Decimal
    coverage: str


def _view(snap):
    return Reference(
        snap.market_id,
        snap.catalog_code,
        snap.day,
        snap.cutoff,
        snap.expires_at,
        snap.source,
        snap.unit,
        snap.price,
        (
            "broad"
            if snap.groups >= 20
            else "moderate" if snap.groups >= 10 else "limited"
        ),
    )


def _approved(market_id, source):
    if source not in ("offer", "field"):
        raise ValueError("Unsupported source")
    return ReferenceSnapshot.objects.filter(
        market_id=market_id,
        source=source,
        methodology="standard-retail-v1",
        currency="GHS",
        dispositions__action="preview",
    ).exclude(dispositions__action="withdraw")


def _current(market_id, product, source, now):
    snap = (
        _approved(market_id, source)
        .filter(catalog_id=product, day=now.astimezone(ACCRA).date())
        .first()
    )
    if not snap:
        return None
    try:
        _recheck(snap, now)
    except Suppressed:
        return None
    return _view(snap)


@transaction.atomic
def current(actor, market_id, product, source):
    authorize(actor, market_id, "PRICE_ADMIN")
    return _current(market_id, product, source, timezone.now())


def _pct(new, old):
    return ((new - old) * 100 / old).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _historical(rows):
    """Late risk decisions remain effective after the current preview expires."""
    snapshots = list(rows[:101])
    if not snapshots or len(snapshots) > 100:
        return []
    first = min(s.day for s in snapshots)
    last = max(s.day for s in snapshots)
    source = snapshots[0].source
    wanted = {(s.catalog_id, s.day) for s in snapshots}
    samples = defaultdict(list)
    blocked = set()
    evidence = PriceObservation.objects.filter(
        market_id=snapshots[0].market_id,
        source=source,
        catalog_id__in={s.catalog_id for s in snapshots},
        replacement__isnull=True,
        observed_at__gte=datetime.combine(first, datetime.min.time(), ACCRA),
        observed_at__lt=datetime.combine(
            last + timedelta(days=1), datetime.min.time(), ACCRA
        ),
    )
    fields = evidence.order_by("actor_id", "price", "observed_at", "pk").values_list(
        "catalog_id",
        "review__outcome",
        "review__quality__reason",
        "actor_id",
        "price",
        "observed_at",
        "seller_id",
    )
    for index, (product, outcome, reason, actor, price, when, seller) in enumerate(
        fields[:5001]
    ):
        if index >= 5000:
            return []
        key = product, when.astimezone(ACCRA).date()
        if key not in wanted:
            continue
        if outcome == "outlier" or reason == "suspected_abuse":
            blocked.add(key)
        if source == "field":
            samples[key].append((actor, price, when, seller))
    blocked.update(key for key, values in samples.items() if burst_hold(values))
    return [s for s in snapshots if (s.catalog_id, s.day) not in blocked]


@transaction.atomic
def history(actor, market_id, product, source, days=30):
    """Completed Ghana days, exact dated snapshots only. No movement across gaps."""
    authorize(actor, market_id, "PRICE_ADMIN")
    if type(days) is not int or not 1 <= days <= 90:
        raise ValueError("Use 1–90 completed days")
    catalog = eligible_catalog().get(pk=product)
    today = timezone.now().astimezone(ACCRA).date()
    rows = (
        _approved(market_id, source)
        .filter(
            catalog=catalog,
            catalog_code=catalog.code,
            unit=catalog.unit,
            category_id=catalog.category_id,
            day__gte=today - timedelta(days=days),
            day__lt=today,
        )
        .order_by("day")
    )
    points = []
    previous = None
    for snap in _historical(rows):
        change = None
        if previous and snap.day - previous.day == timedelta(days=1):
            change = _pct(snap.price, previous.price)
        points.append((_view(snap), change))
        previous = snap
    return points


@transaction.atomic
def compare(actor, markets, product, source):
    """One fixed source and catalog item, explicit scope for every requested market."""
    if not 2 <= len(markets) <= 8 or len(set(markets)) != len(markets):
        raise ValueError("Choose 2–8 distinct markets")
    for market_id in sorted(markets):
        authorize(actor, market_id, "PRICE_ADMIN")
    now = timezone.now()
    points = [_current(mid, product, source, now) for mid in markets]
    if any(p is None for p in points) or max(p.as_of for p in points) - min(
        p.as_of for p in points
    ) > timedelta(hours=2):
        return None
    return [
        (point, point.ghs - points[0].ghs, _pct(point.ghs, points[0].ghs))
        for point in points
    ]


@transaction.atomic
def availability(actor, market_id, category_id, source):
    """Bounded category matrix. Suppressed and missing share one unavailable state."""
    authorize(actor, market_id, "PRICE_ADMIN")
    now = timezone.now()
    catalog = list(
        eligible_catalog().filter(category_id=category_id).order_by("code")[:51]
    )
    if len(catalog) > 50:
        raise Suppressed("Category limit exceeded")
    codes = {c.pk: c.code for c in catalog}
    projected = dict.fromkeys(codes.values())
    for snap in _approved(market_id, source).filter(
        category_id=category_id,
        catalog_id__in=codes.keys(),
        day=now.astimezone(ACCRA).date(),
    ):
        try:
            _recheck(snap, now)
        except Suppressed:
            continue
        projected[codes[snap.catalog_id]] = _view(snap)
    return projected


@transaction.atomic
def category_change(actor, market_id, category_id, source):
    """Median item-level percentage change across two completed, matched days."""
    authorize(actor, market_id, "PRICE_ADMIN")
    end = timezone.now().astimezone(ACCRA).date() - timedelta(days=1)
    start = end - timedelta(days=1)
    rows = (
        _approved(market_id, source)
        .filter(
            category_id=category_id,
            day__in=(start, end),
            catalog_code=F("catalog__code"),
            unit=F("catalog__unit"),
            catalog__in=eligible_catalog().filter(category_id=category_id),
        )
        .order_by("catalog_id", "day")
    )
    prices = {}
    for snap in _historical(rows):
        prices.setdefault((snap.catalog_id, snap.catalog_code, snap.unit), {})[
            snap.day
        ] = snap.price
    changes = [
        (p[end] - p[start]) * 100 / p[start] for p in prices.values() if len(p) == 2
    ]
    if len(changes) < 3:
        return None
    return (
        start,
        end,
        len(changes),
        median(changes).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    )
