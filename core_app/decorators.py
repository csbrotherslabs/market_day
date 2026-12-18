from functools import wraps
from django.contrib import messages
from django.shortcuts import redirect
from core_app.policies import has_role

def role_required(roles):
    allowed = frozenset(roles)
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect("login")
            if not has_role(request.user, allowed):
                messages.error(request, "You do not have access to that page.")
                return redirect("home")
            return view_func(request, *args, **kwargs)
        return wrapped
    return decorator
