"""Internal disclosure gate only. Never return individual values or estimates."""

from collections import Counter, deque
from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog
from core_app.models import PriceObservation
from .access import require

MIN_SELLERS = 5
MAX_ROWS = 500


def cohort_hold(rows):
    """Recheck all live submissions, including ones received after review."""
    if rows.filter(review__quality__reason="suspected_abuse").exists():
        return "burst"
    samples = (
        rows.filter(source="field")
        .order_by("actor_id", "price", "observed_at", "pk")
        .values_list("actor_id", "price", "observed_at", "seller_id")
    )
    return burst_hold(samples[: MAX_ROWS + 1])


def burst_hold(samples):
    """Samples must be ordered by collector, amount and observation time."""
    window = deque()
    sellers = Counter()
    prior = None
    for i, (actor, price, when, seller) in enumerate(samples):
        if i == MAX_ROWS:
            return "capacity"
        if prior != (actor, price):
            sellers.clear()
            window.clear()
            prior = (actor, price)
        while window and when - window[0][0] > timedelta(minutes=2):
            _, expired = window.popleft()
            sellers[expired] -= 1
            if not sellers[expired]:
                del sellers[expired]
        window.append((when, seller))
        sellers[seller] += 1
        if len(sellers) >= 6:
            return "burst"
    return None


@transaction.atomic
def coverage(actor, market_id, catalog_id, source):
    require(actor, market_id, "PRICE_ADMIN")
    if source not in ("offer", "field"):
        return "suppressed"
    catalog = eligible_catalog().get(pk=catalog_id)
    now = timezone.now()
    cohort = PriceObservation.objects.filter(
        market_id=market_id,
        catalog=catalog,
        catalog_code=catalog.code,
        source=source,
        unit=catalog.unit,
        currency="GHS",
        replacement__isnull=True,
        observed_at__range=(now - timedelta(hours=24), now),
        seller__active=True,
        seller__user__is_active=True,
    )
    if cohort_hold(cohort):
        return "suppressed"
    cohort = cohort.filter(
        review__outcome="verified",
        review__quality__reason="confirmed",
        review__quality__finding__in=("clear", "limited"),
    )
    sellers = list(cohort.values_list("seller_id", flat=True)[: MAX_ROWS + 1])
    if len(sellers) > MAX_ROWS or len(set(sellers)) < MIN_SELLERS:
        return "suppressed"
    return "candidate"
