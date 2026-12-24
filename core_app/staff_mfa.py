"""Authenticator credentials: encrypted TOTP, replay-safe counters and recovery."""
import base64
import hashlib
import hmac
import secrets
import time
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from core_app.auth_security import email_verified, revoke_sessions
from core_app.grants import grants_for
from core_app.models import Profile, StaffMFA
from core_app.services import record_audit

SESSION = "md2_staff_mfa"
STAFF_ROLES = ("ERRAND", "QA", "ADMIN_STAFF", "DJANGO_ADMIN", "PERSONNEL_REVIEWER", "STAFF_GOVERNOR")
MAX_AGE = 8 * 3600


def cipher():
    key = settings.STAFF_MFA_KEY
    if not key and settings.DJANGO_ENV != "production":
        key = base64.urlsafe_b64encode(hashlib.sha256(("md2.dev.mfa:" + settings.SECRET_KEY).encode()).digest())
    try:
        return Fernet(key)
    except (ValueError, TypeError):
        raise ValidationError("Authenticator service is not configured.")


def otp(secret, counter):
    digest = hmac.digest(base64.b32decode(secret), counter.to_bytes(8, "big"), "sha1")
    offset = digest[-1] & 15
    return f"{(int.from_bytes(digest[offset:offset+4], 'big') & 0x7fffffff) % 1000000:06d}"


def consume_totp(device, code):
    if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
        return False
    try:
        secret = cipher().decrypt(device.secret.encode()).decode()
    except (InvalidToken, ValidationError, ValueError):
        return False
    now = int(time.time()) // 30
    for counter in (now, now - 1, now + 1):
        if counter > device.last_counter and hmac.compare_digest(otp(secret, counter), code):
            device.last_counter = counter
            return True
    return False


def mfa_satisfied(user):
    if settings.DJANGO_ENV == "production" and not settings.STAFF_MFA_KEY:
        return False
    proof = getattr(user, "_staff_mfa", None)
    if not isinstance(proof, (list, tuple)) or len(proof) != 3:
        return False
    uid, generation, issued = proof
    if uid != user.pk or not isinstance(issued, int) or not 0 <= int(time.time()) - issued < MAX_AGE:
        return False
    encrypted = StaffMFA.objects.filter(user_id=uid, enabled_at__isnull=False,
        user__is_active=True, user__profile__session_generation=generation).exclude(secret="").values_list("secret", flat=True).first()
    # A missing, invalid or replaced key must invalidate existing privileged
    # proofs too, not merely prevent the next authenticator enrollment.
    return usable_factor(encrypted)


def usable_factor(encrypted):
    if not encrypted:
        return False
    try:
        raw = cipher().decrypt(encrypted.encode())
        return len(base64.b32decode(raw)) == 20
    except (InvalidToken, ValidationError, ValueError, TypeError):
        return False


def approved_staff(user, role):
    rows = grants_for(user, role)
    if mfa_satisfied(user):
        return rows
    # Legacy fixtures only: no approved scope, production, or new scoped operations bypass.
    if settings.DJANGO_ENV != "production" and role != "ERRAND":
        return rows.filter(source="DEVELOPMENT", scope__in=("LEGACY_OPS", "LEGACY_REGION", "TECHNICAL", "MARKET")).exclude(
            role="ADMIN_STAFF", scope="MARKET").exclude(role="ERRAND")
    return rows.none()


def staff_gate(user, role):
    return approved_staff(user, role).exists()


def eligible(user):
    return grants_for(user).filter(role__in=STAFF_ROLES).exists()


def _locked(user_id, password):
    user = User.objects.select_for_update().get(pk=user_id, is_active=True)
    profile = Profile.objects.select_for_update().get(user=user)
    if not eligible(user) or not email_verified(user, profile) or not isinstance(password, str) or len(password)>4096 or not user.check_password(password):
        raise ValidationError("Current credentials or staff eligibility could not be verified.")
    device, _ = StaffMFA.objects.select_for_update().get_or_create(user=user)
    return user, profile, device


@transaction.atomic
def enroll(user_id, password):
    user, profile, device = _locked(user_id, password)
    if device.enabled_at:
        raise ValidationError("Authenticator already enrolled; use recovery if lost.")
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    device.secret = cipher().encrypt(secret.encode()).decode()
    device.pending_until = timezone.now() + timedelta(minutes=10)
    device.last_counter = -1
    device.save(update_fields=["secret", "pending_until", "last_counter"])
    return secret


def _proof(user, profile):
    return [user.pk, profile.session_generation, int(time.time())]


@transaction.atomic
def confirm(user_id, password, code):
    user, profile, device = _locked(user_id, password)
    if device.enabled_at or not device.pending_until or device.pending_until <= timezone.now() or not consume_totp(device, code):
        raise ValidationError("Enrollment expired or code invalid.")
    codes = [secrets.token_urlsafe(20) for _ in range(8)]
    device.recovery_digests = [hashlib.sha256(code.encode()).hexdigest() for code in codes]
    device.enabled_at, device.pending_until = timezone.now(), None
    device.save()
    revoke_sessions(user)
    profile.refresh_from_db()
    record_audit(user, "staff.mfa.enrolled", device)
    return _proof(user, profile), codes


@transaction.atomic
def verify(user_id, password, code):
    user, profile, device = _locked(user_id, password)
    if not device.enabled_at or not consume_totp(device, code):
        raise ValidationError("Authenticator code invalid.")
    device.save(update_fields=["last_counter"])
    record_audit(user, "staff.mfa.verified", device)
    return _proof(user, profile)


@transaction.atomic
def recover(user_id, password, code):
    user, profile, device = _locked(user_id, password)
    digest = hashlib.sha256(code.encode()).hexdigest() if isinstance(code, str) and len(code) <= 128 else ""
    if not device.enabled_at or not any(hmac.compare_digest(digest, item) for item in device.recovery_digests):
        raise ValidationError("Recovery code invalid.")
    device.secret, device.enabled_at, device.pending_until = "", None, None
    device.last_counter, device.recovery_digests = -1, []
    device.save()
    revoke_sessions(user)
    record_audit(user, "staff.mfa.recovered", device)
