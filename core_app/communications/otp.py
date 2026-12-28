"""Mock-only challenge engine. No external I/O, raw code persistence or public code retrieval."""
from dataclasses import dataclass
from datetime import timedelta
import json
import secrets
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from core_app.auth_security import _consume
from core_app.models import AuditEvent, PhoneIdentity, PhoneIdentityRequest, PhoneOTPChallenge, Profile
from core_app.services import record_audit
from .contracts import (Channel, ConsentDecision, ConsentEvidence, DeliveryIntent, Purpose,
                        SubmissionOutcome, TemplateApproval, TemplateVersion)
from .adapters import adapter_for
from .budget import reserve_daily_attempt
from .phone_crypto import fingerprint, normalize_phone, open_seal, validate_otp_key
from .phone_identity import (_apply_verified_request, _close, _key, _session, eligible, enabled, hmac_compare)

BACKEND = "core_app.communications.otp.PhoneOTPBackend"


def otp_enabled():
    return not settings.DEBUG and enabled() and validate_otp_key(settings.MD8_OTP_KEY, settings.MD8_PHONE_INDEX_KEY,
                                          settings.MD8_PHONE_ENCRYPTION_KEY)


class PhoneOTPBackend(BaseBackend):
    """Only the verified transaction may call login(..., backend=BACKEND).
    Recheck ordinary buyer eligibility on every subsequent session retrieval.
    """
    def get_user(self, user_id):
        if not otp_enabled():
            return None
        user = User.objects.select_related("profile").filter(pk=user_id).first()
        if user and eligible(user) and PhoneIdentity.objects.filter(
                user=user, revoked_at__isnull=True, method="MOCK_OTP").exists():
            return user
        return None


def _require():
    if not otp_enabled():
        raise PermissionDenied("Phone verification unavailable.")


def _audit(action, request=None):
    # No recipient, session key, IP, digest, code, provider response or existence signal.
    AuditEvent.objects.create(action="phone.otp." + action, target_type="PhoneOTP",
                              target_id=str(request.pk) if request else "", correlation_id=uuid4())


@sensitive_variables()
def _digest(challenge, request, code):
    binding = ":".join(str(value) for value in (challenge.pk, request.pk, request.purpose,
                    request.phone_key, request.session_key, request.generation,
                    challenge.channel, challenge.login_claim_id, challenge.login_generation, code))
    return fingerprint(binding, settings.MD8_OTP_KEY, "otp")


def _terminal(challenge, state, now):
    challenge.state, challenge.digest, challenge.closed_at = state, "", now
    challenge.save(update_fields=["state", "digest", "closed_at", "failures"])


@sensitive_variables("code")
def mock_submit(intent, code, now):
    """Synthetic transport accepts volatile credential in worker memory only.
    Tests can capture this boundary; no mailbox, HTTP echo, log or broker.
    """
    if len(code) != 6 or not code.isascii() or not code.isdecimal():
        raise ValueError("Invalid synthetic credential")
    channel = intent.template.channel
    return adapter_for(channel).submit(intent, now=now).outcome


def _rate(action, binding, phone_key, ip):
    # Database-backed across workers; no forwarded client-supplied identity.
    verify = action == "verify"
    return (_consume("otp-" + action, "ip", ip, 900, 50 if verify else 20)
            and _consume("otp-" + action, "session", binding, 900, 10 if verify else 5)
            and _consume("otp-" + action, "endpoint", phone_key, 900, 10 if verify else 5)
            and _consume("otp-" + action, "global", "all", 3600, 1500 if verify else 500))


def _find(request_id, session_id, user_id):
    return PhoneIdentityRequest.objects.filter(pk=request_id, session_key=_session(session_id),
        user_id=user_id, state="PENDING").first()


@sensitive_variables()
@transaction.atomic
def issue(*, request_id, session_id, user_id=None, ip="unknown", sms=False):
    return _issue(request_id=request_id, session_id=session_id, user_id=user_id, ip=ip, sms=sms)


@sensitive_variables()
@transaction.atomic
def register_market_fixture(trial):
    """Consume a fresh mock registration entirely in memory. No existing account login."""
    if not (getattr(settings, "MD14_UAT", False) and settings.DJANGO_ENV == "test"
            and settings.MD12_SYNTHETIC and settings.MD8_COMMUNICATION.mode == "mock"):
        raise PermissionDenied
    from testing_center.models import MarketTrial
    from .phone_identity import stage

    if not isinstance(trial, MarketTrial) or trial.buyer_id or not 0 < trial.pk < 1000000:
        raise PermissionDenied
    session_id = secrets.token_urlsafe(32)
    request_id = stage(session_id=session_id, phone=f"0200{trial.pk:06d}",
                       purpose="REGISTER", first_name="Test buyer")
    result = _issue(request_id=request_id, session_id=session_id, fixture=True)
    if not result or result.purpose != "REGISTER":
        raise PermissionDenied
    return result.user


@sensitive_variables()
def _issue(*, request_id, session_id, user_id=None, ip="unknown", sms=False, fixture=False):
    _require()
    snapshot = _find(request_id, session_id, user_id)
    if not snapshot:
        return False
    user = User.objects.select_for_update().filter(pk=user_id).first() if user_id else None
    profile = Profile.objects.select_for_update().filter(user=user).first() if user else None
    request = PhoneIdentityRequest.objects.select_for_update().filter(pk=snapshot.pk, state="PENDING").first()
    now = timezone.now()
    if not request or request.expires_at <= now or request.purpose == "RECOVER":
        return False
    if request.purpose in ("LINK", "CHANGE") and not (user and profile and eligible(user)
            and profile.session_generation == request.generation):
        return False
    if not _rate("issue", request.session_key, request.phone_key, ip):
        _audit("throttled", request)
        return False
    prior = request.otp_challenges.order_by("-sequence").first()
    failures = request.otp_challenges.aggregate(n=Sum("failures"))["n"] or 0
    if failures >= 5 or (prior and (prior.sequence >= 3 or prior.state in ("UNKNOWN", "CONSUMED")
            or now < prior.created_at + timedelta(seconds=60))):
        return False
    # Explicit fallback only after a definite rejection of WhatsApp. Once SMS
    # selected, retrying SMS requires its own known rejection/expiry cooldown.
    if sms:
        if not prior or not (prior.state == "FAILED" or
                              (prior.channel == "sms" and prior.outcome == "accepted")):
            return False
    elif prior and prior.channel == "sms":
        return False
    if prior and prior.state == "OPEN" and sms and prior.channel != "sms":
        return False
    expires = min(now + timedelta(minutes=5), request.expires_at)
    if expires <= now:
        return False
    # Reservation is durable and serialized on existing MD2 throttle table,
    # one UTC-day counter across processes, no paid calls.
    if not reserve_daily_attempt():
        _audit("budget_exhausted", request)
        return False
    claim, generation = None, None
    if request.purpose == "LOGIN":
        if prior:
            claim, generation = prior.login_claim, prior.login_generation
        else:
            claim = PhoneIdentity.objects.filter(phone_key=request.phone_key, revoked_at__isnull=True,
                                                method="MOCK_OTP").select_related("user__profile").first()
            if claim:
                generation = claim.user.profile.session_generation
    channel = Channel.SMS if sms else Channel.WHATSAPP
    identifier = uuid4()
    # New random credential per attempt; never persist the plaintext.
    for _ in range(8):
        code = f"{secrets.randbelow(1000000):06d}"
        code_tag = fingerprint(f"{request.pk}:{code}", settings.MD8_OTP_KEY, "otp-reuse")
        if not request.otp_challenges.filter(code_tag=code_tag).exists():
            break
    else:
        _audit("random_collision", request)
        return False
    intent = DeliveryIntent(identifier, request.pk,
        TemplateVersion(uuid4(), 1, channel, Purpose.AUTHENTICATION, "en", TemplateApproval.SYNTHETIC),
        ConsentEvidence(uuid4(), request.pk, channel, Purpose.AUTHENTICATION, ConsentDecision.OPT_IN, 1, now, expires),
        expires)
    try:
        outcome = mock_submit(intent, code, now)
        if not isinstance(outcome, SubmissionOutcome):
            outcome = SubmissionOutcome.UNKNOWN
    except Exception:
        outcome = SubmissionOutcome.UNKNOWN
    if prior and prior.state == "OPEN":
        _terminal(prior, "SUPERSEDED", now)
    state = ("OPEN" if outcome is SubmissionOutcome.ACCEPTED else
             "UNKNOWN" if outcome is SubmissionOutcome.UNKNOWN else "FAILED")
    challenge = PhoneOTPChallenge(id=identifier, request=request, sequence=prior.sequence+1 if prior else 1,
        channel=channel.value, outcome=outcome.value, state=state, created_at=now, expires_at=expires, code_tag=code_tag,
        login_claim=claim, login_generation=generation, closed_at=None if state == "OPEN" else now)
    challenge.digest = _digest(challenge, request, code) if state == "OPEN" else ""
    challenge.save(force_insert=True)
    _audit("issued", request)
    if fixture:
        if (not getattr(settings, "MD14_UAT", False) or settings.DJANGO_ENV != "test"
                or request.purpose != "REGISTER" or user_id is not None or state != "OPEN"):
            raise PermissionDenied
        return verify(request_id=request_id, session_id=session_id, code=code)
    return True


@dataclass(frozen=True)
class Verified:
    user: User
    purpose: str


@sensitive_variables()
@transaction.atomic
def verify(*, request_id, session_id, code, user_id=None, ip="unknown"):
    _require()
    snapshot = _find(request_id, session_id, user_id)
    if not snapshot:
        return None
    # Lock order matches B/MD2: account, profile, then enrollment, then challenge.
    previous = snapshot.otp_challenges.order_by("-sequence").first()
    account_id = user_id
    # Invalid guesses use the same request-only path for known/unknown phones.
    # Acquire the account lock only for a preliminarily matching OTP, then
    # repeat the proof check under the request/challenge lock.
    preliminary_match = (previous and previous.state == "OPEN" and isinstance(code, str)
                         and len(code) == 6 and code.isascii() and code.isdecimal()
                         and hmac_compare(_digest(previous, snapshot, code), previous.digest))
    if snapshot.purpose == "LOGIN" and preliminary_match and previous.login_claim_id:
        account_id = previous.login_claim.user_id
    user = User.objects.select_for_update().filter(pk=account_id).first() if account_id else None
    profile = Profile.objects.select_for_update().filter(user=user).first() if user else None
    request = PhoneIdentityRequest.objects.select_for_update().filter(pk=snapshot.pk, state="PENDING").first()
    now = timezone.now()
    if not request or request.expires_at <= now or request.purpose == "RECOVER":
        return None
    if not _rate("verify", request.session_key, request.phone_key, ip):
        _audit("throttled", request)
        return None
    challenge = request.otp_challenges.select_for_update().order_by("-sequence").first()
    if not challenge or challenge.state != "OPEN" or not previous or challenge.pk != previous.pk:
        return None
    if now < challenge.created_at:
        return None
    if challenge.expires_at <= now:
        _terminal(challenge, "EXPIRED", now)
        return None
    failures = request.otp_challenges.aggregate(n=Sum("failures"))["n"] or 0
    if (not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdecimal()
            or not hmac_compare(_digest(challenge, request, code), challenge.digest)):
        challenge.failures += 1
        if failures + 1 >= 5:
            _terminal(challenge, "LOCKED", now)
            _audit("locked", request)
        else:
            challenge.save(update_fields=["failures"])
            _audit("failed", request)
        return None
    if failures >= 5:
        return None
    # Correct code is single-use even if identity policy rejects activation.
    _terminal(challenge, "CONSUMED", now)
    try:
        with transaction.atomic():
            if request.purpose == "LOGIN":
                current = PhoneIdentity.objects.filter(pk=challenge.login_claim_id, user=user, method="MOCK_OTP",
                    phone_key=request.phone_key, revoked_at__isnull=True).exists()
                if not (user and profile and current and eligible(user)
                        and challenge.login_generation == profile.session_generation):
                    raise PermissionDenied
                _close(request, "COMPLETED", now)
            elif request.purpose in ("REGISTER", "LINK", "CHANGE"):
                if request.purpose != "REGISTER" and not (user and profile and eligible(user)
                        and request.generation == profile.session_generation):
                    raise PermissionDenied
                claim = _apply_verified_request(request, user, profile, now, method="MOCK_OTP")
                user = claim.user
            else:
                raise PermissionDenied
    except (PermissionDenied, IntegrityError, ValueError, KeyError):
        request.refresh_from_db()
        _close(request, "CANCELLED", now)
        _audit("policy_denied", request)
        return None
    _audit("verified", request)
    return Verified(user, request.purpose)
