from datetime import timedelta
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog, eligible_offers
from core_app.measurements import measurement
from core_app.models import OfferPriceEvent, PriceObservation, SellerProfile
from core_app.payments.money import money
from core_app.services import record_audit
from .access import require


def standardize(catalog, unit, price, currency):
    if unit != measurement(catalog.unit, catalog.code).unit:
        raise ValueError("Only one canonical unit is comparable")
    amount = money(price, currency=currency)
    if amount <= 0:
        raise ValueError("Positive price required")
    return amount


def _append(
    actor,
    market_id,
    catalog,
    seller,
    unit,
    price,
    currency,
    observed_at,
    *,
    event=None,
    corrects=None
):
    now = timezone.now()
    if (
        timezone.is_naive(observed_at)
        or not now - timedelta(hours=24) <= observed_at <= now
    ):
        raise ValueError("Outside capture window")
    if seller.user_id == actor.pk:
        raise PermissionDenied
    row = PriceObservation.objects.create(
        actor=actor,
        market_id=market_id,
        catalog=catalog,
        catalog_code=catalog.code,
        seller=seller,
        unit=unit,
        price=standardize(catalog, unit, price, currency),
        observed_at=observed_at,
        source="offer" if event else "field",
        event=event,
        corrects=corrects,
    )
    record_audit(
        actor,
        "price.correct" if corrects else "price.capture",
        row,
        correlation_id=row.pk,
    )
    return row


@transaction.atomic
def field(
    actor, market_id, *, catalog_id, seller_id, unit, price, currency, observed_at
):
    """Attested public retail quote only. Never pass purchase or settlement data."""
    require(actor, market_id, "PRICE_COLLECT")
    catalog = eligible_catalog().get(pk=catalog_id)
    seller = SellerProfile.objects.get(
        pk=seller_id, active=True, user__is_active=True, market_id=market_id
    )
    return _append(
        actor, market_id, catalog, seller, unit, price, currency, observed_at
    )


@transaction.atomic
def offer(actor, market_id, event_id):
    require(actor, market_id, "PRICE_COLLECT")
    event = OfferPriceEvent.objects.get(pk=event_id, market_id_snapshot=market_id)
    product = (
        eligible_offers()
        .select_related(None)
        .select_for_update(of=("self",))
        .get(
            pk=event.product_id,
            store_id=event.store_id_snapshot,
            store__market_id=market_id,
            seller_id=event.seller_id_snapshot,
            catalog__code=event.catalog_code,
            price_revision=event.revision,
            price=event.after_price,
            discount_price=event.after_discount,
            unit=event.unit,
            is_wholesale=False,
        )
    )
    prior = PriceObservation.objects.filter(event=event).first()
    if prior:
        return prior
    return _append(
        actor,
        market_id,
        product.catalog,
        product.seller,
        event.unit,
        event.after_effective,
        event.currency,
        event.created_at,
        event=event,
    )


@transaction.atomic
def correct(actor, market_id, observation_id, *, price):
    """Replace the original quoted total once, retaining the assigned quantity."""
    from .collection import authorize, normalize
    from core_app.models import QuoteCorrection

    authorize(actor, market_id, "PRICE_COLLECT")
    old = PriceObservation.objects.select_for_update().get(
        pk=observation_id, market_id=market_id, source="field"
    )
    if old.actor_id != actor.pk:
        raise PermissionDenied
    if (
        old.corrects_id
        or hasattr(old, "replacement")
        or not hasattr(old, "receipt")
        or not hasattr(old, "review")
        or old.review.outcome != "rejected"
        or not hasattr(old.review, "quality")
        or old.review.quality.reason != "wrong_price"
    ):
        raise ValueError("No correction requested")
    catalog = eligible_catalog().get(
        pk=old.catalog_id, code=old.catalog_code, unit=old.unit
    )
    receipt = old.receipt
    amount = money(price)
    normalized = normalize(catalog, receipt.quantity, receipt.unit, amount)
    if normalized == old.price:
        raise ValueError("No change")
    row = _append(
        actor,
        market_id,
        catalog,
        old.seller,
        old.unit,
        normalized,
        old.currency,
        old.observed_at,
        corrects=old,
    )
    QuoteCorrection.objects.create(actor=actor, observation=row, amount=amount)
    return row
