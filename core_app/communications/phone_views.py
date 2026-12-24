"""Private staged phone enrollment; no endpoint consumes verification or signs in."""
from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from core_app.auth_security import allowed, _consume
from core_app.models import PhoneIdentity, PhoneIdentityRequest
from .phone_crypto import normalize_phone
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


@sensitive_variables("form", "request")
def _page(request, purpose):
    if not enabled():
        raise Http404
    actor = request.user if request.user.is_authenticated else None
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
    try:
        display_phone = masked(current) if current else None
    except ValueError:
        raise PermissionDenied("Phone identity unavailable.") from None
    return render(request, "core_app/phone_identity.html", {
        "purpose": purpose, "form": form_type(), "error": error, "pending": bool(pending),
        "masked_phone": display_phone,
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
