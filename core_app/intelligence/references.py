"""Fixed Ghana-day retail samples. No caller-supplied prices or backdating."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog, eligible_offers, ghana_markets
from core_app.models import (
    AuditEvent,
    PriceObservation,
    ReferenceMember,
    ReferenceSnapshot,
)
from core_app.payments.money import round_calculation
from core_app.services import record_audit
from .analytics import MIN_SELLERS, MAX_ROWS, cohort_hold
from .collection import ACCRA, authorize
from .quality import field_matches, offer_matches


class Suppressed(ValueError):
    """Do not expose which participant or price caused a hold."""


def _check(condition):
    if not condition:
        raise Suppressed("Reference unavailable")


def _balanced(samples):
    """One vote per economic seller, regardless of profile or listing count."""
    buckets = defaultdict(list)
    for group, price in samples:
        buckets[group].append(price)
    _check(len(buckets) >= MIN_SELLERS)
    votes = [median(values) for values in buckets.values()]
    center = median(votes)
    deviation = median(abs(v - center) for v in votes)
    # Recheck early approvals made before a comparison cohort existed.
    limit = max(center * Decimal("0.25"), 6 * deviation)
    _check(all(abs(v - center) <= limit for v in votes))
    return round_calculation(center), len(votes)


def _window(now):
    start = now.astimezone(ACCRA).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _cohort(market_id, catalog, source, now):
    _check(source in ("field", "offer"))
    start, _ = _window(now)
    rows = PriceObservation.objects.filter(
        market_id=market_id,
        catalog=catalog,
        catalog_code=catalog.code,
        unit=catalog.unit,
        currency="GHS",
        source=source,
        observed_at__range=(start, now),
        replacement__isnull=True,
    )
    _check(not cohort_hold(rows))
    _check(not rows.filter(review__outcome="outlier").exists())
    return rows.filter(
        review__outcome="verified",
        review__quality__reason="confirmed",
        review__quality__finding__in=("clear", "limited"),
        review__quality__rule_version="retail-v1",
    )


def _eligible(market_id, catalog, source, now):
    rows = _cohort(market_id, catalog, source, now)
    data = list(
        rows.select_related(
            "event",
            "seller__user",
            "catalog",
            "review__quality",
            "receipt__assignment",
            "corrects__receipt__assignment",
            "corrects__review__quality",
            "amendment",
        ).order_by("-observed_at", "-recorded_at", "pk")[: MAX_ROWS + 1]
    )
    _check(MIN_SELLERS <= len(data) <= MAX_ROWS)
    keys = set()
    for row in data:
        keys.add(row.pk)
        original = row.corrects or row
        keys.add(original.pk)
        if hasattr(original, "receipt"):
            keys.add(original.receipt.assignment_id)
    audit = set(
        AuditEvent.objects.filter(
            correlation_id__in=keys,
            action__in=(
                "price.capture",
                "price.assign",
                "price.attest",
                "price.correct",
                "price.verified",
            ),
        ).values_list(
            "actor_id", "action", "target_type", "target_id", "correlation_id"
        )
    )

    def checked(obj, action, key):
        return (obj.actor_id, action, obj._meta.object_name, str(obj.pk), key) in audit

    products = {}
    if source == "offer":
        products = (
            eligible_offers()
            .select_related(None)
            .select_related("store")
            .in_bulk([r.event.product_id for r in data])
        )
    distinct = {}
    for row in data:
        if not row.seller.active or not row.seller.user.is_active:
            continue
        _check(
            row.review.quality.actor_id == row.review.actor_id
            and row.actor_id != row.review.actor_id
            and row.seller.user_id not in (row.actor_id, row.review.actor_id)
            and checked(
                row, "price.correct" if row.corrects_id else "price.capture", row.pk
            )
            and checked(row.review, "price.verified", row.pk)
        )
        if source == "field":
            _check(field_matches(row, audit_check=checked))
            key = row.seller_id
        else:
            if not offer_matches(row, products=products):
                continue
            key = row.event.product_id
        distinct.setdefault(key, row)
    _check(len(distinct) >= MIN_SELLERS)
    return list(distinct.values())


@transaction.atomic
def capture(actor, market_id, catalog_id, source, *, groups, standard_retail):
    """Every eligible seller must be mapped explicitly. No automatic identity inference."""
    authorize(actor, market_id, "PRICE_ADMIN")
    ghana_markets().select_for_update().get(pk=market_id)
    catalog = eligible_catalog().get(pk=catalog_id)
    now = timezone.now()
    start, end = _window(now)
    _check(
        standard_retail is True
        and isinstance(groups, dict)
        and all(
            type(k) is int and type(v) is int and 1 <= v <= MAX_ROWS
            for k, v in groups.items()
        )
    )
    _check(
        not ReferenceSnapshot.objects.filter(
            market_id=market_id, catalog=catalog, source=source, day=start.date()
        ).exists()
    )
    rows = _eligible(market_id, catalog, source, now)
    _check(set(groups) == {row.seller_id for row in rows})
    if any(actor.pk in (r.actor_id, r.review.actor_id, r.seller.user_id) for r in rows):
        raise PermissionDenied
    price, count = _balanced((groups[r.seller_id], r.price) for r in rows)
    snapshot = ReferenceSnapshot.objects.create(
        actor=actor,
        market_id=market_id,
        catalog=catalog,
        catalog_code=catalog.code,
        category_id=catalog.category_id,
        unit=catalog.unit,
        source=source,
        day=start.date(),
        cutoff=now,
        expires_at=end,
        price=price,
        groups=count,
        sample_size=len(rows),
    )
    ReferenceMember.objects.bulk_create(
        [
            ReferenceMember(
                actor=actor,
                snapshot=snapshot,
                observation=r,
                group_number=groups[r.seller_id],
            )
            for r in rows
        ]
    )
    record_audit(actor, "reference.capture", snapshot, correlation_id=snapshot.pk)
    return snapshot.pk


def _recheck(snapshot, now):
    _check(
        snapshot.cutoff <= now < snapshot.expires_at
        and not snapshot.dispositions.filter(action="withdraw").exists()
    )
    catalog = (
        eligible_catalog()
        .filter(
            pk=snapshot.catalog_id,
            code=snapshot.catalog_code,
            category_id=snapshot.category_id,
            unit=snapshot.unit,
        )
        .first()
    )
    _check(catalog is not None)
    rows = _eligible(snapshot.market_id, catalog, snapshot.source, now)
    members = dict(
        snapshot.members.filter(actor_id=snapshot.actor_id).values_list(
            "observation_id", "group_number"
        )
    )
    _check(
        len(members) == snapshot.sample_size and set(members) == {r.pk for r in rows}
    )
    _check(
        _balanced((members[r.pk], r.price) for r in rows)
        == (snapshot.price, snapshot.groups)
    )
    return rows
