"""Internal disclosure gate only. Never return individual values or estimates."""

from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog
from core_app.models import PriceObservation
from .access import require

MIN_SELLERS = 5
MAX_ROWS = 500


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
        review__outcome="verified",
        replacement__isnull=True,
        observed_at__range=(now - timedelta(hours=24), now),
        seller__active=True,
        seller__user__is_active=True,
    )
    sellers = list(cohort.values_list("seller_id", flat=True)[: MAX_ROWS + 1])
    if len(sellers) > MAX_ROWS or len(set(sellers)) < MIN_SELLERS:
        return "suppressed"
    return "candidate"
