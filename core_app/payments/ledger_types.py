"""Fixed synthetic chart and exact minor-unit allocation primitives (MD9.B)."""
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from .money import MAX_PESEWAS, from_minor_units

SHARED = UUID(int=0)
MAX_LINES = 101
MAX_REPORT_MINOR = 10**30 - 1


class Code(StrEnum):
    PROVIDER_CLEARING = "provider_clearing"
    SETTLEMENT_CLEARING = "settlement_clearing"
    BUYER_LIABILITY = "buyer_liability"
    SELLER_PAYABLE = "seller_payable"
    PROCUREMENT_ADVANCE = "procurement_advance"
    PROCUREMENT_EXPENSE = "procurement_expense"
    DELIVERY_PAYABLE = "delivery_payable"
    ERRAND_PAYABLE = "errand_payable"
    PLATFORM_REVENUE = "platform_revenue"
    PROVIDER_FEE = "provider_fee"


class Side(StrEnum):
    DEBIT = "D"
    CREDIT = "C"


class Kind(StrEnum):
    COLLECTION = "collection"
    ALLOCATION = "allocation"
    REVERSAL = "reversal"
    REFUND = "refund"
    SETTLEMENT = "settlement"
    PAYOUT = "payout"
    ADVANCE = "advance"
    RETURN = "return"


SHARED_CODES = frozenset((Code.PROVIDER_CLEARING, Code.SETTLEMENT_CLEARING,
                         Code.PLATFORM_REVENUE, Code.PROVIDER_FEE, Code.PROCUREMENT_EXPENSE))
DEBIT_CODES = frozenset((Code.PROVIDER_CLEARING, Code.SETTLEMENT_CLEARING,
                        Code.PROCUREMENT_ADVANCE, Code.PROCUREMENT_EXPENSE, Code.PROVIDER_FEE))
ALLOCATION_CODES = frozenset((Code.SELLER_PAYABLE, Code.DELIVERY_PAYABLE, Code.ERRAND_PAYABLE))


def opaque(value):
    if not isinstance(value, UUID) or value == SHARED:
        raise ValueError("A nonzero opaque UUID is required")
    return value


def positive_minor(value):
    if not from_minor_units(value):
        raise ValueError("A positive exact minor-unit amount is required")
    return value


@dataclass(frozen=True)
class Entry:
    code: Code
    subject: UUID
    side: Side
    amount_minor: int

    def __post_init__(self):
        if not isinstance(self.code, Code) or not isinstance(self.side, Side):
            raise ValueError("Invalid chart code or side")
        if not isinstance(self.subject, UUID) or (self.subject == SHARED) != (self.code in SHARED_CODES):
            raise ValueError("Invalid chart subject")
        positive_minor(self.amount_minor)


def normalized(entries):
    rows = tuple(entries)
    if not 2 <= len(rows) <= MAX_LINES or any(type(e) is not Entry for e in rows):
        raise ValueError("Invalid journal lines")
    # One line per account; no cosmetic netting or duplicate lines.
    if len({(e.code, e.subject) for e in rows}) != len(rows):
        raise ValueError("Duplicate journal account")
    debit = sum(e.amount_minor for e in rows if e.side is Side.DEBIT)
    credit = sum(e.amount_minor for e in rows if e.side is Side.CREDIT)
    if not 0 < debit == credit <= MAX_PESEWAS:
        raise ValueError("Journal must balance exactly within its transaction limit")
    return tuple(sorted(rows, key=lambda e: (e.code.value, e.subject.hex))), debit


def allocate_minor(total, weights):
    """Largest remainder by immutable UUID key. No invented commercial rates."""
    positive_minor(total)
    if not isinstance(weights, dict) or not 1 <= len(weights) <= MAX_LINES - 1:
        raise ValueError("Invalid allocation weights")
    for ref, weight in weights.items():
        opaque(ref)
        positive_minor(weight)
    denominator = sum(weights.values())
    quotients = {ref: divmod(total * weight, denominator) for ref, weight in weights.items()}
    result = {ref: parts[0] for ref, parts in quotients.items()}
    remainder = total - sum(result.values())
    for ref in sorted(quotients, key=lambda k: (-quotients[k][1], k.hex))[:remainder]:
        result[ref] += 1
    return dict(sorted(result.items(), key=lambda item: item[0].hex))
