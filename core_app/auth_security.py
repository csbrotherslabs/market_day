"""MD2.B identity security services. No raw credentials in audit or throttle keys."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone as utc
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.db import transaction, IntegrityError
from django.db.models import F
from django.urls import reverse
from django.http.request import validate_host
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from core_app.models import AuthThrottle, EmailChallenge, Profile, AuditEvent
from uuid import uuid4
from core_app.identity import identity_conflict
from core_app.services import record_audit

SESSION_KEY = "md2_auth_generation"
LIMITS = {
    "staff-mfa": (300, 60, 8),
    "phone-stage": (900, 20, 5),
    "login": (300, 60, 10), "register": (900, 30, 15),
    "reset": (900, 30, 5), "verify": (3600, 30, 5),
    "email-change": (3600, 30, 5), "confirm": (900, 60, 10),
    "revoke": (900, 30, 5),
}


def email_verified(user, profile=None):
    profile = profile or getattr(user, "profile", None)
    return bool(profile and profile.email_verified_at and user.email
                and profile.verified_email == user.email)


def _consume(action, scope, value, seconds, limit):
    key = salted_hmac("marketday.auth.throttle", f"{action}:{scope}:{value}", algorithm="sha256").hexdigest()
    now = timezone.now()
    window = datetime.fromtimestamp(int(now.timestamp()) // seconds * seconds, tz=utc.utc)
    with transaction.atomic():
        row, _ = AuthThrottle.objects.select_for_update().get_or_create(key=key, defaults={"window": window})
        if row.window < window:
            row.window, row.count = window, 0
        if row.count >= limit:
            return False
        row.count += 1
        row.save(update_fields=["window", "count"])
    return True


def allowed(request, action, identity):
    seconds, ip_limit, identity_limit = LIMITS[action]
    # Never trust arbitrary X-Forwarded-For. Require approved ingress configuration later.
    if request is not None and not _consume(action, "ip", request.META.get("REMOTE_ADDR", "unknown"), seconds, ip_limit):
        return False
    return _consume(action, "identity", str(identity).strip().lower()[:254], seconds, identity_limit)


def public_origin(request):
    if settings.DJANGO_ENV != "production":
        return request.build_absolute_uri("/").rstrip("/")
    origin = settings.ACCOUNT_PUBLIC_ORIGIN
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment or not validate_host(parsed.hostname, settings.ALLOWED_HOSTS):
        raise ValueError("Configure a trusted HTTPS account public origin")
    return origin.rstrip("/")


def _send(subject, body, target):
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [target], fail_silently=False)
    except Exception:
        # Never log provider exceptions containing addresses or token-bearing bodies.
        AuditEvent.objects.create(action="auth.mail.delivery_failed", target_type="Authentication", target_id="", correlation_id=uuid4())
        return False
    return True


def issue_challenge(user, profile, target, purpose, origin):
    """Caller holds user/profile row locks; only a random digest is stored."""
    if purpose not in ("verify", "change") or not target:
        raise ValueError("Invalid challenge")
    now = timezone.now()
    EmailChallenge.objects.filter(user=user, purpose=purpose, consumed_at__isnull=True).update(consumed_at=now)
    raw = secrets.token_urlsafe(32)
    EmailChallenge.objects.create(user=user, purpose=purpose, target_email=target,
        digest=hashlib.sha256(raw.encode()).hexdigest(), generation=profile.session_generation,
        expires_at=now + timedelta(hours=1))
    link = origin + reverse("email_challenge_link", args=[raw])
    record_audit(user, f"auth.email.{purpose}.requested", user)
    transaction.on_commit(lambda: _send("Confirm your Market Day email", f"Open this link and confirm within one hour:\n{link}", target))
    if purpose == "change" and email_verified(user, profile):
        old = user.email
        transaction.on_commit(lambda: _send("Market Day email change requested",
            "A change to your account email was requested. If this was not you, sign in and secure your account.", old))


def consume_challenge(user_id, raw):
    if not raw or len(raw) != 43 or not raw.isascii():
        return False
    digest = hashlib.sha256(raw.encode()).hexdigest()
    try:
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=user_id, is_active=True)
            profile = Profile.objects.select_for_update().get(user=user)
            challenge = EmailChallenge.objects.select_for_update().filter(user=user, digest=digest,
                consumed_at__isnull=True, expires_at__gt=timezone.now(), generation=profile.session_generation).first()
            if not challenge:
                return False
            if challenge.purpose == "verify":
                if challenge.target_email != user.email:
                    return False
            elif challenge.purpose == "change":
                if identity_conflict(challenge.target_email, user_id=user.pk):
                    return False
                user.email = challenge.target_email
                user.save(update_fields=["email"])
                # Database trigger advances generation and clears prior verification.
                profile.refresh_from_db()
            else:
                return False
            profile.verified_email = user.email
            profile.email_verified_at = timezone.now()
            profile.save(update_fields=["verified_email", "email_verified_at"])
            EmailChallenge.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=timezone.now())
            record_audit(user, f"auth.email.{challenge.purpose}.confirmed", user)
            return True
    except (User.DoesNotExist, Profile.DoesNotExist, IntegrityError):
        return False


class VerifiedResetTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        profile = user.profile
        return super()._make_hash_value(user, timestamp) + str(profile.session_generation) + str(profile.email_verified_at)

    def check_token(self, user, token):
        return bool(user and user.is_active and email_verified(user) and super().check_token(user, token))


reset_token_generator = VerifiedResetTokenGenerator()


def revoke_sessions(user):
    Profile.objects.filter(user=user).update(session_generation=F("session_generation") + 1)
    EmailChallenge.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=timezone.now())
    record_audit(user, "auth.sessions.revoked", user)
