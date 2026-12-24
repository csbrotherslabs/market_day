"""Private staged and mock OTP flows, default disabled; no live delivery."""
from datetime import timedelta
from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from core_app.auth_security import allowed, _consume
from core_app.models import PhoneIdentity, PhoneIdentityRequest
from .phone_crypto import normalize_phone
from .otp import BACKEND, issue, otp_enabled, verify
from .phone_identity import SESSION_REQUEST, _session, cancel, eligible, enabled, masked, stage


class PhoneForm(forms.Form):
    phone = forms.CharField(max_length=40, widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}))

    def clean_phone(self):
        try:
            return normalize_phone(self.cleaned_data["phone"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc))


class RegistrationPhoneForm(PhoneForm):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(max_length=254, required=False)


class ChangePhoneForm(PhoneForm):
    password = forms.CharField(max_length=4096, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


@sensitive_variables()
def _page(request, purpose):
    if not enabled():
        raise Http404
    actor = request.user if request.user.is_authenticated else None
    otp = otp_enabled()
    if purpose == "LOGIN" and not otp:
        raise Http404
    if purpose in ("LINK", "CHANGE"):
        if not actor or not eligible(actor):
            raise PermissionDenied("Phone enrollment is unavailable.")
    elif actor:
        return redirect("phone_account")
    current = PhoneIdentity.objects.filter(user=actor, revoked_at__isnull=True).first() if actor else None
    if actor:
        purpose = "CHANGE" if current else "LINK"
    form_type = RegistrationPhoneForm if purpose == "REGISTER" else ChangePhoneForm if actor else PhoneForm
    error = False
    if request.method == "POST":
        if request.POST.get("action") == "cancel":
            previous = request.session.pop(SESSION_REQUEST, None)
            if previous and request.session.session_key:
                cancel(request_id=previous, session_id=request.session.session_key, user_id=actor.pk if actor else None)
            return redirect(request.path)
        action = request.POST.get("action", "")
        if action in ("whatsapp", "sms", "verify"):
            bound = PhoneIdentityRequest.objects.filter(
                pk=request.session.get(SESSION_REQUEST), session_key=_session(request.session.session_key),
                purpose=purpose, user=actor, state="PENDING").first() if otp and request.session.session_key else None
            if bound:
                args = dict(request_id=bound.pk, session_id=request.session.session_key,
                            user_id=actor.pk if actor else None, ip=request.META.get("REMOTE_ADDR", "unknown"))
                if action == "verify":
                    # Keep proof consumption and session establishment under the same
                    # outer transaction/account locks. Django rotates the session key.
                    with transaction.atomic():
                        result = verify(**args, code=request.POST.get("code", ""))
                        if result:
                            request.session.pop(SESSION_REQUEST, None)
                            if result.purpose in ("LOGIN", "REGISTER"):
                                login(request, result.user, backend=BACKEND)
                                return redirect("home")
                            logout(request)
                            return redirect("login")
                elif issue(**args, sms=action == "sms"):
                    return redirect(request.path)
            error = True
        else:
            form = form_type(request.POST)
            if (form.is_valid() and allowed(request, "phone-stage", actor.pk if actor else form.cleaned_data["phone"])
                    and _consume("phone-stage", "global", "all", 3600, 500)):
                if not request.session.session_key:
                    request.session.create()
                try:
                    identifier = stage(session_id=request.session.session_key, purpose=purpose,
                                       user_id=actor.pk if actor else None, **form.cleaned_data)
                    request.session[SESSION_REQUEST] = str(identifier)
                    return redirect(request.path)
                except (PermissionDenied, ValidationError, IntegrityError):
                    pass
            error = True
    pending = None
    if request.session.session_key and request.session.get(SESSION_REQUEST):
        pending = PhoneIdentityRequest.objects.filter(
            pk=request.session[SESSION_REQUEST], session_key=_session(request.session.session_key),
            user=actor, purpose=purpose, state="PENDING", expires_at__gt=timezone.now()).only("id").first()
    # Present only request-bound delivery state; server-side issue/verify rules remain authoritative.
    prior = pending.otp_challenges.order_by("-sequence").first() if pending and otp else None
    from django.db.models import Sum
    attempts = pending.otp_challenges.aggregate(n=Sum("failures"))["n"] or 0 if prior else 0
    now=timezone.now()
    issue_ready = not prior or (prior.sequence<3 and prior.state not in ("UNKNOWN","CONSUMED")
        and attempts<5 and prior.created_at+timedelta(seconds=60)<=now)
    whatsapp_ready = bool(issue_ready and (not prior or prior.channel=="whatsapp"))
    sms_ready = bool(issue_ready and prior and (prior.state=="FAILED" or (prior.channel=="sms" and prior.outcome=="accepted")))
    verify_ready = bool(prior and prior.state=="OPEN" and prior.expires_at>now and attempts<5)
    try:
        display_phone = masked(current) if current else None
    except ValueError:
        raise PermissionDenied("Phone identity unavailable.") from None
    return render(request, "core_app/phone_identity.html", {
        "purpose": purpose, "form": form_type(), "error": error, "pending": bool(pending),
        "masked_phone": display_phone, "otp_enabled": otp, "whatsapp_ready": whatsapp_ready,
        "sms_ready": sms_ready, "verify_ready": verify_ready,
        "challenge_unknown": bool(prior and prior.state=="UNKNOWN"),
        "challenge_failed": bool(prior and prior.state=="FAILED"),
        "challenge_present": bool(prior),
    })


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
def phone_register(request):
    return _page(request, "REGISTER")


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
def phone_recover(request):
    return _page(request, "RECOVER")


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
def phone_account(request):
    return _page(request, "LINK")


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
def phone_login(request):
    return _page(request, "LOGIN")
