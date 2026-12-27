"""Non-PII message metadata contracts. Persistence and secret payload handling follow in B-D."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class Channel(StrEnum):
    WHATSAPP = "whatsapp"
    SMS = "sms"
    IN_APP = "in_app"
    EMAIL = "email"


class Purpose(StrEnum):
    AUTHENTICATION = "authentication"
    TRANSACTIONAL = "transactional"
    SUPPORT = "support"
    MARKET_BRIEFING = "market_briefing"
    MARKETING = "marketing"


class TemplateApproval(StrEnum):
    DRAFT = "draft"
    SYNTHETIC = "synthetic"
    APPROVED = "approved"
    PAUSED = "paused"
    REJECTED = "rejected"


class MessageState(StrEnum):
    QUEUED = "queued"
    SUBMITTING = "submitting"
    ACCEPTED = "accepted"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"
    UNKNOWN = "unknown"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class SubmissionOutcome(StrEnum):
    ACCEPTED = "accepted"
    RETRYABLE_REJECTION = "retryable_rejection"
    PERMANENT_REJECTION = "permanent_rejection"
    UNKNOWN = "unknown"


class ConsentDecision(StrEnum):
    OPT_IN = "opt_in"
    OPT_OUT = "opt_out"


def aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


@dataclass(frozen=True)
class TemplateVersion:
    template_id: UUID
    version: int
    channel: Channel
    purpose: Purpose
    locale: str
    approval: TemplateApproval


@dataclass(frozen=True)
class ConsentEvidence:
    """Current purpose/channel-specific decision, never inferred from a verified number."""
    evidence_id: UUID
    subject: UUID = field(repr=False)
    channel: Channel
    purpose: Purpose
    decision: ConsentDecision
    policy_version: int
    recorded_at: datetime
    expires_at: datetime | None = None


@dataclass(frozen=True)
class DeliveryIntent:
    """Opaque references only. No phone, email, OTP, message body or order details."""
    request_id: UUID
    recipient: UUID = field(repr=False)
    template: TemplateVersion
    evidence: ConsentEvidence = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True)
class SubmissionReceipt:
    request_id: UUID
    outcome: SubmissionOutcome
    provider_reference: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class DeliveryEvent:
    event_id: UUID
    request_id: UUID
    state: MessageState
    observed_at: datetime


class MessageTransport(Protocol):
    """Metadata-only synthetic contract. Live payload boundary will be qualified separately."""
    channel: Channel

    def submit(self, intent: DeliveryIntent) -> SubmissionReceipt: ...
