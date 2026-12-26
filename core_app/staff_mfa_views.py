from django.contrib.auth.decorators import login_required
from django.contrib.auth import logout
from django.core.exceptions import ValidationError, PermissionDenied
from django.shortcuts import render, redirect
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from core_app import staff_mfa
from core_app.auth_security import allowed, SESSION_KEY
from core_app.models import StaffMFA


@login_required
@never_cache
@sensitive_post_parameters("password", "code")
@require_http_methods(["GET", "POST"])
def security(request):
    if not staff_mfa.eligible(request.user):
        raise PermissionDenied("Staff access not assigned")
    context = {}
    if request.method == "POST":
        action = request.POST.get("action")
        password, code = request.POST.get("password", ""), request.POST.get("code", "")
        try:
            if not allowed(request, "staff-mfa", request.user.pk):
                raise ValidationError("Too many attempts. Try again later.")
            if action == "enroll":
                context["secret"] = staff_mfa.enroll(request.user.pk, password)
            elif action in ("confirm", "verify"):
                if action == "confirm":
                    proof, context["recovery_codes"] = staff_mfa.confirm(request.user.pk, password, code)
                    request.session[SESSION_KEY] = proof[1]
                else:
                    proof = staff_mfa.verify(request.user.pk, password, code)
                request.session.cycle_key()
                request.session[staff_mfa.SESSION] = proof
                request.user._staff_mfa = proof
                if action == "verify":
                    return redirect("profile")
            elif action == "recover":
                staff_mfa.recover(request.user.pk, password, code)
                logout(request)
                return redirect("login")
            else:
                raise ValidationError("Invalid security action.")
        except ValidationError as exc:
            context["error"] = exc.messages[0]
    device = StaffMFA.objects.filter(user=request.user).first()
    context.update(enabled=bool(device and device.enabled_at), pending=bool(device and device.pending_until and device.pending_until > timezone.now()),
                   satisfied=staff_mfa.mfa_satisfied(request.user))
    response = render(request, "core_app/staff_mfa.html", context)
    response["Referrer-Policy"] = "same-origin"
    return response
