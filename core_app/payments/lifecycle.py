"""Independent domain state graphs. Not an order transition or posting service."""
from enum import StrEnum


class PaymentState(StrEnum):
    INITIATED = "initiated"
    PENDING = "pending"
    UNCERTAIN = "uncertain"
    VERIFIED = "verified"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class AdjustmentState(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    SUBMITTED = "submitted"
    UNCERTAIN = "uncertain"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    FAILED = "failed"


class SettlementState(StrEnum):
    HELD = "held"
    ELIGIBLE = "eligible"
    PREPARED = "prepared"
    APPROVED = "approved"
    DISBURSEMENT_PENDING = "disbursement_pending"
    UNCERTAIN = "uncertain"
    SETTLED = "settled"
    FAILED = "failed"


P = PaymentState
A = AdjustmentState
S = SettlementState
GRAPHS = {
    P: {
        P.INITIATED: (P.PENDING, P.UNCERTAIN, P.FAILED, P.CANCELLED, P.EXPIRED),
        P.PENDING: (P.UNCERTAIN, P.VERIFIED, P.FAILED),
        P.UNCERTAIN: (P.VERIFIED, P.FAILED, P.PENDING),
    },
    A: {
        A.REQUESTED: (A.APPROVED, A.REJECTED),
        A.APPROVED: (A.SUBMITTED, A.REJECTED, A.UNCERTAIN),
        A.SUBMITTED: (A.CONFIRMED, A.FAILED, A.UNCERTAIN),
        A.UNCERTAIN: (A.CONFIRMED, A.FAILED, A.SUBMITTED),
    },
    S: {
        S.HELD: (S.ELIGIBLE,),
        S.ELIGIBLE: (S.HELD, S.PREPARED),
        S.PREPARED: (S.HELD, S.APPROVED),
        S.APPROVED: (S.HELD, S.DISBURSEMENT_PENDING, S.UNCERTAIN),
        S.DISBURSEMENT_PENDING: (S.SETTLED, S.FAILED, S.UNCERTAIN),
        S.UNCERTAIN: (S.SETTLED, S.FAILED, S.DISBURSEMENT_PENDING),
    },
}


def require_transition(before, after):
    """Structural graph only; later services must verify actor and evidence."""
    if type(before) is not type(after) or type(before) not in GRAPHS:
        raise ValueError("Financial state domains must match")
    if after not in GRAPHS[type(before)].get(before, ()):
        raise ValueError("Financial transition denied")
