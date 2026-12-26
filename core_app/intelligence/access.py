from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from core_app.auth_security import email_verified
from core_app.catalog_policy import ghana_markets
from core_app.grants import lock_actor
from core_app.operations_policy import PRICE_CODES
from core_app.staff_mfa import approved_staff


def scoped_duties(actor):
    """Inside atomic service calls only. No role-label or legacy fallback."""
    lock_actor(actor)
    current = User.objects.get(pk=actor.pk)
    current._staff_mfa = getattr(actor, "_staff_mfa", None)
    if not email_verified(current):
        raise PermissionDenied
    return approved_staff(current, "ADMIN_STAFF").filter(
        source="APPROVED",
        scope="MARKET",
        market__in=ghana_markets(),
        capabilities__code__in=PRICE_CODES,
    )


def require(actor, market_id, code):
    duties = scoped_duties(actor).filter(market_id=market_id)
    if set(duties.values_list("capabilities__code", flat=True)) != {code}:
        raise PermissionDenied
