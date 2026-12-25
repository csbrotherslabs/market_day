"""Staged enrollment: no live OTP, provider sends, or public claim activation in B."""
import json
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from core_app.auth_security import revoke_sessions
from core_app.grants import grants_for
from core_app.identity import identity_conflict, MAX_PASSWORD
from core_app.models import PhoneIdentity, PhoneIdentityRequest, Profile, RoleGrant
from core_app.services import record_audit
from .phone_crypto import fingerprint, normalize_phone, open_seal, seal, validate_keys

SESSION_REQUEST = "md8_phone_request"


def enabled():
    return (settings.DJANGO_ENV in ("development", "test") and settings.MD8_COMMUNICATION.mode == "mock"
            and validate_keys(settings.MD8_PHONE_INDEX_KEY, settings.MD8_PHONE_ENCRYPTION_KEY))


def _require_enabled():
    if not enabled():
        raise PermissionDenied("Phone enrollment is unavailable.")


def _key(value, purpose="phone"):
    return fingerprint(value, settings.MD8_PHONE_INDEX_KEY, purpose)


def eligible(user):
    # Deliberately conservative: no elevated or suspended/historical privileged account
    # uses this ordinary-account workflow until separately qualified.
    return (user.is_active and not user.is_staff and not user.is_superuser
            and grants_for(user, "BUYER").exists()
            and not RoleGrant.objects.filter(user=user).exclude(role="BUYER").exists())


def _session(session_id):
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise PermissionDenied("Phone enrollment is unavailable.")
    return _key(session_id, "session")


@sensitive_variables("phone", "password", "payload", "email")
@transaction.atomic
def stage(*, session_id, phone, purpose, user_id=None, password="", first_name="", last_name="", email=""):
    _require_enabled()
    phone = normalize_phone(phone)
    binding = _session(session_id)
    user = profile = current = None
    if purpose in ("LINK", "CHANGE"):
        user = User.objects.select_for_update().get(pk=user_id)
        profile = Profile.objects.select_for_update().get(user=user)
        if not eligible(user) or not 0 < len(password) <= MAX_PASSWORD or not user.check_password(password):
            raise PermissionDenied("Phone enrollment is unavailable.")
        current = PhoneIdentity.objects.select_for_update().filter(user=user, revoked_at__isnull=True).first()
        if (purpose == "LINK") != (current is None):
            raise PermissionDenied("Phone enrollment is unavailable.")
    elif purpose not in ("REGISTER", "RECOVER", "LOGIN") or user_id is not None:
        raise PermissionDenied("Phone enrollment is unavailable.")
    if purpose == "LOGIN":
        from .otp import otp_enabled
        if not otp_enabled():
            raise PermissionDenied("Phone enrollment is unavailable.")
    # Do not look up existing claims or email here: a pending request reveals no ownership.
    payload = {"phone": phone}
    if purpose == "REGISTER":
        from django.core.validators import validate_email
        if not first_name.strip() or len(first_name) > 150 or len(last_name) > 150 or len(email) > 254:
            raise ValidationError("Check registration details.")
        if email:
            validate_email(email)
        payload.update(first_name=first_name.strip(), last_name=last_name.strip(), email=email.strip().lower())
    now = timezone.now()
    prior = PhoneIdentityRequest.objects.filter(session_key=binding, state="PENDING", user=user)
    for request in prior.select_for_update():
        _close(request, "CANCELLED", now)
    request = PhoneIdentityRequest.objects.create(
        user=user, generation=profile.session_generation if profile else None,
        expected_claim=current, purpose=purpose, phone_key=_key(phone), session_key=binding,
        payload=seal(json.dumps(payload), settings.MD8_PHONE_ENCRYPTION_KEY), expires_at=now+timedelta(minutes=15),
    )
    record_audit(user, "phone.request.staged", request, reason=purpose)
    return request.pk


def _close(request, state, now):
    if state == "CANCELLED":
        from core_app.models import PhoneOTPChallenge
        PhoneOTPChallenge.objects.filter(request=request, state="OPEN").update(
            state="SUPERSEDED", digest="", closed_at=now)
    request.state, request.closed_at, request.payload = state, now, ""
    request.save(update_fields=["state", "closed_at", "payload"])


@transaction.atomic
def cancel(*, request_id, session_id, user_id=None):
    _require_enabled()
    if user_id is not None:
        User.objects.select_for_update().get(pk=user_id)
    request = PhoneIdentityRequest.objects.select_for_update().filter(
        pk=request_id, session_key=_session(session_id), user_id=user_id, state="PENDING").first()
    if request:
        _close(request, "CANCELLED", timezone.now())
        record_audit(request.user, "phone.request.cancelled", request)


@sensitive_variables("data", "phone")
@transaction.atomic
def complete_synthetic_for_test(*, request_id, session_id, user_id=None):
    """Test-only seam for the future C consumed-proof transaction. Never a view/task.
    C must replace this with actual locked OTP proof consumption, not call it.
    """
    if settings.DJANGO_ENV != "test":
        raise PermissionDenied("Synthetic activation is unavailable.")
    _require_enabled()
    # Lock current account first, in the same order as stage and MD2.
    user = User.objects.select_for_update().get(pk=user_id) if user_id else None
    profile = Profile.objects.select_for_update().get(user=user) if user else None
    try:
        request = PhoneIdentityRequest.objects.select_for_update().get(
            pk=request_id, session_key=_session(session_id), user_id=user_id, state="PENDING")
        now = timezone.now()
        if request.expires_at <= now:
            raise PermissionDenied("Phone enrollment is unavailable.")
        if request.purpose == "RECOVER":
            raise PermissionDenied("Independent recovery review required.")
        if user and (not eligible(user) or request.generation != profile.session_generation):
            raise PermissionDenied("Phone enrollment is unavailable.")
        return _apply_verified_request(request, user, profile, now, method="SYNTHETIC")
    except (PhoneIdentityRequest.DoesNotExist, IntegrityError, ValueError, KeyError):
        raise PermissionDenied("Phone enrollment is unavailable.") from None


@sensitive_variables("data", "phone")
def _apply_verified_request(request, user, profile, now, *, method):
    """Internal only: caller owns account/request locks and independently consumed proof."""
    if method == "MOCK_OTP":
        from core_app.models import PhoneOTPChallenge
        if not PhoneOTPChallenge.objects.filter(request=request, state="CONSUMED", closed_at=now).exists():
            raise PermissionDenied("Phone enrollment is unavailable.")
    elif method != "SYNTHETIC" or settings.DJANGO_ENV != "test":
        raise PermissionDenied("Phone enrollment is unavailable.")
    data = json.loads(open_seal(request.payload, settings.MD8_PHONE_ENCRYPTION_KEY))
    phone = normalize_phone(data["phone"])
    if not hmac_compare(_key(phone), request.phone_key):
        raise PermissionDenied("Phone enrollment is unavailable.")
    if PhoneIdentity.objects.filter(phone_key=request.phone_key).exists():
        raise PermissionDenied("Phone enrollment is unavailable.")
    current = None
    if user:
        current = PhoneIdentity.objects.select_for_update().filter(user=user, revoked_at__isnull=True).first()
        if request.expected_claim_id != (current.pk if current else None):
            raise PermissionDenied("Phone enrollment is unavailable.")
    else:
        if request.purpose != "REGISTER" or identity_conflict(data["email"]):
            raise PermissionDenied("Phone enrollment is unavailable.")
        user = User.objects.create_user(username="md8_" + uuid4().hex, email=data["email"],
            first_name=data["first_name"], last_name=data["last_name"], password=None)
    revision = (PhoneIdentity.objects.filter(user=user).order_by("-revision").values_list("revision", flat=True).first() or 0) + 1
    if current:
        current.revoked_at = now
        current.save(update_fields=["revoked_at"])
    _close(request, "COMPLETED", now)
    claim = PhoneIdentity.objects.create(user=user, phone_key=request.phone_key, request=request,
        encrypted_phone=seal(phone, settings.MD8_PHONE_ENCRYPTION_KEY), method=method,
        revision=revision, verified_at=now)
    if profile:
        revoke_sessions(user)
    record_audit(user, "phone.claim.synthetic" if method == "SYNTHETIC" else "phone.claim.mock_otp", claim, reason=request.purpose)
    return claim

def hmac_compare(left, right):
    from hmac import compare_digest
    return compare_digest(left, right)


def masked(claim):
    phone = normalize_phone(open_seal(claim.encrypted_phone, settings.MD8_PHONE_ENCRYPTION_KEY))
    if not hmac_compare(_key(phone), claim.phone_key):
        raise ValueError("Phone evidence unavailable")
    return "+233 ••• ••• " + phone[-3:]
