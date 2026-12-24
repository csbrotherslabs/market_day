"""Minimal assignment workspace; premium execution and evidence UI belongs to later batches."""
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core_app import procurement
from core_app.grants import actor_role, grants_for
from core_app.models import ProcurementAssignment, ProcurementEvent


class CommandForm(forms.Form):
    action = forms.ChoiceField(choices=ProcurementEvent.ACTIONS)
    revision = forms.IntegerField(min_value=0, max_value=2**63-2)
    key = forms.UUIDField()
    worker = forms.IntegerField(min_value=1, max_value=2**31-1, required=False)
    reason = forms.ChoiceField(choices=[("", "—")] + [(x, x.title()) for x in procurement.REASONS], required=False)


def _access(request, operations):
    role = "ADMIN_STAFF" if operations else "ERRAND"
    if actor_role(request.user) != role:
        raise PermissionDenied("Procurement workspace not permitted.")
    markets = procurement.dispatcher_markets(request.user) if operations else procurement.worker_markets(request.user)
    if not markets.exists():
        if grants_for(request.user, role).filter(scope="MARKET", source="APPROVED").exists() and not procurement.mfa_satisfied(request.user):
            return redirect("staff_mfa")
        raise PermissionDenied("Procurement workspace not permitted.")


@login_required
@never_cache
@require_GET
def queue(request, operations=False):
    denied = _access(request, operations)
    if denied:
        return denied
    rows = procurement.visible_tasks(request.user, operations=operations).order_by("-pk").values(
        "pk", "status", "seller_order_id", "seller_order__order__market__name")
    return render(request, "core_app/procurement_queue.html", {
        "page": Paginator(rows, 20).get_page(request.GET.get("page")), "operations": operations})


@login_required
@never_cache
@require_GET
def detail(request, task_id, operations=False):
    denied = _access(request, operations)
    if denied:
        return denied
    task = get_object_or_404(procurement.visible_tasks(request.user, operations=operations).values(
        "pk", "status", "revision", "seller_order_id", "seller_order__order__market_id",
        "seller_order__order__market__name", "seller_order__stage"), pk=task_id)
    from core_app.models import ProcurementLine
    lines = ProcurementLine.objects.filter(task_id=task_id).order_by("pk").values(
        "order_item__product_name_snapshot", "order_item__store_name_snapshot",
        "order_item__unit_snapshot", "order_item__qty_requested")
    assignment = ProcurementAssignment.objects.filter(task_id=task_id, closed_at__isnull=True).values(
        "worker_id", "status").first()
    can_assign = operations and procurement.dispatcher_markets(request.user, write=True).filter(
        market_id=task["seller_order__order__market_id"]).exists()
    from core_app import procurement_spending as spending
    can_spend = not operations or any(spending.scoped_markets(request.user, code).filter(
        market_id=task["seller_order__order__market_id"]).exists() for code in (spending.AUTHORIZE, spending.VERIFY))
    from core_app.procurement_exceptions import EXCEPTION, holding
    can_exception = not operations or spending.scoped_markets(request.user, EXCEPTION).filter(
        market_id=task["seller_order__order__market_id"]).exists()
    from core_app.procurement_handoff import RECEIVE, submitted
    can_handoff = not operations or spending.scoped_markets(request.user, RECEIVE).filter(market_id=task["seller_order__order__market_id"]).exists()
    custody_submitted = submitted(task_id)
    exception_hold = task["status"] == "ACCEPTED" and holding(task_id)
    return render(request, "core_app/procurement_detail.html", {
        "can_handoff": can_handoff, "custody_submitted": custody_submitted, "can_exception": can_exception, "exception_hold": exception_hold,
        "can_spend": can_spend,
        "task": task, "lines": lines, "assignment": assignment, "operations": operations,
        "can_assign": can_assign and task["seller_order__stage"] == "READY" and not exception_hold and not custody_submitted,
        "key": uuid4(), "reasons": procurement.REASONS})


@login_required
@never_cache
@require_POST
def mutate(request, task_id, operations=False):
    denied = _access(request, operations)
    if denied:
        return denied
    form = CommandForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Invalid procurement request. Refresh and try again.")
    else:
        data = form.cleaned_data
        if (data["action"] in procurement.OPERATIONS) != operations:
            raise PermissionDenied("Procurement action not permitted.")
        try:
            procurement.command(request.user, task_id, data["action"], revision=data["revision"],
                key=data["key"], worker_id=data["worker"], reason=data["reason"])
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, "Assignment updated.")
    return redirect("procurement_dispatch" if operations else "procurement_my_tasks")
