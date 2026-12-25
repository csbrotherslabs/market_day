"""Private release rehearsal only. Never fan out or populate MD8 briefings."""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from core_app.models import ReferenceSnapshot, ReferenceDisposition
from core_app.services import record_audit
from .collection import authorize
from .references import _check, _recheck


@transaction.atomic
def decide(actor, market_id, snapshot_id, action, *, checked=False):
    authorize(actor, market_id, "PRICE_PUBLISH")
    snap = ReferenceSnapshot.objects.select_for_update().get(
        pk=snapshot_id, market_id=market_id
    )
    _check(
        action in ("preview", "withdraw")
        and not snap.dispositions.filter(action="withdraw").exists()
    )
    if action == "preview":
        _check(checked is True and not snap.dispositions.exists())
        rows = _recheck(snap, timezone.now())
        for row in rows:
            original = row.corrects or row
            if (
                actor.pk
                in (
                    snap.actor_id,
                    row.actor_id,
                    row.review.actor_id,
                    row.seller.user_id,
                )
                or (row.event_id and actor.pk == row.event.actor_id_snapshot)
                or (
                    hasattr(original, "receipt")
                    and actor.pk == original.receipt.assignment.actor_id
                )
            ):
                raise PermissionDenied
    disposition = ReferenceDisposition.objects.create(
        snapshot=snap, actor=actor, action=action
    )
    record_audit(actor, "reference." + action, disposition, correlation_id=snap.pk)


@transaction.atomic
def publish(actor, market_id):
    authorize(actor, market_id, "PRICE_PUBLISH")
    raise PermissionDenied("Market intelligence release disabled")
