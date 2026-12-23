"""MD2.D controlled onboarding; reviewer permissions are local-only until MD2.E."""
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core_app.auth_security import email_verified
from core_app.grants import grants_for
from core_app.models import (Market, PersonnelApplication as Application, Profile,
                             RoleGrant, SellerProfile, DriverProfile, QAProfile)
from core_app.services import record_audit

COMMERCIAL = ("SELLER", "DRIVER")
INVITED = ("QA", "ADMIN_STAFF")
PENDING = ("INVITED", "SUBMITTED")


def reviewer_markets(user):
    if settings.DJANGO_ENV not in ("development", "test"):
        return Market.objects.none()
    return Market.objects.filter(pk__in=grants_for(user, "PERSONNEL_REVIEWER")
                                 .filter(scope="MARKET", source="DEVELOPMENT").values("market_id"))


def _lock(*ids):
    return {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by("pk")}


def _reviewer(actor, market_id):
    if not reviewer_markets(actor).filter(pk=market_id).exists():
        raise PermissionDenied("Personnel review not permitted")


def _verified(user):
    if not user or not user.is_active or not grants_for(user, "BUYER").filter(scope="SELF").exists():
        raise PermissionDenied("An active buyer account is required")
    profile = Profile.objects.select_for_update().get(user=user)
    if not email_verified(user, profile):
        raise ValidationError("Verify the current account email first.")
    return profile.email_verified_at


def _existing(user, role, market):
    grants = RoleGrant.objects.filter(user=user, role=role, revoked_at__isnull=True)
    if role == "QA":
        grants = grants.filter(market=market) | grants.filter(scope="LEGACY_REGION")
    return grants.exists() or (role == "ADMIN_STAFF" and Application.objects.filter(
        user=user, role=role, market=market, status="APPROVED").exists())


def _create(user, role, market, verification, inviter=None):
    pending = Application.objects.filter(user=user, role=role, status__in=PENDING)
    if role in INVITED:
        pending = pending.filter(market=market)
    if pending.exists() or _existing(user, role, market):
        raise ValidationError("An application or existing grant already requires review.")
    app = Application.objects.create(user=user, role=role, market=market,
        verification_at=verification, invited_by=inviter, status="INVITED" if inviter else "SUBMITTED")
    record_audit(inviter or user, "personnel.invited" if inviter else "personnel.submitted", app)
    return app


@transaction.atomic
def submit(actor, role, market_id):
    if role not in COMMERCIAL:
        raise PermissionDenied("Invitation required")
    user = _lock(actor.pk).get(actor.pk)
    verification = _verified(user)
    market = Market.objects.filter(pk=market_id, active=True).first()
    if not market:
        raise ValidationError("Select an active market.")
    return _create(user, role, market, verification)


@transaction.atomic
def invite(actor, user_id, role, market_id):
    if role not in INVITED or actor.pk == user_id:
        raise PermissionDenied("Invitation not permitted")
    users = _lock(actor.pk, user_id)
    _reviewer(users[actor.pk], market_id)
    user = users.get(user_id)
    # Use a generic failure for unknown/ineligible IDs.
    if not user:
        raise ValidationError("Candidate not eligible.")
    verification = _verified(user)
    market = Market.objects.filter(pk=market_id, active=True).first()
    if not market:
        raise ValidationError("Select an active market.")
    return _create(user, role, market, verification, users[actor.pk])


def _application_locked(actor, app_id, owner=False):
    row = Application.objects.filter(pk=app_id).values("user_id", "market_id").first()
    if not row or (owner and row["user_id"] != actor.pk):
        raise PermissionDenied("Application not accessible")
    users = _lock(actor.pk, row["user_id"])
    actor = users[actor.pk]
    if not actor.is_active:
        raise PermissionDenied("Account inactive")
    if not owner:
        _reviewer(actor, row["market_id"])
        if actor.pk == row["user_id"]:
            raise PermissionDenied("Self-review is not permitted")
    return actor, users[row["user_id"]], Application.objects.select_for_update().get(pk=app_id)


@transaction.atomic
def candidate_action(actor, app_id, action):
    actor, user, app = _application_locked(actor, app_id, owner=True)
    if action == "accept" and app.status == "INVITED":
        if _verified(user) != app.verification_at or not app.market.active:
            raise ValidationError("Identity or market changed; request a new invitation.")
        app.status = "SUBMITTED"
    elif action == "withdraw" and app.status in PENDING:
        app.status = "WITHDRAWN"
    else:
        raise ValidationError("This application is no longer awaiting that action.")
    app.save(update_fields=["status", "updated_at"])
    record_audit(actor, "personnel." + action, app)
    return app


@transaction.atomic
def review(actor, app_id, action, reason):
    actor, user, app = _application_locked(actor, app_id)
    if app.status != "SUBMITTED" or actor.pk == app.invited_by_id:
        raise PermissionDenied("Independent review of a submitted application is required")
    if action == "approve" and reason == "CHECKS_PASSED":
        if _verified(user) != app.verification_at or not app.market.active:
            raise ValidationError("Identity or market changed; start a new application.")
        if _existing(user, app.role, app.market):
            raise ValidationError("Existing grant requires separate review.")
        if app.role != "ADMIN_STAFF":
            model = {"SELLER": SellerProfile, "DRIVER": DriverProfile, "QA": QAProfile}[app.role]
            defaults = {"market": app.market} if app.role == "SELLER" else {"region": app.market.region}
            if app.role == "DRIVER":
                defaults["available"] = False
            profile, _ = model.objects.get_or_create(user=user, defaults=defaults)
            if not profile.active:
                raise ValidationError("Existing inactive personnel profile requires separate review.")
            scope = {"SELLER": "OWNED", "DRIVER": "ASSIGNED", "QA": "MARKET"}[app.role]
            app.grant = RoleGrant.objects.create(user=user, role=app.role, scope=scope,
                market=app.market if scope == "MARKET" else None, source="DEVELOPMENT")
            record_audit(actor, "personnel.grant.issued", app.grant, reason=reason)
        app.status = "APPROVED"
    elif action == "reject" and reason in ("INELIGIBLE", "POLICY", "SAFETY"):
        app.status = "REJECTED"
    else:
        raise ValidationError("Select a valid decision and reason.")
    app.reviewed_by, app.reviewed_at, app.reason = actor, timezone.now(), reason
    app.save(update_fields=["status", "reviewed_by", "reviewed_at", "reason", "grant", "updated_at"])
    record_audit(actor, "personnel." + action, app, reason=reason)
    return app


@transaction.atomic
def lifecycle(actor, app_id, action, reason):
    actor, user, app = _application_locked(actor, app_id)
    if app.status != "APPROVED" or not app.grant_id:
        raise ValidationError("No activated grant on this application.")
    grant = RoleGrant.objects.select_for_update().get(pk=app.grant_id)
    if grant.user_id != user.pk or grant.role != app.role or grant.source != "DEVELOPMENT":
        raise PermissionDenied("Grant is not managed by this workflow")
    if grant.role == "QA" and grant.market_id != app.market_id:
        raise PermissionDenied("Grant market mismatch")
    if action == "suspend" and grant.status == "ACTIVE" and reason in ("POLICY", "SAFETY", "REQUESTED"):
        grant.status = "SUSPENDED"
    elif action == "reactivate" and grant.status == "SUSPENDED" and reason == "RESOLVED":
        if (_verified(user) != app.verification_at or not app.market.active or
                (grant.expires_at and grant.expires_at <= timezone.now())):
            raise ValidationError("Identity, scope or expiry requires a new review.")
        model = {"SELLER": SellerProfile, "DRIVER": DriverProfile, "QA": QAProfile}[app.role]
        if not model.objects.filter(user=user, active=True).exists():
            raise ValidationError("Personnel profile is inactive.")
        grant.status = "ACTIVE"
    elif action == "revoke" and grant.status in ("ACTIVE", "SUSPENDED") and reason in ("POLICY", "SAFETY", "REQUESTED"):
        grant.status, grant.revoked_at = "REVOKED", timezone.now()
    else:
        raise ValidationError("Invalid lifecycle transition or reason.")
    grant.save(update_fields=["status", "revoked_at"])
    record_audit(actor, "personnel.grant." + action, grant, reason=reason)
    return grant
