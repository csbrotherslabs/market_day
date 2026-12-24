"""Durable mock-only notification gateway. Trusted service entry points, no domain mutations."""
from datetime import timedelta
from uuid import UUID, uuid4
from re import fullmatch

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from core_app.models import (CommunicationTemplate, CommunicationConsent, CommunicationOutbox,
    CommunicationAttempt, CommunicationEvent, PhoneIdentity)
from .adapters import adapter_for, reference
from .budget import reserve_daily_attempt
from .contracts import (Channel, Purpose, TemplateApproval, ConsentDecision, TemplateVersion,
    ConsentEvidence, DeliveryIntent, SubmissionReceipt, SubmissionOutcome, aware)
from .mock import CommunicationDenied
from .otp import otp_enabled
from .phone_crypto import validate_webhook_key
from .phone_identity import eligible

POLICY_VERSION = 1
LEASE = timedelta(minutes=2)
MAX_ATTEMPTS = 3
CHANNELS = ("whatsapp", "sms")
PURPOSES = ("transactional", "support", "market_briefing", "marketing")
# Versioned immutable, nonpersonal copy. No interpolation, links, amounts, addresses,
# OTPs, merchant details, order IDs or free-text messages.
CATALOG = {
    ("order_update", 1, "en"): ("transactional", "There is an order update. Sign in to Market Day to view it."),
    ("delivery_update", 1, "en"): ("transactional", "There is a delivery update. Sign in to Market Day to view it."),
    ("support_update", 1, "en"): ("support", "There is a support update. Sign in to Market Day to view it."),
    ("market_briefing", 1, "en"): ("market_briefing", "A new market briefing is available in Market Day."),
    ("market_news", 1, "en"): ("marketing", "New Market Day news is available in your account."),
}


def enabled():
    return otp_enabled() and validate_webhook_key(settings.MD8_WEBHOOK_KEY, settings.MD8_PHONE_INDEX_KEY,
        settings.MD8_PHONE_ENCRYPTION_KEY, settings.MD8_OTP_KEY)


def _require():
    if not enabled():
        raise CommunicationDenied("Synthetic gateway unavailable")


def _id(value):
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise CommunicationDenied("Invalid opaque reference") from None


def _scope(channel, purpose):
    if channel not in CHANNELS or purpose not in PURPOSES:
        raise CommunicationDenied("Unsupported communication scope")


@transaction.atomic
def publish_template(*, code, version, channel, locale="en"):
    """Trusted local catalog provisioning only; no arbitrary copy or activation."""
    _require()
    if type(version) is not int or channel not in CHANNELS:
        raise CommunicationDenied("Unsupported template")
    entry = CATALOG.get((code, version, locale))
    if not entry:
        raise CommunicationDenied("Unsupported template")
    purpose, body = entry
    row, _ = CommunicationTemplate.objects.get_or_create(code=code, version=version, channel=channel,
        locale=locale, defaults={"purpose": purpose, "body": body, "state": "synthetic"})
    if (row.purpose, row.body) != (purpose, body):
        raise CommunicationDenied("Template conflicts with catalog")
    # Publishing the same version never reactivates a paused template.
    return row


@transaction.atomic
def pause_template(template_id):
    _require()
    row = CommunicationTemplate.objects.select_for_update().filter(pk=_id(template_id)).first()
    if not row:
        raise CommunicationDenied("Unknown template")
    if row.state == "synthetic":
        row.state = "paused"
        row.save(update_fields=["state"])


def _valid_template(row):
    return (row.state == "synthetic" and row.channel in CHANNELS
            and CATALOG.get((row.code, row.version, row.locale)) == (row.purpose, row.body))


def _latest(claim_id, channel, purpose):
    return CommunicationConsent.objects.filter(claim_id=claim_id, channel=channel,
                                                purpose=purpose).order_by("-revision").first()


@transaction.atomic
def record_consent(*, actor_id, claim_id, channel, purpose, decision):
    """The caller must be an independently authenticated account owner.
    No public grant route, no staff override, no implied consent or fan-out.
    """
    _require()
    _scope(channel, purpose)
    if decision not in ("opt_in", "opt_out"):
        raise CommunicationDenied("Invalid consent decision")
    user = User.objects.select_for_update().filter(pk=actor_id, is_active=True).first()
    claim = PhoneIdentity.objects.filter(pk=_id(claim_id), user=user).first() if user else None
    if not claim or (decision == "opt_in" and
            (claim.revoked_at is not None or claim.method != "MOCK_OTP" or not eligible(user))):
        raise CommunicationDenied("Consent unavailable")
    latest = _latest(claim.pk, channel, purpose)
    # Coalesce exact duplicate decisions, but preserve revocation/re-grant history.
    if latest and latest.decision == decision and latest.policy_version == POLICY_VERSION:
        return latest
    return CommunicationConsent.objects.create(claim=claim, channel=channel, purpose=purpose,
        decision=decision, revision=latest.revision+1 if latest else 1, policy_version=POLICY_VERSION)


def _policy(user, claim, template, consent):
    if not (user and user.is_active and eligible(user) and claim and claim.user_id == user.pk
            and claim.method == "MOCK_OTP" and claim.revoked_at is None
            and _valid_template(template) and consent and consent.claim_id == claim.pk
            and consent.channel == template.channel and consent.purpose == template.purpose
            and consent.decision == "opt_in" and consent.policy_version == POLICY_VERSION
            and consent.recorded_at <= timezone.now()):
        return False
    from .languages import selected_locale
    if selected_locale(user) != template.locale:
        return False
    current = _latest(claim.pk, template.channel, template.purpose)
    return current is not None and current.pk == consent.pk


@transaction.atomic
def enqueue(*, event_key, claim_id, template_id, expires_at):
    """Only an already-authorized domain event producer calls this inside its
    own transaction. No broker call here; committed rows are the durable queue.
    """
    _require()
    event_key, claim_id, template_id = map(_id, (event_key, claim_id, template_id))
    snapshot = PhoneIdentity.objects.filter(pk=claim_id).values("user_id").first()
    user = User.objects.select_for_update().filter(pk=snapshot["user_id"]).first() if snapshot else None
    claim = PhoneIdentity.objects.filter(pk=claim_id).first()
    template = CommunicationTemplate.objects.select_for_update().filter(pk=template_id).first()
    if not user or not claim or not template or not aware(expires_at):
        raise CommunicationDenied("Notification unavailable")
    existing = CommunicationOutbox.objects.filter(event_key=event_key, claim=claim,
        channel=template.channel, purpose=template.purpose).first()
    if existing:
        if existing.template_id != template.pk or existing.expires_at != expires_at:
            raise CommunicationDenied("Conflicting logical message")
        return existing
    now = timezone.now()
    consent = _latest(claim.pk, template.channel, template.purpose)
    from .notifications import external_allowed
    if (not now < expires_at <= now+timedelta(hours=24) or not _policy(user, claim, template, consent)
            or not external_allowed(event_key, user, template, consent)):
        raise CommunicationDenied("Notification unavailable")
    return CommunicationOutbox.objects.create(event_key=event_key, claim=claim, template=template,
        consent=consent, channel=template.channel, purpose=template.purpose, expires_at=expires_at,
        next_at=now, created_at=now, updated_at=now)


def _lock_message(message_id):
    # Lock ordering: user -> template -> outbox -> attempt. Consent changes and
    # phone replacement serialize on the same user row before any submission.
    snapshot = CommunicationOutbox.objects.filter(pk=_id(message_id)).values("claim__user_id", "template_id").first()
    if not snapshot:
        return None, None, None, None
    user = User.objects.select_for_update().filter(pk=snapshot["claim__user_id"]).first()
    template = CommunicationTemplate.objects.select_for_update().get(pk=snapshot["template_id"])
    message = CommunicationOutbox.objects.select_for_update().get(pk=message_id)
    return user, template, message, PhoneIdentity.objects.get(pk=message.claim_id)


def _state(message, state, now, reason="", next_at=None):
    message.state, message.updated_at, message.reason = state, now, reason
    if next_at is not None:
        message.next_at = next_at
    message.save(update_fields=["state", "updated_at", "reason", "next_at", "attempts"])


def _finish(attempt, outcome, now):
    attempt.outcome, attempt.finished_at = outcome, now
    attempt.save(update_fields=["outcome", "finished_at"])


@transaction.atomic(durable=True)
def reserve(message_id):
    """Commit reservation before the transport can run. A crash is ambiguous."""
    _require()
    user, template, message, claim = _lock_message(message_id)
    now = timezone.now()
    if not message or message.state != "queued" or message.next_at > now:
        return None
    if message.expires_at <= now:
        _state(message, "expired", now, "expiry")
        return None
    from .notifications import external_allowed
    if (not _policy(user, claim, template, message.consent)
            or not external_allowed(message.event_key, user, template, message.consent)):
        _state(message, "cancelled", now, "policy")
        return None
    if message.attempts >= MAX_ATTEMPTS:
        # Never create a fourth attempt (normally unreachable).
        _state(message, "cancelled", now, "retry_exhausted")
        return None
    if not reserve_daily_attempt():
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0)+timedelta(days=1)
        _state(message, "queued", now, "budget", min(tomorrow, message.expires_at))
        return None
    adapter = adapter_for(message.channel)
    identifier = uuid4()
    message.attempts += 1
    _state(message, "submitting", now)
    CommunicationAttempt.objects.create(id=identifier, message=message, number=message.attempts,
        provider=adapter.provider, reference=reference(adapter.provider, identifier), reserved_at=now)
    return identifier


def _intent(message, template, consent, attempt):
    return DeliveryIntent(attempt.pk, message.claim_id,
        TemplateVersion(template.pk, template.version, Channel(template.channel), Purpose(template.purpose),
                        template.locale, TemplateApproval.SYNTHETIC),
        ConsentEvidence(consent.pk, message.claim_id, Channel(consent.channel), Purpose(consent.purpose),
                        ConsentDecision.OPT_IN, consent.policy_version, consent.recorded_at),
        message.expires_at)


@transaction.atomic(durable=True)
def submit_reserved(attempt_id):
    """Only built-in mocks can execute while locks are held. In live work,
    qualify external I/O, leases, consent cutoff and idempotency independently.
    """
    _require()
    snapshot = CommunicationAttempt.objects.filter(pk=_id(attempt_id)).values("message_id").first()
    if not snapshot:
        return
    user, template, message, claim = _lock_message(snapshot["message_id"])
    attempt = CommunicationAttempt.objects.select_for_update().get(pk=attempt_id)
    now = timezone.now()
    if attempt.outcome != "reserved" or message.state != "submitting" or message.attempts != attempt.number:
        return
    if now >= attempt.reserved_at + LEASE:
        _finish(attempt, "unknown", now)
        _state(message, "unknown", now, "ambiguous")
        return
    from .notifications import external_allowed
    if (message.expires_at <= now or not _policy(user, claim, template, message.consent)
            or not external_allowed(message.event_key, user, template, message.consent)):
        _finish(attempt, "cancelled", now)
        _state(message, "expired" if message.expires_at <= now else "cancelled", now,
               "expiry" if message.expires_at <= now else "policy")
        return
    # Mock accepts metadata only. Validate receipt identity/provider/reference.
    try:
        adapter = adapter_for(message.channel)
        if adapter.provider != attempt.provider or reference(adapter.provider, attempt.pk) != attempt.reference:
            raise CommunicationDenied("Invalid reservation")
        result = adapter.submit(_intent(message, template, message.consent, attempt), now=now)
        if (not isinstance(result, SubmissionReceipt) or result.request_id != attempt.pk
                or not isinstance(result.outcome, SubmissionOutcome)
                or (result.outcome == SubmissionOutcome.ACCEPTED and result.provider_reference != attempt.reference)
                or (result.outcome != SubmissionOutcome.ACCEPTED and result.provider_reference is not None)):
            raise CommunicationDenied("Invalid mock receipt")
        outcome = result.outcome
    except Exception:
        outcome = SubmissionOutcome.UNKNOWN
    now = timezone.now()
    _finish(attempt, outcome.value, now)
    if outcome == SubmissionOutcome.ACCEPTED:
        _state(message, "accepted", now)
    elif outcome == SubmissionOutcome.RETRYABLE_REJECTION:
        next_at = now+timedelta(seconds=60*2**(attempt.number-1))
        if attempt.number < MAX_ATTEMPTS and next_at < message.expires_at:
            _state(message, "queued", now, "retryable", next_at)
        else:
            _state(message, "failed", now, "retry_exhausted")
    elif outcome == SubmissionOutcome.PERMANENT_REJECTION:
        _state(message, "failed", now, "rejected")
    else:
        _state(message, "unknown", now, "ambiguous")


def process(message_id):
    identifier = reserve(message_id)
    if identifier:
        submit_reserved(identifier)


@transaction.atomic(durable=True)
def recover_attempt(attempt_id):
    """A stale reservation does not prove no delivery. Never retry it blindly."""
    _require()
    snapshot = CommunicationAttempt.objects.filter(pk=_id(attempt_id)).values("message_id").first()
    if not snapshot:
        return False
    message = CommunicationOutbox.objects.select_for_update().get(pk=snapshot["message_id"])
    row = CommunicationAttempt.objects.select_for_update().get(pk=attempt_id)
    now = timezone.now()
    if (message.state != "submitting" or row.outcome != "reserved" or message.attempts != row.number
            or row.reserved_at+LEASE > now):
        return False
    _finish(row, "unknown", now)
    _state(message, "unknown", now, "ambiguous")
    return True


def due_ids(limit=100):
    _require()
    if type(limit) is not int or not 1 <= limit <= 100:
        raise CommunicationDenied("Invalid batch limit")
    return list(CommunicationOutbox.objects.filter(state="queued", next_at__lte=timezone.now())
        .order_by("next_at", "pk").values_list("pk", flat=True)[:limit])


def stale_ids(limit=100):
    _require()
    if type(limit) is not int or not 1 <= limit <= 100:
        raise CommunicationDenied("Invalid batch limit")
    return list(CommunicationAttempt.objects.filter(outcome="reserved", reserved_at__lte=timezone.now()-LEASE)
        .order_by("reserved_at", "pk").values_list("pk", flat=True)[:limit])


@transaction.atomic
def apply_event(*, provider, event_key, attempt_id, provider_reference, state, signed_at, payload_digest):
    """Internal only after signed callback verification. Preserve late/no-op events."""
    _require()
    if (provider not in ("mock_meta", "mock_sms") or state not in ("accepted", "delivered", "read", "failed")
            or not aware(signed_at) or abs((timezone.now()-signed_at).total_seconds()) > 300
            or not isinstance(payload_digest, str) or not fullmatch(r"[0-9a-f]{64}", payload_digest)):
        raise CommunicationDenied("Invalid callback")
    event_key, attempt_id = map(_id, (event_key, attempt_id))
    snapshot = CommunicationAttempt.objects.filter(pk=attempt_id, provider=provider,
                                                   reference=provider_reference).values("message_id").first()
    if not snapshot:
        raise CommunicationDenied("Invalid callback")
    message = CommunicationOutbox.objects.select_for_update().get(pk=snapshot["message_id"])
    attempt = CommunicationAttempt.objects.select_for_update().get(pk=attempt_id)
    prior = CommunicationEvent.objects.filter(provider=provider, event_key=event_key).first()
    if prior:
        if prior.attempt_id != attempt_id or prior.state != state or prior.payload_digest != payload_digest:
            raise CommunicationDenied("Conflicting callback")
        return
    if attempt.outcome not in ("accepted", "unknown"):
        raise CommunicationDenied("Invalid callback outcome")
    allowed = {"unknown": {"accepted", "delivered", "read", "failed"},
               "accepted": {"delivered", "read", "failed"}, "delivered": {"read"}}
    applied = message.attempts == attempt.number and state in allowed.get(message.state, set())
    now = timezone.now()
    CommunicationEvent.objects.create(provider=provider, event_key=event_key, attempt=attempt,
                                      state=state, applied=applied, signed_at=signed_at, payload_digest=payload_digest, received_at=now)
    if applied:
        _state(message, state, now, "delivery_failed" if state == "failed" else "")
