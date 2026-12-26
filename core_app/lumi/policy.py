"""Bind the trusted Django principal to a live grant. Never accept role from input."""

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from core_app.auth_security import email_verified
from core_app.grants import actor_role, grants_for, lock_actor
from core_app.staff_mfa import mfa_satisfied
from .config import enabled, suspended


def owner(actor, channel):
    if not enabled():
        raise PermissionDenied
    lock_actor(actor)
    if suspended(actor.pk):
        raise PermissionDenied
    current = User.objects.select_related("profile").get(pk=actor.pk)
    role = actor_role(actor)
    selected = getattr(actor, "_workspace_context", role)
    if (
        selected != role
        or actor.profile.session_generation != current.profile.session_generation
    ):
        raise PermissionDenied
    rows = grants_for(current, role)
    if channel == "pwa" and role in ("BUYER", "SELLER"):
        rows = rows.filter(scope="SELF" if role == "BUYER" else "OWNED")
    elif channel == "personnel" and role in ("ADMIN_STAFF", "ERRAND", "QA", "DRIVER"):
        if role == "DRIVER":
            rows = rows.filter(scope="ASSIGNED", source="APPROVED")
        else:
            if not email_verified(current) or not mfa_satisfied(actor):
                raise PermissionDenied
            rows = rows.filter(scope="MARKET", market__active=True, source="APPROVED")
    else:
        raise PermissionDenied
    candidates = list(rows.order_by("pk")[:2])
    if len(candidates) != 1:
        raise PermissionDenied
    return current, candidates[0]
