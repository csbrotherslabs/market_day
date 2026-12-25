"""MD10.B private, same-day retail collection. No automatic backfill."""

from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.exceptions import PermissionDenied, ObjectDoesNotExist
from django.db.models import F, Q
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog, eligible_offers, ghana_markets
from core_app.grants import live_grants
from core_app.measurements import measurement, quantity
from core_app.models import (
    CollectionAssignment,
    CollectionReceipt,
    SellerProfile,
    OfferPriceEvent,
    PriceObservation,
)
from core_app.payments.money import money
from core_app.services import record_audit
from .access import require
from .observations import field, offer

ACCRA = ZoneInfo("Africa/Accra")
SCALES = {
    "kg": {"kg": 1, "g": 1000},
    "litre": {"litre": 1, "ml": 1000},
    "piece": {"piece": 1},
}
DAILY_LIMIT = 60


def today():
    return timezone.now().astimezone(ACCRA).date()


def authorize(actor, market_id, duty):
    if settings.DJANGO_ENV not in ("development", "test"):
        raise PermissionDenied
    require(actor, market_id, duty)


def collectors(market_id):
    return live_grants().filter(
        role="ADMIN_STAFF",
        scope="MARKET",
        source="APPROVED",
        market_id=market_id,
        capabilities__code="PRICE_COLLECT",
    )


def sellers(market_id):
    return SellerProfile.objects.filter(
        market_id=market_id, active=True, user__is_active=True
    )


def normalize(catalog, count, unit, total):
    if (
        type(count) is not int
        or not 1 <= count <= 100000
        or unit not in SCALES[catalog.unit]
    ):
        raise ValueError("Invalid measure")
    scale = SCALES[catalog.unit][unit]
    quantity(Decimal(count) / scale, measurement(catalog.unit, catalog.code))
    amount = money(total)
    if not amount or (amount * 100 * scale) % count:
        raise ValueError("Unit price must be exact to one pesewa")
    return money(amount * scale / count)


@transaction.atomic
def assign(actor, market_id, collector_id, seller_id, catalog_id):
    authorize(actor, market_id, "PRICE_ADMIN")
    ghana_markets().select_for_update().get(pk=market_id)
    collector = collectors(market_id).get(user_id=collector_id).user
    seller = sellers(market_id).get(pk=seller_id)
    catalog = eligible_catalog().get(pk=catalog_id)
    if actor.pk == collector.pk or seller.user_id in (actor.pk, collector.pk):
        raise PermissionDenied
    day = today()
    tasks = CollectionAssignment.objects.filter(market_id=market_id, day=day)
    if (
        tasks.filter(collector=collector).count() >= DAILY_LIMIT
        or tasks.filter(seller=seller, catalog=catalog).exists()
    ):
        raise ValueError("Already assigned or daily limit reached")
    task = CollectionAssignment.objects.create(
        actor=actor,
        collector=collector,
        market_id=market_id,
        day=day,
        seller=seller,
        catalog=catalog,
        unit=catalog.unit,
        catalog_code=catalog.code,
    )
    record_audit(actor, "price.assign", task, correlation_id=task.pk)
    return task


@transaction.atomic
def submit(actor, market_id, task_id, *, count, unit, total, observed_at, attested):
    authorize(actor, market_id, "PRICE_COLLECT")
    task = CollectionAssignment.objects.select_for_update().get(
        pk=task_id, market_id=market_id, collector=actor, day=today()
    )
    if (
        attested is not True
        or timezone.is_naive(observed_at)
        or observed_at.astimezone(ACCRA).date() != task.day
        or observed_at < task.recorded_at.replace(second=0, microsecond=0)
        or observed_at > timezone.now()
    ):
        raise ValueError("Confirm public origin and time")
    catalog = eligible_catalog().get(
        pk=task.catalog_id, code=task.catalog_code, unit=task.unit
    )
    price = normalize(catalog, count, unit, total)
    if hasattr(task, "receipt"):
        receipt = task.receipt
        if (
            receipt.quantity,
            receipt.unit,
            receipt.amount,
            receipt.observation.observed_at,
        ) != (count, unit, money(total), observed_at):
            raise ValueError("Conflicting retry")
        return receipt
    row = field(
        actor,
        market_id,
        catalog_id=catalog.pk,
        seller_id=task.seller_id,
        unit=task.unit,
        price=price,
        currency="GHS",
        observed_at=observed_at,
    )
    receipt = CollectionReceipt.objects.create(
        actor=actor,
        assignment=task,
        observation=row,
        amount=money(total),
        quantity=count,
        unit=unit,
        attestation="public-retail-v1",
    )
    record_audit(actor, "price.attest", receipt, correlation_id=task.pk)
    return receipt


@transaction.atomic
def sample_offers(actor, market_id):
    """Explicit pull of at most 25 current retail revisions. Never infer unchanged prices."""
    authorize(actor, market_id, "PRICE_COLLECT")
    products = (
        eligible_offers()
        .filter(
            store__market_id=market_id,
            catalog__isnull=False,
            is_wholesale=False,
            price__gt=0,
        )
        .exclude(seller__user=actor)
        .exclude(discount_price=0)
    )
    events = (
        OfferPriceEvent.objects.filter(
            product_id__in=products.values("pk"),
            market_id_snapshot=market_id,
            revision=F("product__price_revision"),
            created_at__range=(timezone.now() - timedelta(hours=24), timezone.now()),
            seller_id_snapshot=F("product__seller_id"),
            store_id_snapshot=F("product__store_id"),
            catalog_code=F("product__catalog__code"),
            unit=F("product__unit"),
            after_price=F("product__price"),
        )
        .filter(
            Q(after_discount=F("product__discount_price"))
            | Q(after_discount__isnull=True, product__discount_price__isnull=True)
        )
        .exclude(
            pk__in=PriceObservation.objects.filter(event__isnull=False).values(
                "event_id"
            )
        )
        .order_by("-created_at", "pk")
    )
    captured = 0
    for pk in list(events.values_list("pk", flat=True)[:25]):
        try:
            offer(actor, market_id, pk)
        except (ObjectDoesNotExist, ValueError):
            continue
        captured += 1
    return captured
