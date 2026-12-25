"""Role grants and workspace context. Grant issuance is restricted to trusted provisioning and personnel approval services."""
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core_app.models import RoleGrant

WORKSPACE_SESSION_KEY = "md2_workspace_role"
WORKSPACE_ROLES = ("BUYER", "SELLER", "QA", "ERRAND", "DRIVER", "ADMIN_STAFF", "SUPER_USER")
DEFAULT_PRIORITY = ("SELLER", "QA", "ERRAND", "DRIVER", "ADMIN_STAFF", "SUPER_USER", "BUYER")
ROLE_SCOPE = {"BUYER": "SELF", "SELLER": "OWNED", "DRIVER": "ASSIGNED",
              "ADMIN_STAFF": "LEGACY_OPS", "SUPER_USER": "PREVIEW", "DJANGO_ADMIN": "TECHNICAL"}


def live_grants():
    rows = RoleGrant.objects.filter(status="ACTIVE", user__is_active=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
    # Synthetic development assignments must not become real permissions merely
    # because someone points a production-configured process at a demo database.
    if settings.DJANGO_ENV == "production":
        return rows.exclude(source="DEVELOPMENT").exclude(scope__in=("LEGACY_OPS", "LEGACY_REGION")).exclude(
            Q(role__in=("DJANGO_ADMIN", "STAFF_GOVERNOR", "PERSONNEL_REVIEWER"), source="MIGRATED"))
    return rows


def grants_for(user, role=None):
    if not user.is_authenticated or not user.is_active or not user.pk:
        return RoleGrant.objects.none()
    rows = live_grants().filter(user_id=user.pk)
    return rows.filter(role=role) if role else rows


def workspace_roles(user):
    return set(grants_for(user).filter(role__in=WORKSPACE_ROLES).values_list("role", flat=True))


def select_role(user, roles):
    selected = getattr(user, "_workspace_context", None)
    if selected in roles:
        return selected
    return next((role for role in DEFAULT_PRIORITY if role in roles), None)


def actor_role(user):
    return select_role(user, workspace_roles(user))


def shopper_grants(user):
    return grants_for(user, "BUYER").filter(scope="SELF")


def lock_actor(user):
    """Serialize actor-side privileged mutations against the trusted grant lifecycle."""
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied("Action not permitted")
    if not User.objects.select_for_update().filter(pk=user.pk, is_active=True).exists():
        raise PermissionDenied("Action not permitted")


@transaction.atomic
def change_grant(grant_id, status, *, actor=None, development=False):
    """Trusted operator/service only. Revocation terminal; never expose as public API."""
    if not development or settings.DJANGO_ENV not in ("development", "test"):
        # Personnel approval and production operator authorization belong to D/E.
        raise PermissionDenied("Grant lifecycle requires approved operator workflow")
    if status not in ("ACTIVE", "SUSPENDED", "REVOKED"):
        raise ValidationError("Invalid grant state")
    user_id = RoleGrant.objects.values_list("user_id", flat=True).get(pk=grant_id)
    User.objects.select_for_update().get(pk=user_id)
    grant = RoleGrant.objects.select_for_update().get(pk=grant_id)
    if grant.source == "APPROVED":
        raise PermissionDenied("Approved grants require governed lifecycle")
    if grant.status == status:
        return grant
    if grant.status == "REVOKED":
        raise ValidationError("Revoked grants cannot be reactivated")
    if status == "ACTIVE" and grant.expires_at and grant.expires_at <= timezone.now():
        raise ValidationError("Expired grants cannot be activated")
    grant.status = status
    grant.revoked_at = timezone.now() if status == "REVOKED" else None
    grant.save(update_fields=["status", "revoked_at"])
    from core_app.services import record_audit
    record_audit(actor, "identity.grant." + status.lower(), grant, reason="development operator")
    return grant


def create_buyer_grant(user):
    """Called only for newly created accounts; never a repair/resurrection fallback."""
    return RoleGrant.objects.create(user=user, role="BUYER", scope="SELF", source="SELF_SERVICE")


@transaction.atomic
def provision_development_grant(user, role, *, market=None, region="", audit=True):
    """Explicit local/demo/test provisioning; never called from a public view."""
    if settings.DJANGO_ENV not in ("development", "test"):
        raise PermissionDenied("Development provisioning is disabled")
    if role == "STAFF_GOVERNOR" or role not in dict(RoleGrant.ROLE_CHOICES):
        raise ValidationError("Unknown role")
    scope = ("MARKET" if market else "LEGACY_REGION") if role in ("QA", "PERSONNEL_REVIEWER", "ERRAND") else ROLE_SCOPE[role]
    if role == "QA" and not market and not region.strip():
        raise ValidationError("QA requires a market or explicit legacy region")
    if role in ("PERSONNEL_REVIEWER", "ERRAND") and (not market or region):
        raise ValidationError("Reviewer requires an explicit market")
    if role not in ("QA", "PERSONNEL_REVIEWER", "ERRAND") and (market or region):
        raise ValidationError("Scope does not apply to this role")
    if market and region:
        raise ValidationError("Choose one QA scope")
    User.objects.select_for_update().get(pk=user.pk)
    grant, created = RoleGrant.objects.get_or_create(user=user, role=role, scope=scope,
        market=market, revoked_at__isnull=True,
        defaults={"source": "DEVELOPMENT", "region": region.strip()})
    if grant.status != "ACTIVE" or (grant.expires_at and grant.expires_at <= timezone.now()):
        raise ValidationError("Existing grant is not active; review its lifecycle")
    if grant.region != region.strip():
        raise ValidationError("Existing region differs")
    if audit and created:
        from core_app.services import record_audit
        record_audit(None, "identity.grant.provisioned", grant, reason="development operator")
    return grant
