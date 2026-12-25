from django.core.exceptions import PermissionDenied
from django.db import transaction
from core_app.models import PriceObservation, PriceReview
from core_app.services import record_audit
from .access import require


@transaction.atomic
def review(actor, market_id, observation_id, outcome):
    require(actor, market_id, "PRICE_VERIFY")
    row = PriceObservation.objects.select_for_update().get(
        pk=observation_id, market_id=market_id
    )
    if (
        hasattr(row, "replacement")
        or hasattr(row, "review")
        or outcome not in ("verified", "outlier", "rejected")
    ):
        raise ValueError("Invalid review")
    if row.event_id and row.event.actor_id_snapshot == actor.pk:
        raise PermissionDenied
    ancestor = row
    while ancestor:
        if actor.pk in (ancestor.actor_id, row.seller.user_id):
            raise PermissionDenied
        ancestor = ancestor.corrects
    result = PriceReview.objects.create(actor=actor, observation=row, outcome=outcome)
    record_audit(actor, "price." + outcome, result, correlation_id=row.pk)
    return result
