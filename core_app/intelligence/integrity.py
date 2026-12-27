"""Read-only checks of retained facts, independent of current seller eligibility."""

from datetime import timedelta
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models import Count, F, Exists, OuterRef
from core_app import models as m
from .collection import ACCRA
from .quality import audited, independent
from .references import _balanced, Suppressed

GUARDED = (
    m.PriceObservation,
    m.PriceReview,
    m.CollectionAssignment,
    m.CollectionReceipt,
    m.QualityDecision,
    m.QuoteCorrection,
    m.ReferenceSnapshot,
    m.ReferenceMember,
    m.ReferenceDisposition,
    m.MorningEdition,
    m.EditionItem,
    m.BriefingPage,
    m.MorningDigest,
    m.DigestItem,
)


def protected():
    with connection.cursor() as cursor:
        cursor.execute("""SELECT tgrelid FROM pg_trigger WHERE tgname='md10_guard'
        AND tgtype=27 AND NOT tgisinternal AND tgenabled IN ('O','A')
        AND tgqual IS NULL AND tgfoid='md10_preserve()'::regprocedure""")
        ids = {row[0] for row in cursor}
        cursor.execute(
            "SELECT to_regclass(name)::oid FROM unnest(%s::text[]) AS name",
            [[model._meta.db_table for model in GUARDED]],
        )
        return sum(row[0] in ids for row in cursor)


def valid_observation(row):
    action = "price.correct" if row.corrects_id else "price.capture"
    if (
        not audited(row, action, row.pk)
        or row.currency != "GHS"
        or row.actor_id == row.seller.user_id
    ):
        return False
    if row.source == "offer":
        event = row.event
        return event is not None and (
            event.market_id_snapshot,
            event.seller_id_snapshot,
            event.catalog_code,
            event.unit,
            event.after_effective,
            event.currency,
            event.created_at,
        ) == (
            row.market_id,
            row.seller_id,
            row.catalog_code,
            row.unit,
            row.price,
            row.currency,
            row.observed_at,
        )
    original = row.corrects or row
    if not hasattr(original, "receipt") or original.corrects_id:
        return False
    receipt = original.receipt
    task = receipt.assignment
    from .collection import normalize
    from types import SimpleNamespace

    catalog = SimpleNamespace(code=row.catalog_code, unit=row.unit)
    try:
        amount = receipt.amount
        if row.corrects_id:
            if not (
                row.amendment.actor_id == row.actor_id
                and original.review.quality.reason == "wrong_price"
                and original.review.outcome == "rejected"
                and row.observed_at == original.observed_at
                and row.seller_id == original.seller_id
                and row.catalog_id == original.catalog_id
                and row.market_id == original.market_id
            ):
                return False
            amount = row.amendment.amount
        return (
            receipt.attestation == "public-retail-v1"
            and task.collector_id
            == receipt.actor_id
            == row.actor_id
            == original.actor_id
            and task.actor_id != row.actor_id
            and (
                task.market_id,
                task.seller_id,
                task.catalog_id,
                task.catalog_code,
                task.unit,
                task.day,
            )
            == (
                row.market_id,
                row.seller_id,
                row.catalog_id,
                row.catalog_code,
                row.unit,
                row.observed_at.astimezone(ACCRA).date(),
            )
            and audited(task, "price.assign", task.pk)
            and audited(receipt, "price.attest", task.pk)
            and normalize(catalog, receipt.quantity, receipt.unit, amount) == row.price
        )
    except (ValueError, AttributeError):
        return False


def valid_review(review):
    try:
        independent(review.actor, review.observation)
    except PermissionDenied:
        return False
    return (
        hasattr(review, "quality")
        and review.actor_id == review.quality.actor_id
        and audited(review, "price." + review.outcome, review.observation_id)
    )


def valid_sample(s):
    if (
        not audited(s, "reference.capture", s.pk)
        or s.cutoff.astimezone(ACCRA).date() != s.day
    ):
        return False
    votes = []
    groups = {}
    for link in s.members.select_related("observation__review__quality").iterator():
        row = link.observation
        if (
            link.actor_id != s.actor_id
            or row.observed_at > s.cutoff
            or (
                row.market_id,
                row.catalog_id,
                row.catalog_code,
                row.unit,
                row.source,
                row.observed_at.astimezone(ACCRA).date(),
            )
            != (s.market_id, s.catalog_id, s.catalog_code, s.unit, s.source, s.day)
            or not hasattr(row, "review")
            or row.review.outcome != "verified"
            or not hasattr(row.review, "quality")
            or row.review.quality.reason != "confirmed"
            or groups.setdefault(row.seller_id, link.group_number) != link.group_number
        ):
            return False
        votes.append((link.group_number, row.price))
    try:
        return len(votes) == s.sample_size and _balanced(votes) == (s.price, s.groups)
    except Suppressed:
        return False


def valid_item(item):
    s, e = item.snapshot, item.edition
    if not (
        item.actor_id == e.actor_id
        and s.market_id == e.market_id
        and s.day == e.day
        and s.dispositions.filter(
            action="preview", actor_id=e.actor_id, recorded_at__lte=e.recorded_at
        ).exists()
    ):
        return False
    p = item.previous
    return not p or (
        p.day == s.day - timedelta(days=1)
        and (p.market_id, p.catalog_id, p.catalog_code, p.category_id, p.source, p.unit)
        == (s.market_id, s.catalog_id, s.catalog_code, s.category_id, s.source, s.unit)
        and p.dispositions.filter(
            action="preview", recorded_at__lte=e.recorded_at
        ).exists()
    )


def inspect():
    def invalid(rows, check):
        return sum(not check(obj) for obj in rows.iterator(chunk_size=200))

    notices = m.BusinessNotification.objects.filter(
        kind="price_digest",
        source_id=OuterRef("pk"),
        recipient_id=OuterRef("recipient_id"),
        observed_at=OuterRef("edition__scheduled_at"),
    )
    return {
        "observations": invalid(
            m.PriceObservation.objects.select_related(
                "event", "seller", "corrects", "receipt__assignment"
            ),
            valid_observation,
        ),
        "reviews": invalid(
            m.PriceReview.objects.select_related(
                "quality", "observation__seller", "actor"
            ),
            valid_review,
        ),
        "samples": invalid(m.ReferenceSnapshot.objects.all(), valid_sample),
        "dispositions": invalid(
            m.ReferenceDisposition.objects.all(),
            lambda d: audited(d, "reference." + d.action, d.snapshot_id),
        ),
        "editions": invalid(
            m.MorningEdition.objects.annotate(n=Count("items")),
            lambda e: 0 < e.n <= 200
            and audited(e, "digest.schedule", e.pk)
            and e.day == e.scheduled_at.astimezone(ACCRA).date()
            and e.closes_at
            == e.scheduled_at.astimezone(ACCRA).replace(
                hour=12, minute=0, second=0, microsecond=0
            ),
        ),
        "items": invalid(
            m.EditionItem.objects.select_related("snapshot", "edition", "previous"),
            valid_item,
        ),
        "pages": m.BriefingPage.objects.exclude(
            actor_id=F("edition__actor_id")
        ).count(),
        "digests": m.MorningDigest.objects.annotate(n=Count("lines"))
        .exclude(Exists(notices), day=F("edition__day"), n__range=(1, 10))
        .count(),
        "lines": m.DigestItem.objects.exclude(
            actor_id=F("digest__edition__actor_id"),
            item__edition_id=F("digest__edition_id"),
            watch__user_id=F("digest__recipient_id"),
            watch__market_id=F("digest__edition__market_id"),
            watch__catalog_id=F("item__snapshot__catalog_id"),
            watch_time__lte=F("digest__edition__recorded_at"),
        ).count(),
    }
