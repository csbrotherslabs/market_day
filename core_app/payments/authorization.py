"""A foundation gate only; no financial mutation or actual payout action in MD9.A."""
import time

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied

from core_app.auth_security import email_verified
from core_app.grants import grants_for
from core_app.models import Market
from core_app.operations_policy import FINANCE_CODES
from core_app.staff_mfa import mfa_satisfied

FRESH_MFA_SECONDS = 15 * 60
ACTION_CODES = FINANCE_CODES - {"FINANCE_READ"}


def require_finance(actor, code, market_id):
    """Explicit approved active same-market capability and fresh verified MFA.

    Must be rechecked under ordered actor locks in future write services.
    No legacy, governor, superuser or technical-admin fallback.
    """
    if code not in FINANCE_CODES or not getattr(actor, "is_authenticated", False):
        raise PermissionDenied("Financial authority required")
    if not actor.is_active or not actor.pk:
        raise PermissionDenied("Verified financial authority required")
    current = User.objects.filter(pk=actor.pk, is_active=True).select_related("profile").first()
    if current is None:
        raise PermissionDenied("Verified financial authority required")
    current._staff_mfa = getattr(actor, "_staff_mfa", None)
    if not mfa_satisfied(current) or not email_verified(current):
        raise PermissionDenied("Verified financial authority required")
    proof = current._staff_mfa
    if not 0 <= int(time.time()) - proof[2] < FRESH_MFA_SECONDS:
        raise PermissionDenied("Fresh financial authentication required")
    if not Market.objects.filter(pk=market_id, active=True, country_ref_id="GH").exists():
        raise PermissionDenied("Financial market unavailable")
    grants = grants_for(current, "ADMIN_STAFF").filter(source="APPROVED", scope="MARKET", market_id=market_id)
    codes = set(grants.filter(capabilities__code__in=FINANCE_CODES).values_list("capabilities__code", flat=True))
    if code not in codes or "FINANCE_READ" not in codes or len(codes & ACTION_CODES) > 1:
        raise PermissionDenied("Financial duty not granted or incompatible")


def require_independent(actor, code, market_id, *, previous_actor_ids, beneficiary_ids):
    """Independent preparation/review/authorization; trusted evidence supplied later."""
    require_finance(actor, code, market_id)
    if code == "FINANCE_READ" or actor.pk in set(previous_actor_ids) | set(beneficiary_ids):
        raise PermissionDenied("Independent financial actor required")
