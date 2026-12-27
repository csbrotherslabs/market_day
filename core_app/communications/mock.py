"""Explicitly synthetic, bounded, no-network transport and policy demonstration.

No real user data, code/body, credentials, provider URL or worker invocation.
The in-process counter/receipt cache is NOT a production quota or durable outbox.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from re import fullmatch
from uuid import UUID

from .config import CommunicationConfig
from .contracts import (
    Channel, ConsentDecision, ConsentEvidence, DeliveryIntent, Purpose, SubmissionOutcome,
    SubmissionReceipt, TemplateApproval, TemplateVersion, aware,
)


class CommunicationDenied(Exception):
    """Privacy-safe rejection; never includes recipient or payload."""


@dataclass(frozen=True)
class MockTransport:
    channel: Channel
    outcome: SubmissionOutcome = SubmissionOutcome.ACCEPTED

    def __post_init__(self):
        if not isinstance(self.channel, Channel) or not isinstance(self.outcome, SubmissionOutcome):
            raise ValueError("Invalid synthetic transport")

    def submit(self, intent: DeliveryIntent) -> SubmissionReceipt:
        if intent.template.channel != self.channel:
            raise CommunicationDenied("Channel mismatch")
        reference = f"mock-{intent.request_id.hex}" if self.outcome == SubmissionOutcome.ACCEPTED else None
        return SubmissionReceipt(intent.request_id, self.outcome, reference)


class MockGateway:
    """Shows fail-closed policy, idempotency and attempt budget with synthetic metadata."""

    def __init__(self, config: CommunicationConfig, transports: tuple[MockTransport, ...]):
        if config.mode != "mock" or config.environment not in ("development", "test"):
            raise CommunicationDenied("Synthetic communication disabled")
        if any(type(t) is not MockTransport for t in transports):
            raise CommunicationDenied("Only built-in synthetic transports are allowed")
        self._config = config
        self._transports = {t.channel: t for t in transports}
        if len(self._transports) != len(transports):
            raise CommunicationDenied("Duplicate synthetic channel")
        self._lock = Lock()
        self._receipts = {}
        self._attempts = 0
        self._day = None

    def _validate(self, intent, now):
        if type(intent) is not DeliveryIntent or type(intent.template) is not TemplateVersion or type(intent.evidence) is not ConsentEvidence:
            raise CommunicationDenied("Invalid synthetic metadata")
        template, evidence = intent.template, intent.evidence
        if (
            not all(isinstance(value, UUID) for value in
                    (intent.request_id, intent.recipient, template.template_id, evidence.evidence_id, evidence.subject))
            or not isinstance(template.channel, Channel) or not isinstance(template.purpose, Purpose)
            or template.approval is not TemplateApproval.SYNTHETIC
            or type(template.version) is not int or template.version < 1
            or not isinstance(template.locale, str) or not fullmatch(r"[a-z]{2,3}([-_][A-Za-z]{2,8})?", template.locale)
            or evidence.subject != intent.recipient or evidence.channel is not template.channel
            or evidence.purpose is not template.purpose or evidence.decision is not ConsentDecision.OPT_IN
            or type(evidence.policy_version) is not int or evidence.policy_version < 1
            or not aware(now) or not aware(intent.expires_at) or not aware(evidence.recorded_at)
            or evidence.recorded_at > now or intent.expires_at <= now
            or (evidence.expires_at is not None and
                (not aware(evidence.expires_at) or evidence.expires_at <= now))
        ):
            raise CommunicationDenied("Synthetic communication policy denied")
        # Authentication is a contemporaneous challenge, not a subscription.
        if template.purpose is Purpose.AUTHENTICATION:
            if template.channel not in (Channel.WHATSAPP, Channel.SMS) or evidence.expires_at is None:
                raise CommunicationDenied("Authentication context required")
            if intent.expires_at > evidence.expires_at:
                raise CommunicationDenied("Authentication context expired")

    def submit(self, intent: DeliveryIntent, *, now: datetime) -> SubmissionReceipt:
        self._validate(intent, now)
        transport = self._transports.get(intent.template.channel)
        if transport is None:
            raise CommunicationDenied("Synthetic channel unavailable")
        day = now.astimezone(timezone.utc).date()  # Africa/Accra is UTC; deployment clock is server-owned.
        with self._lock:
            if self._day is not None and day < self._day:
                raise CommunicationDenied("Synthetic clock moved backwards")
            if day != self._day:
                self._day, self._attempts = day, 0
                self._receipts.clear()
            previous = self._receipts.get(intent.request_id)
            if previous is not None:
                prior_intent, receipt = previous
                if prior_intent != intent:
                    raise CommunicationDenied("Synthetic request conflict")
                return receipt
            if self._attempts >= self._config.daily_attempt_limit:
                raise CommunicationDenied("Synthetic attempt budget exhausted")
            self._attempts += 1
            receipt = transport.submit(intent)
            self._receipts[intent.request_id] = (intent, receipt)
            return receipt

    def usage(self):
        with self._lock:
            limit = self._config.daily_attempt_limit
            attempts = self._attempts
            return {"attempts": attempts, "limit": limit,
                    "alert": attempts * 100 >= limit * self._config.alert_percent}
