"""Private deterministic screening. No prediction, imputation or publication."""

from datetime import timedelta
from decimal import Decimal
from statistics import median
from typing import NamedTuple
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog, eligible_offers
from core_app.models import AuditEvent, PriceObservation
from .collection import ACCRA, normalize
from .analytics import MAX_ROWS, MIN_SELLERS, cohort_hold


class Finding(NamedTuple):
    code: str
    peers: int = 0

    @property
    def blocked(self):
        return self.code not in ("clear", "limited")


def independent(actor, row):
    """Include the original assigner and all collectors, even after role changes."""
    if actor.pk == row.seller.user_id or (
        row.event_id and row.event.actor_id_snapshot == actor.pk
    ):
        raise PermissionDenied
    node = row
    for _ in range(16):
        if actor.pk == node.actor_id:
            raise PermissionDenied
        if not node.corrects_id:
            if (
                hasattr(node, "receipt")
                and node.receipt.assignment.actor_id == actor.pk
            ):
                raise PermissionDenied
            return
        node = node.corrects
    raise PermissionDenied


def audited(obj, action, key):
    return AuditEvent.objects.filter(
        actor_id=obj.actor_id,
        action=action,
        target_type=obj._meta.object_name,
        target_id=str(obj.pk),
        correlation_id=key,
    ).exists()


def field_matches(row, *, audit_check=audited):
    original = row.corrects or row
    if not hasattr(original, "receipt") or original.corrects_id:
        return False
    receipt = original.receipt
    task = receipt.assignment
    if not (
        receipt.attestation == "public-retail-v1"
        and task.collector_id == receipt.actor_id == original.actor_id == row.actor_id
        and task.actor_id != row.actor_id
        and task.market_id
        == original.market_id
        == row.market_id
        == row.seller.market_id
        and task.catalog_id == original.catalog_id == row.catalog_id
        and task.seller_id == original.seller_id == row.seller_id
        and task.catalog_code == original.catalog_code == row.catalog_code
        and task.unit == original.unit == row.unit
        and original.observed_at == row.observed_at
        and task.day == row.observed_at.astimezone(ACCRA).date()
        and task.recorded_at.replace(second=0, microsecond=0) <= row.observed_at
        and audit_check(task, "price.assign", task.pk)
        and audit_check(receipt, "price.attest", task.pk)
    ):
        return False
    try:
        if (
            normalize(row.catalog, receipt.quantity, receipt.unit, receipt.amount)
            != original.price
        ):
            return False
        if row.corrects_id:
            return (
                hasattr(row, "amendment")
                and row.amendment.actor_id == row.actor_id
                and original.review.outcome == "rejected"
                and original.review.quality.reason == "wrong_price"
                and audit_check(original, "price.capture", original.pk)
                and normalize(
                    row.catalog, receipt.quantity, receipt.unit, row.amendment.amount
                )
                == row.price
            )
        return True
    except (ValueError, AttributeError):
        return False


def offer_matches(row, *, products=None):
    event = row.event
    if not event or (
        event.currency,
        event.after_effective,
        event.created_at,
        event.unit,
        event.catalog_code,
        event.market_id_snapshot,
        event.seller_id_snapshot,
    ) != (
        row.currency,
        row.price,
        row.observed_at,
        row.unit,
        row.catalog_code,
        row.market_id,
        row.seller_id,
    ):
        return False
    if products is None:
        products = (
            eligible_offers()
            .select_related("store")
            .filter(pk=event.product_id)
            .in_bulk()
        )
    product = products.get(event.product_id)
    return bool(
        product
        and not product.is_wholesale
        and product.store_id == event.store_id_snapshot
        and product.store.market_id == row.market_id
        and product.seller_id == row.seller_id
        and product.catalog_id == row.catalog_id
        and product.price_revision == event.revision
        and product.price == event.after_price
        and product.discount_price == event.after_discount
    )


def screen(row):
    now = timezone.now()
    if (
        row.source not in ("offer", "field")
        or row.currency != "GHS"
        or row.price <= 0
        or not eligible_catalog()
        .filter(pk=row.catalog_id, code=row.catalog_code, unit=row.unit)
        .exists()
    ):
        return Finding("structure")
    if not now - timedelta(hours=24) <= row.observed_at <= now:
        return Finding("stale")
    if (
        not row.seller.active
        or not row.seller.user.is_active
        or row.actor_id == row.seller.user_id
    ):
        return Finding("inconsistent")
    if not audited(
        row, "price.correct" if row.corrects_id else "price.capture", row.pk
    ):
        return Finding("provenance")
    if row.source == "field" and not field_matches(row):
        return Finding("provenance")
    if row.source == "offer" and not offer_matches(row):
        return Finding("inconsistent")
    cohort = PriceObservation.objects.filter(
        market_id=row.market_id,
        catalog_id=row.catalog_id,
        source=row.source,
        catalog_code=row.catalog_code,
        unit=row.unit,
        currency="GHS",
        observed_at__range=(now - timedelta(hours=24), now),
        replacement__isnull=True,
    )
    hold = cohort_hold(cohort)
    if hold:
        return Finding(hold)
    cohort = cohort.exclude(pk=row.pk)
    if cohort.filter(
        seller_id=row.seller_id,
        price=row.price,
        observed_at__range=(
            row.observed_at - timedelta(minutes=15),
            row.observed_at + timedelta(minutes=15),
        ),
        review__outcome="verified",
    ).exists():
        return Finding("duplicate")
    rows = (
        cohort.filter(
            review__outcome="verified",
            review__quality__reason="confirmed",
            seller__active=True,
            seller__user__is_active=True,
        )
        .exclude(seller_id=row.seller_id)
        .order_by("-observed_at", "-recorded_at", "pk")
        .values_list("seller_id", "price")
    )
    peers = {}
    for index, (seller, price) in enumerate(rows[: MAX_ROWS + 1]):
        if index == MAX_ROWS:
            return Finding("capacity")
        peers.setdefault(seller, price)
    n = len(peers)
    if n < MIN_SELLERS:
        return Finding("limited", n)
    center = median(peers.values())
    mad = median(abs(x - center) for x in peers.values())
    tolerance = max(Decimal("0.25") * center, 6 * mad)
    return Finding("anomaly" if abs(row.price - center) > tolerance else "clear", n)


@transaction.atomic
def monitor(actor, market_id):
    from .collection import authorize

    authorize(actor, market_id, "PRICE_ADMIN")
    return (
        PriceObservation.objects.filter(
            market_id=market_id,
            recorded_at__gte=timezone.now() - timedelta(hours=24),
            replacement__isnull=True,
        )
        .values("source")
        .annotate(
            total=Count("pk"),
            pending=Count("pk", filter=Q(review__isnull=True)),
            confirmed=Count(
                "pk",
                filter=Q(
                    review__outcome="verified", review__quality__reason="confirmed"
                ),
            ),
            held=Count("pk", filter=Q(review__outcome__in=("outlier", "rejected"))),
        )
        .order_by("source")
    )
