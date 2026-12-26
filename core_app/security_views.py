"""Account verification and recovery endpoints."""
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import PasswordResetView, PasswordResetConfirmView, INTERNAL_RESET_SESSION_TOKEN
from django.contrib.auth.forms import SetPasswordForm
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST, require_safe, require_http_methods
from django.views.decorators.debug import sensitive_post_parameters
from uuid import uuid4
from django.conf import settings
from core_app.identity import MAX_PASSWORD
from core_app.models import Profile, RecoveryRequest, AuditEvent
from core_app.auth_security import (allowed, email_verified, issue_challenge, consume_challenge,
                                    public_origin, reset_token_generator, revoke_sessions, _send)
from core_app.services import record_audit

CHALLENGE_SESSION = "md2_email_challenge"


@login_required
@require_POST
def request_verification(request):
    if allowed(request, "verify", request.user.pk):
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            profile = Profile.objects.select_for_update().get(user=user)
            if user.is_active and user.email and not email_verified(user, profile):
                issue_challenge(user, profile, user.email, "verify", public_origin(request))
    messages.info(request, "If eligible, a verification link will be sent. Check your inbox.")
    return redirect("profile")


@require_safe
def challenge_link(request, token):
    # GET never verifies or changes an address; remove the token from the displayed URL.
    if len(token) == 43 and token.isascii():
        request.session[CHALLENGE_SESSION] = token
    else:
        request.session.pop(CHALLENGE_SESSION, None)
    response = redirect("email_challenge_confirm")
    response["Referrer-Policy"] = "no-referrer"
    return response


@require_http_methods(["GET", "POST"])
def challenge_confirm(request):
    if not request.user.is_authenticated:
        # Allow the recipient to sign in normally then navigate back to this screen.
        return render(request, "core_app/email_challenge_confirm.html", {"sign_in_required": True})
    if request.method == "POST":
        raw = request.session.pop(CHALLENGE_SESSION, "")
        success = allowed(request, "confirm", request.user.pk) and consume_challenge(request.user.pk, raw)
        if success:
            messages.success(request, "Email confirmed. Sign in again if your email changed.")
        else:
            messages.error(request, "This link is unavailable. Request a new link from your account.")
        return redirect("profile")
    response = render(request, "core_app/email_challenge_confirm.html", {"has_challenge": bool(request.session.get(CHALLENGE_SESSION))})
    response["Referrer-Policy"] = "same-origin"  # Tokenless form must support same-origin CSRF.
    return response


@login_required
@require_POST
@sensitive_post_parameters("current_password")
def signout_everywhere(request):
    password = request.POST.get("current_password", "")
    if allowed(request, "revoke", request.user.pk) and 0 < len(password) <= MAX_PASSWORD:
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if user.is_active and user.check_password(password):
                revoke_sessions(user)
                logout(request)
                messages.success(request, "You have been signed out on all devices.")
                return redirect("login")
    messages.error(request, "Unable to complete the security action.")
    return redirect("profile")


class BoundedSetPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.core.validators import MaxLengthValidator
        for field in ("new_password1", "new_password2"):
            self.fields[field].max_length = MAX_PASSWORD
            self.fields[field].validators.append(MaxLengthValidator(MAX_PASSWORD))


class SecurePasswordResetView(PasswordResetView):
    def post(self, request, *args, **kwargs):
        if not allowed(request, "reset", request.POST.get("email", "")):
            return redirect(self.success_url)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        # Queue known and unknown addresses identically, without any account lookup in the web request.
        from core_app.tasks import process_recovery_request
        try:
            origin = public_origin(self.request)
        except ValueError:
            return redirect(self.success_url)
        record = RecoveryRequest.objects.create(email=form.cleaned_data["email"])
        AuditEvent.objects.create(action="auth.recovery.requested", target_type="Authentication", target_id="", correlation_id=uuid4())
        if settings.DJANGO_ENV == "production":
            try:
                process_recovery_request.apply_async(args=[record.pk, origin], retry=False)
            except Exception:
                record.delete()
                AuditEvent.objects.create(action="auth.recovery.queue_failed", target_type="Authentication", target_id="", correlation_id=uuid4())
        else:
            # Deterministic local/test mail flow; never contact a production broker.
            process_recovery_request(record.pk, origin)
        return redirect(self.success_url)


class SecurePasswordResetConfirmView(PasswordResetConfirmView):
    form_class = BoundedSetPasswordForm
    token_generator = reset_token_generator

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        response["Referrer-Policy"] = "same-origin" if kwargs.get("token") == self.reset_url_token else "no-referrer"
        return response

    def post(self, request, *args, **kwargs):
        if not allowed(request, "confirm", f"reset:{kwargs.get('uidb64', '')}"):
            return render(request, self.template_name, {"validlink": False})
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=self.user.pk)
            token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
            if not self.token_generator.check_token(user, token):
                self.validlink = False
                return self.render_to_response(self.get_context_data())
            form.user = user
            result = super().form_valid(form)
            record_audit(user, "auth.password.recovered", user)
            email = user.email
            transaction.on_commit(lambda: _send("Market Day password changed",
                "Your password was changed. If you did not make this change, contact support.", email))
            return result
