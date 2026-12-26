from django.db import transaction
from core_app.models import PriceObservation, PriceReview, QualityDecision, Market
from core_app.services import record_audit
from .collection import authorize
from .quality import independent, screen

REASONS = {
    "verified": ("confirmed",),
    "outlier": ("quarantine",),
    "rejected": ("unconfirmed", "wrong_measure", "wrong_price", "suspected_abuse"),
}


@transaction.atomic
def review(actor, market_id, observation_id, outcome, *, reason=None):
    authorize(actor, market_id, "PRICE_VERIFY")
    # Serialize same-market decisions so simultaneous approvals see prior peers.
    Market.objects.select_for_update().get(pk=market_id)
    row = PriceObservation.objects.select_for_update().get(
        pk=observation_id, market_id=market_id
    )
    if hasattr(row, "replacement") or hasattr(row, "review") or outcome not in REASONS:
        raise ValueError("Invalid review")
    independent(actor, row)
    finding = screen(row)
    if reason is None:
        reason = REASONS[outcome][0]
    if reason not in REASONS[outcome] or (outcome == "verified" and finding.blocked):
        raise ValueError("Review conflicts with evidence")
    if reason == "wrong_price" and (
        row.source != "field"
        or row.corrects_id
        or finding.code not in ("clear", "limited", "anomaly")
    ):
        raise ValueError("New collection required")
    result = PriceReview.objects.create(actor=actor, observation=row, outcome=outcome)
    QualityDecision.objects.create(
        actor=actor,
        review=result,
        finding=finding.code,
        peer_count=finding.peers,
        reason=reason,
    )
    record_audit(
        actor, "price." + outcome, result, reason=reason, correlation_id=row.pk
    )
    return result
