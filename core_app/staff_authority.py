"""Two-governor privilege changes. Host bootstrap is the only initial trust boundary."""
from datetime import timedelta
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from core_app.auth_security import email_verified, revoke_sessions
from core_app.grants import grants_for
from core_app.models import (RoleGrant, Market, Country, OperationalCapability, StaffAuthorityChange,
                             PersonnelApplication, StaffMFA, Profile)
from core_app.operations_policy import GLOBAL_CODES, LOCAL_CODES, PROCUREMENT_CODES, QA_CODES, LOCATION_CODES, FINANCE_CODES, PRICE_CODES
from core_app.staff_mfa import mfa_satisfied
from core_app.services import record_audit


def _lock(*ids):
    return {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by("pk")}


def _governor(actor, locked):
    locked._staff_mfa = getattr(actor, "_staff_mfa", None)
    if not mfa_satisfied(locked) or not grants_for(locked, "STAFF_GOVERNOR").filter(source="APPROVED", scope="GLOBAL").exists():
        raise PermissionDenied("Verified governor required")


def _eligible(user):
    if not user or not user.is_active or not email_verified(user):
        raise ValidationError("Active verified account required")


@transaction.atomic
def bootstrap(first, second):
    # Serialize bootstrap even for disjoint candidate IDs using a single persistent
    # database row (first Country in seeded reference table).
    if not Country.objects.select_for_update().order_by("pk").first():
        raise ValidationError("Country reference data required")
    if first == second or RoleGrant.objects.filter(role="STAFF_GOVERNOR").exists():
        raise ValidationError("Initial governor bootstrap already completed or invalid")
    users = _lock(first, second)
    for pk in (first, second):
        _eligible(users.get(pk))
        grant = RoleGrant.objects.create(user=users[pk], role="STAFF_GOVERNOR", scope="GLOBAL", source="APPROVED")
        record_audit(None, "staff.governor.bootstrapped", grant, reason="trusted host bootstrap")


def _validate(user, proposal):
    action = proposal.get("action")
    if action not in ("suspend", "revoke", "reset_mfa"):
        _eligible(user)
    elif not user:
        raise ValidationError("Account unavailable")
    if action == "issue":
        role, scope = proposal.get("role"), proposal.get("scope")
        market, country = proposal.get("market"), proposal.get("country")
        codes = proposal.get("codes", [])
        if not isinstance(codes, list) or len(codes) != len(set(codes)):
            raise ValidationError("Invalid permission list")
        if role == "ADMIN_STAFF":
            allowed = LOCAL_CODES if scope in ("MARKET", "COUNTRY") else GLOBAL_CODES if scope == "GLOBAL" else set()
            if scope != "MARKET":
                allowed = allowed - PROCUREMENT_CODES - QA_CODES - LOCATION_CODES - FINANCE_CODES - PRICE_CODES
            if set(codes).intersection(PROCUREMENT_CODES - {"PROCUREMENT_READ"}) and "PROCUREMENT_READ" not in codes:
                raise ValidationError("Procurement actions require procurement read")
            if set(codes).intersection(QA_CODES - {"QA_READ"}) and "QA_READ" not in codes:
                raise ValidationError("QA actions require QA read")
            if "LOCATION_MANAGE" in codes and "MARKET_READ" not in codes:
                raise ValidationError("Location management requires market read")
            if len(set(codes) & PRICE_CODES) > 1:
                raise ValidationError("Separate market intelligence duties")
            finance_actions = set(codes).intersection(FINANCE_CODES - {"FINANCE_READ"})
            if finance_actions and ("FINANCE_READ" not in codes or len(finance_actions) != 1):
                raise ValidationError("Financial duties require read and one independent action")
            if not codes or not set(codes) <= allowed:
                raise ValidationError("Permissions do not match the chosen scope")
            if any(code in codes for code in ("ORDER_DISPATCH","ORDER_CANCEL","ORDER_DISPUTE","EVIDENCE_READ")) and "ORDER_READ" not in codes:
                raise ValidationError("Order actions require order read permission")
            if "CASE_DECIDE" in codes and "CASE_READ" not in codes or "CATALOG_REVIEW" in codes and "CATALOG_READ" not in codes:
                raise ValidationError("Decision permission requires corresponding read")
            app = PersonnelApplication.objects.filter(pk=proposal.get("application"),user=user,role="ADMIN_STAFF",status="APPROVED").first()
            if not app or app.verification_at != user.profile.email_verified_at or not app.market.active:
                raise ValidationError("Current independently approved staff application required")
            if not (app.invited_by_id and app.reviewed_by_id and app.invited_by_id != app.reviewed_by_id and
                    all(grants_for(person, "PERSONNEL_REVIEWER").filter(source="APPROVED",market=app.market).exists()
                        for person in (app.invited_by,app.reviewed_by))):
                raise ValidationError("Staff invitation and decision must be from approved independent reviewers")
            if app.grant_id and (scope == "MARKET" or app.grant.status != "ACTIVE"):
                raise ValidationError("Staff application needs a new independently reviewed decision")
            if scope == "MARKET" and market != app.market_id:
                raise ValidationError("Market must match staff application")
            if scope == "COUNTRY" and country != app.market.country_ref_id:
                raise ValidationError("Country must match staff application")
        elif role in ("QA", "PERSONNEL_REVIEWER") and scope == "MARKET" and not codes:
            if role == "QA" and not hasattr(user,"qaprofile"):
                raise ValidationError("QA personnel profile required")
        elif role == "DJANGO_ADMIN" and scope == "TECHNICAL" and not codes and user.is_staff and not user.is_superuser:
            pass
        elif role == "STAFF_GOVERNOR" and scope == "GLOBAL" and not codes:
            pass
        else:
            raise ValidationError("Invalid staff role or scope")
        if scope == "MARKET":
            if country or not Market.objects.filter(pk=market, active=True).exists():
                raise ValidationError("Active market required")
        elif scope == "COUNTRY":
            if market or not Country.objects.filter(pk=country, active=True).exists():
                raise ValidationError("Active country required")
        elif market or country:
            raise ValidationError("Unexpected geographical parameter")
        if RoleGrant.objects.filter(user=user, role=role, scope=scope, market_id=market, country_id=country, revoked_at__isnull=True).exists():
            raise ValidationError("Existing assignment must be reviewed, not overwritten")
    elif action in ("suspend", "reactivate", "revoke", "reset_mfa"):
        if action != "reset_mfa":
            grant = RoleGrant.objects.filter(pk=proposal.get("grant"),user=user,source="APPROVED",role__in=(
                "QA","ADMIN_STAFF","DJANGO_ADMIN","PERSONNEL_REVIEWER","STAFF_GOVERNOR")).first()
            if not grant or grant.status == "REVOKED":
                raise ValidationError("Grant unavailable")
            if (action == "reactivate" and (grant.status != "SUSPENDED" or (grant.expires_at and grant.expires_at <= timezone.now()))) or (action == "suspend" and grant.status != "ACTIVE"):
                raise ValidationError("Invalid grant transition")
    else:
        raise ValidationError("Invalid privilege change")


@transaction.atomic
def propose(actor, user_id, proposal):
    users = _lock(actor.pk,user_id)
    _governor(actor,users[actor.pk])
    if actor.pk == user_id:
        raise PermissionDenied("Cannot propose own authority change")
    user = users.get(user_id)
    _validate(user, proposal)
    change = StaffAuthorityChange.objects.create(user=user, proposed_by=users[actor.pk], proposal=proposal)
    record_audit(actor,"staff.authority.proposed",change,reason=proposal["action"])
    return change


@transaction.atomic
def approve(actor, change_id):
    row = StaffAuthorityChange.objects.filter(pk=change_id).values("user_id","proposed_by_id").first()
    if not row or actor.pk in (row["user_id"],row["proposed_by_id"]):
        raise PermissionDenied("Independent governor required")
    users = _lock(actor.pk,row["user_id"],row["proposed_by_id"])
    _governor(actor,users[actor.pk])
    if not grants_for(users[row["proposed_by_id"]],"STAFF_GOVERNOR").filter(source="APPROVED",scope="GLOBAL").exists():
        raise PermissionDenied("Proposer no longer authorized")
    change = StaffAuthorityChange.objects.select_for_update().get(pk=change_id)
    if change.decided_at or change.created_at < timezone.now()-timedelta(hours=24):
        raise ValidationError("Proposal expired or already decided")
    user, proposal = users[row["user_id"]], change.proposal
    _validate(user, proposal)
    action = proposal["action"]
    if action == "issue":
        grant = RoleGrant.objects.create(user=user,role=proposal["role"],scope=proposal["scope"],
            market_id=proposal.get("market"),country_id=proposal.get("country"),source="APPROVED")
        OperationalCapability.objects.bulk_create([OperationalCapability(grant=grant,code=code) for code in proposal.get("codes",[])])
        # Link the originating market's activation to the approved application only.
        if grant.role == "ADMIN_STAFF" and grant.scope == "MARKET":
            PersonnelApplication.objects.filter(pk=proposal["application"],grant__isnull=True).update(grant=grant)
        change.grant = grant
    elif action == "reset_mfa":
        StaffMFA.objects.filter(user=user).update(secret="",enabled_at=None,pending_until=None,last_counter=-1,recovery_digests=[])
    else:
        grant = RoleGrant.objects.select_for_update().get(pk=proposal["grant"])
        grant.status = {"suspend":"SUSPENDED","reactivate":"ACTIVE","revoke":"REVOKED"}[action]
        grant.revoked_at = timezone.now() if action == "revoke" else None
        grant.save(update_fields=["status","revoked_at"])
        change.grant = grant
    revoke_sessions(user)
    change.approved_by, change.decided_at = users[actor.pk],timezone.now()
    change.save(update_fields=["approved_by","decided_at","grant"])
    record_audit(actor,"staff.authority.approved",change,reason=action)
    return change
