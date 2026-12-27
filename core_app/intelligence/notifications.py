"""Daily opt-in digest orchestration. Only MD8 owns transport and attempts."""

from datetime import timedelta
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from core_app.catalog_policy import eligible_catalog, eligible_offers, ghana_markets
from core_app.communications import notifications as inbox
from core_app.communications.phone_identity import eligible
from core_app.grants import live_grants
from core_app.models import (
    BriefingPage,
    DigestItem,
    EditionItem,
    MarketBriefingPreference,
    MorningDigest,
    MorningEdition,
    PriceWatch,
)
from core_app.operations_policy import PRICE_CODES
from core_app.policies import seller_products
from core_app.services import record_audit
from .collection import ACCRA, authorize
from .references import Suppressed, _recheck
from .reports import _approved, _historical, _pct, _view

MAX_WATCHES = 10
PAGE_SIZE = 10


def enabled():
    return (
        getattr(settings, "MD10_MOCK_BRIEFINGS", False) is True
        and settings.DJANGO_ENV in ("development", "test")
        and inbox.enabled()
    )


def _require():
    if not enabled():
        raise PermissionDenied


@transaction.atomic
def watch(
    user,
    market_id,
    catalog_id,
    *,
    source="field",
    threshold=5,
    alerts_only=False,
    active=True
):
    _require()
    owner = User.objects.select_for_update().get(pk=user.pk)
    if not eligible(owner):
        raise PermissionDenied
    if (
        type(active) is not bool
        or type(alerts_only) is not bool
        or source not in ("field", "offer")
        or type(threshold) is not int
        or not 1 <= threshold <= 100
    ):
        raise ValueError("Invalid preference")
    watches = PriceWatch.objects.filter(user=owner, market_id=market_id)
    row = watches.filter(catalog_id=catalog_id).first()
    if not active:
        if row and row.active:
            row.active = False
            row.updated_at = timezone.now()
            row.save(update_fields=["active", "updated_at"])
            record_audit(owner, "digest.stop", row)
        return
    if not MarketBriefingPreference.objects.filter(
        user=owner, market_id=market_id, market__in=ghana_markets()
    ).exists():
        raise PermissionDenied
    eligible_catalog().get(pk=catalog_id)
    if (
        watches.filter(active=True).exclude(catalog_id=catalog_id).count()
        >= MAX_WATCHES
    ):
        raise ValueError("Watch limit")
    if (
        row
        and row.active
        and (row.source, row.threshold, row.alerts_only)
        == (source, threshold, alerts_only)
    ):
        return row
    row, _ = PriceWatch.objects.update_or_create(
        user=owner,
        market_id=market_id,
        catalog_id=catalog_id,
        defaults=dict(
            active=True,
            source=source,
            threshold=threshold,
            alerts_only=alerts_only,
            updated_at=timezone.now(),
        ),
    )
    record_audit(owner, "digest.watch", row)
    return row


def _publisher(edition):
    duties = live_grants().filter(
        user_id=edition.actor_id,
        role="ADMIN_STAFF",
        market_id=edition.market_id,
        scope="MARKET",
        source="APPROVED",
        capabilities__code__in=PRICE_CODES,
    )
    return (
        set(duties.values_list("capabilities__code", flat=True)) == {"PRICE_PUBLISH"}
        and ghana_markets().filter(pk=edition.market_id).exists()
    )


@transaction.atomic
def fanout(actor, market_id, *, hour=6):
    """MFA-authorized release of today's exact private sample set into a mock edition."""
    _require()
    authorize(actor, market_id, "PRICE_PUBLISH")
    if type(hour) is not int or not 6 <= hour < 12:
        raise ValueError("Invalid Ghana hour")
    ghana_markets().select_for_update().get(pk=market_id)
    now = timezone.now().astimezone(ACCRA)
    if now.hour >= 12:
        raise ValueError("Morning closed")
    day = now.date()
    previous = MorningEdition.objects.filter(market_id=market_id, day=day).first()
    if previous:
        return previous.pk
    due = max(now, now.replace(hour=hour, minute=0, second=0, microsecond=0))
    edition = MorningEdition.objects.create(
        actor=actor,
        market_id=market_id,
        day=day,
        scheduled_at=due,
        closes_at=now.replace(hour=12, minute=0, second=0, microsecond=0),
    )
    items = []
    for source in ("field", "offer"):
        approved = _approved(market_id, source)
        prior = {
            (p.catalog_id, p.unit, p.catalog_code, p.category_id): p
            for p in _historical(
                approved.filter(day=day - timedelta(days=1)).order_by("pk")
            )
        }
        snapshots = list(
            approved.filter(
                day=day, dispositions__actor=actor, dispositions__action="preview"
            )
            .distinct()
            .order_by("pk")[:101]
        )
        if len(snapshots) > 100:
            raise ValueError("Edition limit")
        for snap in snapshots:
            try:
                _recheck(snap, now)
            except Suppressed:
                continue
            items.append(
                EditionItem(
                    actor=actor,
                    edition=edition,
                    snapshot=snap,
                    previous=prior.get(
                        (
                            snap.catalog_id,
                            snap.unit,
                            snap.catalog_code,
                            snap.category_id,
                        )
                    ),
                )
            )
    if not items:
        raise ValueError("No approved samples")
    EditionItem.objects.bulk_create(items)
    record_audit(actor, "digest.schedule", edition, correlation_id=edition.pk)
    return edition.pk


def _line(item, now, threshold=None, alerts_only=False):
    snap = item.snapshot
    if snap.market_id != item.edition.market_id or snap.day != item.edition.day:
        return None
    try:
        _recheck(snap, now)
    except Suppressed:
        return None
    delta = None
    if item.previous_id:
        prior = item.previous
        if (
            prior.day == snap.day - timedelta(days=1)
            and prior.catalog_id == snap.catalog_id
            and prior.unit == snap.unit
            and prior.catalog_code == snap.catalog_code
            and prior.category_id == snap.category_id
            and _historical(_approved(snap.market_id, snap.source).filter(pk=prior.pk))
        ):
            delta = _pct(snap.price, prior.price)
    alert = bool(
        delta is not None
        and threshold is not None
        and abs(snap.price - prior.price) * 100 >= threshold * prior.price
    )
    if alerts_only and not alert:
        return None
    return dict(
        market=item.edition.market.name,
        product=snap.catalog.name,
        point=_view(snap),
        change=delta,
        alert=alert,
    )


def _selected(user, edition):
    return (
        eligible(user)
        and MarketBriefingPreference.objects.filter(
            user=user, market_id=edition.market_id, updated_at__lte=edition.recorded_at
        ).exists()
    )


def _create(user, edition, now):
    if (
        not _selected(user, edition)
        or MorningDigest.objects.filter(recipient=user, day=edition.day).exists()
    ):
        return
    watches = PriceWatch.objects.filter(
        user=user,
        market_id=edition.market_id,
        active=True,
        updated_at__lte=edition.recorded_at,
    )
    wanted = {(w.catalog_id, w.source): w for w in watches[:MAX_WATCHES]}
    pairs = []
    for item in edition.items.filter(
        snapshot__catalog_id__in=[k[0] for k in wanted]
    ).select_related("snapshot__catalog", "previous", "edition"):
        w = wanted.get((item.snapshot.catalog_id, item.snapshot.source))
        if w and _line(item, now, w.threshold, w.alerts_only):
            pairs.append((w, item))
    if not pairs:
        return
    digest = MorningDigest.objects.create(
        edition=edition, recipient=user, day=edition.day
    )
    DigestItem.objects.bulk_create(
        [
            DigestItem(
                actor_id=edition.actor_id,
                digest=digest,
                watch=w,
                item=i,
                watch_time=w.updated_at,
                threshold=w.threshold,
                alerts_only=w.alerts_only,
            )
            for w, i in pairs
        ]
    )
    inbox._capture("price_digest", digest.pk, user.pk, edition.scheduled_at)


@transaction.atomic
def run_page(edition_id):
    """One bounded transaction per invocation. Resume at the last committed recipient."""
    _require()
    edition = MorningEdition.objects.select_for_update().get(pk=edition_id)
    now = timezone.now()
    if not edition.scheduled_at <= now < edition.closes_at:
        return False
    if not _publisher(edition):
        last = edition.pages.order_by("-through").first()
        if not last or not last.complete:
            BriefingPage.objects.create(
                actor_id=edition.actor_id,
                edition=edition,
                through=last.through + 1 if last else 0,
                complete=True,
            )
        return False
    last = edition.pages.order_by("-through").first()
    if last and last.complete:
        return False
    ids = list(
        PriceWatch.objects.filter(
            market_id=edition.market_id,
            active=True,
            updated_at__lte=edition.recorded_at,
            user_id__gt=last.through if last else 0,
        )
        .values_list("user_id", flat=True)
        .distinct()
        .order_by("user_id")[: PAGE_SIZE + 1]
    )
    for user in (
        User.objects.select_for_update().filter(pk__in=ids[:PAGE_SIZE]).order_by("pk")
    ):
        _create(user, edition, now)
    complete = len(ids) <= PAGE_SIZE
    BriefingPage.objects.create(
        actor_id=edition.actor_id,
        edition=edition,
        through=(
            ids[min(PAGE_SIZE, len(ids)) - 1]
            if ids
            else (last.through + 1 if last else 0)
        ),
        complete=complete,
    )
    return not complete


def digest_lines(notice, user, *, external=False):
    if (
        not enabled()
        or notice.kind != "price_digest"
        or notice.recipient_id != user.pk
        or notice.outcome == "suppressed"
    ):
        return []
    digest = (
        MorningDigest.objects.select_related("edition")
        .filter(pk=notice.source_id, recipient=user)
        .first()
    )
    if not digest:
        return []
    edition = digest.edition
    now = timezone.now()
    if (
        notice.observed_at != edition.scheduled_at
        or now < edition.scheduled_at
        or now.astimezone(ACCRA).date() != edition.day
        or (external and now >= edition.closes_at)
        or not _publisher(edition)
        or not _selected(user, edition)
    ):
        return []
    lines = []
    for link in digest.lines.select_related(
        "watch", "item__edition", "item__snapshot__catalog", "item__previous"
    ).order_by("item__snapshot__catalog_code")[:MAX_WATCHES]:
        w = link.watch
        if (
            link.item.edition_id != edition.pk
            or not w.active
            or w.user_id != user.pk
            or w.updated_at != link.watch_time
            or w.market_id != edition.market_id
            or w.catalog_id != link.item.snapshot.catalog_id
            or w.source != link.item.snapshot.source
        ):
            continue
        line = _line(link.item, now, link.threshold, link.alerts_only)
        if line:
            lines.append(line)
    return lines


def seller_insights(user):
    _require()
    now = timezone.now()
    offers = (
        seller_products(user)
        .filter(
            pk__in=eligible_offers().filter(is_wholesale=False).values("pk"),
            catalog__isnull=False,
        )
        .values_list("store__market_id", "catalog_id")
    )
    pairs = set(
        offers.order_by("store__market_id", "catalog_id").distinct()[:MAX_WATCHES]
    )
    rows = []
    for market, product in sorted(pairs):
        items = EditionItem.objects.filter(
            edition__market_id=market,
            edition__day=now.astimezone(ACCRA).date(),
            edition__scheduled_at__lte=now,
            snapshot__catalog_id=product,
        ).select_related("edition__market", "snapshot__catalog", "previous")
        for item in items:
            if _publisher(item.edition):
                line = _line(item, now)
                if line:
                    rows.append(line)
    return rows
