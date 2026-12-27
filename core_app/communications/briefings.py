"""Ghana-morning observed-price sampler; not a market-wide price or price recommendation."""
from datetime import timedelta
from zoneinfo import ZoneInfo
from django.db import transaction
from django.db.models import F, Q, Count, Min, Max
from django.db.models.functions import Coalesce
from django.utils import timezone
from core_app.catalog_policy import eligible_offers, ghana_markets
from core_app.models import MarketPriceBriefing, OfferPriceEvent
from .notifications import enabled
from .mock import CommunicationDenied

ACCRA = ZoneInfo("Africa/Accra")


@transaction.atomic
def generate(market_id):
    """One immutable sampled briefing per market/Accra day; no artificial history."""
    if not enabled():
        raise CommunicationDenied("Synthetic notifications unavailable")
    now = timezone.now()
    local = now.astimezone(ACCRA)
    if not 6 <= local.hour < 12:
        raise CommunicationDenied("Run morning briefings from 06:00 to 11:59 Ghana time")
    market = ghana_markets().select_for_update().filter(pk=market_id).first()
    if not market:
        raise CommunicationDenied("Market unavailable")
    existing = MarketPriceBriefing.objects.filter(market=market,day=local.date()).first()
    if existing:
        return existing
    start = now-timedelta(hours=24)
    offers = eligible_offers().filter(store__market=market, catalog__isnull=False).values("pk")
    rows = OfferPriceEvent.objects.filter(product_id__in=offers, created_at__gte=start,
        created_at__lte=now, currency="GHS", market_id_snapshot=market.pk,
        revision=F("product__price_revision"), after_price=F("product__price"),
        store_id_snapshot=F("product__store_id"), seller_id_snapshot=F("product__seller_id"),
        catalog_code=F("product__catalog__code"), unit=F("product__unit")).filter(
            Q(after_discount=F("product__discount_price")) |
            Q(after_discount__isnull=True, product__discount_price__isnull=True)
        ).values("catalog_code","product__catalog__name","unit").annotate(
            low=Min(Coalesce("after_discount","after_price")),high=Max(Coalesce("after_discount","after_price")),
            offers=Count("product",distinct=True),sellers=Count("seller_id_snapshot",distinct=True)
        ).order_by("catalog_code","unit")
    result = [{"code":r["catalog_code"],"name":r["product__catalog__name"],"unit":r["unit"],
        "low":format(r["low"],".2f"),"high":format(r["high"],".2f"),"offers":r["offers"],"sellers":r["sellers"]}
        for r in rows[:101]]
    if len(result)>100:
        raise CommunicationDenied("Briefing catalog limit exceeded")
    if not result:
        return None
    return MarketPriceBriefing.objects.create(market=market, day=local.date(), observed_from=start,
        observed_until=now, created_at=now,rows=result)
