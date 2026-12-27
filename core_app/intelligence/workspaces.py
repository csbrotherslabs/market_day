"""Private, read-only projections for synthetic market intelligence."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from core_app.catalog_policy import eligible_catalog, ghana_markets
from core_app.communications.phone_identity import eligible
from core_app.grants import actor_role
from core_app.models import (
    CollectionAssignment,
    EditionItem,
    MarketBriefingPreference,
    MorningEdition,
    PriceObservation,
    PriceWatch,
    ReferenceSnapshot,
)
from .collection import ACCRA
from .notifications import enabled, seller_insights, _publisher, _line
from .quality import monitor
from .reports import _approved, _historical, _pct
from .views import private, quality_context


def key(value):
    if not value or len(value) > 18 or not value.isascii() or not value.isdecimal():
        raise Http404
    return int(value)


def prices(market, products, source, now):
    """Only due edition members may enter the buyer workspace."""
    day = now.astimezone(ACCRA).date()
    edition = (
        MorningEdition.objects.select_related("market")
        .filter(market=market, day=day, scheduled_at__lte=now)
        .first()
    )
    if not edition or not _publisher(edition):
        return {}
    approved = _approved(market.pk, source).filter(day=day, catalog__in=products)
    result = {}
    for item in edition.items.filter(snapshot__in=approved).select_related(
        "snapshot__catalog", "previous"
    ):
        line = _line(item, now)
        if line:
            result[item.snapshot.catalog_id] = line
    return result


def week(market, product, source, day):
    """Preserve gaps and revalidate the release authority for each earlier edition."""
    rows = _approved(market.pk, source).filter(
        catalog=product,
        unit=product.unit,
        catalog_code=product.code,
        category_id=product.category_id,
        day__gte=day - timedelta(days=7),
        day__lt=day,
    )
    items = EditionItem.objects.filter(
        snapshot__in=rows, edition__market=market
    ).select_related("edition", "snapshot")
    allowed = [
        i.snapshot_id
        for i in items
        if i.edition.day == i.snapshot.day and _publisher(i.edition)
    ]
    values = {s.day: s.price for s in _historical(rows.filter(pk__in=allowed))}
    high = max(values.values(), default=1)
    return [
        (d, values.get(d), high)
        for d in (day - timedelta(days=n) for n in range(7, 0, -1))
    ]


@private
@require_GET
def center(request):
    if not enabled():
        raise Http404
    user = request.user
    role = actor_role(user)
    now = timezone.now()
    data = dict(day=now.astimezone(ACCRA).date())
    if role == "SELLER":
        return render(
            request,
            "intelligence/center.html",
            dict(data, seller=True, lines=seller_insights(user)),
        )
    if role != "BUYER" or not eligible(user):
        raise PermissionDenied
    params = request.GET
    source = params.get("source", "field")
    if source not in ("field", "offer"):
        raise Http404
    markets = ghana_markets().order_by("name", "pk")
    chosen = (
        MarketBriefingPreference.objects.filter(user=user, market__in=markets)
        .values_list("market_id", flat=True)
        .first()
    )
    market = (
        get_object_or_404(markets, pk=key(params["market"]))
        if "market" in params
        else markets.filter(pk=chosen).first()
    )
    data.update(markets=markets[:200], market=market, source=source, home=chosen)
    if market:
        catalog = eligible_catalog().select_related("category").order_by("name", "pk")
        watches = PriceWatch.objects.filter(
            user=user, active=True, market=market, source=source
        )
        if "product" in params:
            product = get_object_or_404(catalog, pk=key(params["product"]))
            line = prices(market, [product], source, now).get(product.pk)
            history = week(market, product, source, data["day"])
            if line and history[-1][1] is None:
                line["change"] = None
            data.update(
                product=product,
                line=line,
                watched=watches.filter(catalog=product).exists(),
                history=history,
            )
            if params.get("compare"):
                other = get_object_or_404(
                    markets.exclude(pk=market.pk), pk=key(params["compare"])
                )
                second = prices(other, [product], source, now).get(product.pk)
                data["other"] = other
                if line and second:
                    left, right = line["point"], second["point"]
                    if left.unit == right.unit and abs(
                        right.as_of - left.as_of
                    ) <= timedelta(hours=2):
                        data.update(
                            second=second,
                            difference=right.ghs - left.ghs,
                            percent=_pct(right.ghs, left.ghs),
                        )
        else:
            query = params.get("q", "").strip()[:60]
            if query:
                catalog = catalog.filter(
                    Q(name__icontains=query)
                    | Q(aliases__icontains=query)
                    | Q(category__name__icontains=query)
                )
            only = params.get("only") == "yes"
            if only:
                catalog = catalog.filter(pk__in=watches.values("catalog_id"))
            page = Paginator(catalog, 8).get_page(params.get("page"))
            products = list(page)
            lines = prices(market, products, source, now) if products else {}
            ids = set(watches.values_list("catalog_id", flat=True))
            data.update(
                filters=params,
                query=query,
                only=only,
                page=page,
                cards=[(p, lines.get(p.pk), p.pk in ids) for p in products],
            )
    return render(request, "intelligence/center.html", data)


ROUTES = {
    "collection": ("PRICE_COLLECT", "Visit planner", "price_collection"),
    "review": ("PRICE_VERIFY", "Verification desk", "price_verification"),
    "release": ("PRICE_PUBLISH", "Publication desk", "price_preview"),
    "command": ("PRICE_ADMIN", "Intelligence command center", "price_assignments"),
}


@private
@require_GET
def operations(request, market_id, desk):
    if desk not in ROUTES or market_id > 2**63 - 1:
        raise Http404
    duty, title, route = ROUTES[desk]
    data = quality_context(request, market_id, duty)
    data.update(title=title, desk=desk, route=route)
    day = data["day"]
    if desk in ("collection", "command"):
        tasks = CollectionAssignment.objects.filter(market_id=market_id, day=day)
        if desk == "collection":
            tasks = tasks.filter(collector=request.user)
            data["upcoming"] = (
                tasks.filter(receipt__isnull=True)
                .select_related("catalog", "seller")
                .order_by("recorded_at", "pk")[:5]
            )
        data.update(
            total=tasks.count(), done=tasks.filter(receipt__isnull=False).count()
        )
    if desk == "review":
        rows = PriceObservation.objects.filter(
            market_id=market_id, replacement__isnull=True
        )
        data.update(
            pending=rows.filter(review__isnull=True).count(),
            held=rows.filter(review__outcome__in=["outlier", "rejected"]).count(),
        )
    if desk in ("command", "release"):
        snaps = ReferenceSnapshot.objects.filter(market_id=market_id, day=day)
        active = snaps.exclude(dispositions__action="withdraw")
        data.update(
            previews=active.filter(dispositions__action="preview").count(),
            waiting=active.exclude(dispositions__action="preview").count(),
            withdrawn=snaps.filter(dispositions__action="withdraw").count(),
            edition=MorningEdition.objects.filter(market_id=market_id, day=day).first(),
        )
    if desk == "command":
        data["summary"] = monitor(request.user, market_id)
        if data["edition"]:
            data["finished"] = data["edition"].pages.filter(complete=True).exists()
    return render(request, "intelligence/operations.html", data)
