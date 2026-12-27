from functools import wraps
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from core_app.grants import actor_role, lock_actor, shopper_grants


def role_required(roles, *, shopping=False):
    allowed = frozenset(roles)
    def decorator(view_func):
        def check(request, *args, **kwargs):
            if shopping:
                permitted = shopper_grants(request.user).exists()
            else:
                role = actor_role(request.user)
                permitted = role in allowed
                if permitted:
                    request.user._workspace_context = role
            if permitted and not shopping and role in ("QA", "ADMIN_STAFF"):
                from core_app.staff_mfa import staff_gate
                if not staff_gate(request.user, role):
                    return redirect("staff_mfa")
            if not permitted:
                messages.error(request, "You do not have access to that page.")
                return redirect("home")
            return view_func(request, *args, **kwargs)

        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect("login")
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                # Role lifecycle uses the same lock, so a completed revoke cannot
                # race past a newly authorized protected write.
                with transaction.atomic():
                    lock_actor(request.user)
                    return check(request, *args, **kwargs)
            return check(request, *args, **kwargs)
        return wrapped
    return decorator
