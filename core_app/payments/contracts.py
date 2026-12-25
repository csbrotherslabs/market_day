"""Provider-neutral, non-PII financial metadata. No actual funds or credentials."""
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol
from uuid import UUID
from .money import CURRENCY, from_minor_units


class Operation(StrEnum):
    COLLECT = "collect"
    REFUND = "refund"
    PAYOUT = "payout"


class Channel(StrEnum):
    MOBILE_MONEY = "mobile_money"
    CARD = "card"
    BANK = "bank"


class Submission(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


class ProviderStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PaymentRequest:
    """Opaque references only. Later C–E bind these to immutable domain records."""
    request_id: UUID
    operation: Operation
    subject_id: UUID = field(repr=False)
    channel: Channel
    amount_minor: int = field(repr=False)
    currency: str = CURRENCY
    original_collection: UUID | None = field(default=None, repr=False)

    def __post_init__(self):
        if not isinstance(self.request_id, UUID) or not isinstance(self.subject_id, UUID):
            raise ValueError("Invalid opaque payment identifiers")
        if not isinstance(self.operation, Operation) or not isinstance(self.channel, Channel):
            raise ValueError("Invalid financial operation or channel")
        if not from_minor_units(self.amount_minor, currency=self.currency):
            raise ValueError("Payment request amount must be positive")
        if self.operation is Operation.REFUND:
            if not isinstance(self.original_collection, UUID) or self.original_collection == self.request_id:
                raise ValueError("Refund requires original collection reference")
        elif self.original_collection is not None:
            raise ValueError("Unexpected original collection")


@dataclass(frozen=True)
class SubmissionReceipt:
    request_id: UUID
    submission: Submission
    provider_reference: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ProviderObservation:
    """An observation, not posting authority or proof of available settled funds."""
    request_id: UUID
    operation: Operation
    provider_reference: str = field(repr=False)
    status: ProviderStatus
    amount_minor: int = field(repr=False)
    currency: str = CURRENCY
    synthetic: bool = True


@dataclass(frozen=True)
class StatementPage:
    observations: tuple[ProviderObservation, ...] = field(repr=False)
    next_offset: int | None = None
    synthetic: bool = True


class PaymentProvider(Protocol):
    def submit(self, request: PaymentRequest) -> SubmissionReceipt: ...
    def verify(self, request_id: UUID) -> ProviderObservation: ...
    def statement(self, *, offset: int = 0, limit: int = 100) -> StatementPage: ...
