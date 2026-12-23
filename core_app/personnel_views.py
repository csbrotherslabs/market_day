"""Authenticated, CSRF-protected personnel application and review screens."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods, require_POST

from core_app import personnel
from core_app.auth_security import email_verified
from core_app.models import Market, PersonnelApplication as Application


class MarketChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.name} · {obj.city}"


class ApplicationForm(forms.Form):
    role = forms.ChoiceField(choices=Application.ROLES[:2])
    market = MarketChoice(queryset=Market.objects.none())


class InvitationForm(forms.Form):
    user_id = forms.IntegerField(min_value=1, max_value=2147483647, label="Candidate account ID")
    role = forms.ChoiceField(choices=Application.ROLES[2:])
    market = MarketChoice(queryset=Market.objects.none())


def _error(request, exc):
    messages.error(request, exc.messages[0])


@login_required
@require_http_methods(["GET", "POST"])
def applications(request):
    form = ApplicationForm(request.POST if request.method == "POST" else None)
    form.fields["market"].queryset = Market.objects.filter(active=True).order_by("name")
    if request.method == "POST" and form.is_valid():
        try:
            personnel.submit(request.user, form.cleaned_data["role"], form.cleaned_data["market"].pk)
        except ValidationError as exc:
            _error(request, exc)
        else:
            messages.success(request, "Application submitted for review.")
            return redirect("personnel_applications")
    rows = Application.objects.filter(user=request.user).select_related("market", "grant").order_by("-created_at", "-pk")
    return render(request, "core_app/personnel_applications.html", {
        "form": form, "page": Paginator(rows, 20).get_page(request.GET.get("page")),
        "verified": email_verified(request.user), "can_review": personnel.reviewer_markets(request.user).exists()})


@login_required
@require_POST
def candidate_action(request, app_id):
    try:
        personnel.candidate_action(request.user, app_id, request.POST.get("action"))
    except ValidationError as exc:
        _error(request, exc)
    else:
        messages.success(request, "Application updated.")
    return redirect("personnel_applications")


@login_required
@require_http_methods(["GET", "POST"])
def review_queue(request):
    markets = personnel.reviewer_markets(request.user)
    if not markets.exists():
        raise PermissionDenied("Personnel review not permitted")
    form = InvitationForm(request.POST if request.method == "POST" else None)
    form.fields["market"].queryset = markets.filter(active=True).order_by("name")
    if request.method == "POST" and form.is_valid():
        try:
            personnel.invite(request.user, form.cleaned_data["user_id"], form.cleaned_data["role"], form.cleaned_data["market"].pk)
        except ValidationError as exc:
            _error(request, exc)
        else:
            messages.success(request, "Invitation created. The candidate must accept before independent review.")
            return redirect("personnel_review")
    rows = Application.objects.filter(market__in=markets).select_related("market", "user", "grant").order_by("-created_at", "-pk")
    state = request.GET.get("status", "SUBMITTED")
    if state in dict(Application.STATES):
        rows = rows.filter(status=state)
    elif state != "all":
        state = "SUBMITTED"
        rows = rows.filter(status=state)
    return render(request, "core_app/personnel_review.html", {
        "form": form, "page": Paginator(rows, 20).get_page(request.GET.get("page")),
        "states": Application.STATES, "state": state, "reasons": Application.REASONS})


@login_required
@require_POST
def reviewer_action(request, app_id):
    action = request.POST.get("action")
    service = personnel.review if action in ("approve", "reject") else personnel.lifecycle
    try:
        service(request.user, app_id, action, request.POST.get("reason"))
    except ValidationError as exc:
        _error(request, exc)
    else:
        messages.success(request, "Personnel decision recorded.")
    return redirect("personnel_review")
