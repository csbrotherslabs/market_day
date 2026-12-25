"""Private synthetic custody workspaces; quantities are explicit observations."""
from uuid import uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from core_app import procurement, procurement_handoff as handoff, procurement_spending as spending
from core_app.procurement_views import _access
from core_app.models import ProcurementHandoff, ProcurementAssignment


def _task(request, task_id, operations):
    task = get_object_or_404(procurement.visible_tasks(request.user, operations=operations)
                            .select_related("seller_order__order"), pk=task_id)
    if operations and not spending.scoped_markets(request.user,handoff.RECEIVE).filter(
            market_id=task.seller_order.order.market_id).exists():
        raise PermissionDenied("Receiving authority required.")
    return task


@login_required
@never_cache
@require_GET
def detail(request, task_id, operations=False):
    denied = _access(request,operations)
    if denied:
        return denied
    task = _task(request, task_id, operations)
    assignment = ProcurementAssignment.objects.filter(task=task,status="ACCEPTED",closed_at__isnull=True).first()
    offer = ProcurementHandoff.objects.filter(task=task).select_related("acceptance").first()
    accepted = bool(offer and getattr(offer,"acceptance",None))
    can_act = bool(assignment and not accepted and task.seller_order.order.status in handoff.PRE
        and handoff.purchase_ready(task,assignment) and
        ((operations and offer and handoff.independent_receiver(request.user,assignment)
          and request.user.pk!=assignment.worker_id) or (not operations and not offer)))
    from core_app.procurement_exceptions import holding
    hold=holding(task)
    lines = task.lines.select_related("order_item").order_by("pk")
    return render(request,"core_app/procurement_handoff.html",dict(task=task,offer=offer,
        accepted=accepted,can_act=can_act,lines=lines,operations=operations,key=uuid4(),hold=hold,
        admitted=handoff.admitted(task.seller_order.order)))


@login_required
@never_cache
@require_POST
def mutate(request,task_id,operations=False):
    denied = _access(request,operations)
    if denied:
        return denied
    task = _task(request,task_id,operations)
    lines = list(task.lines.select_related("order_item")[:101])
    try:
        expected = {"csrfmiddlewaretoken","key",*(f"quantity_{line.pk}" for line in lines)}
        if set(request.POST)-expected or len(lines)>100 or any(len(request.POST.getlist(f"quantity_{line.pk}"))!=1 for line in lines):
            raise ValidationError("Record each original quantity exactly once.")
        values = [(line.pk,line.order_item.unit_snapshot,request.POST[f"quantity_{line.pk}"]) for line in lines]
        action = handoff.accept if operations else handoff.submit
        action(request.user,task_id,values=values,key=request.POST.get("key"))
    except (ValidationError, ValueError) as exc:
        messages.error(request, exc.messages[0] if isinstance(exc,ValidationError) else str(exc))
    else:
        messages.success(request,"Synthetic custody receipt recorded." if operations else "Synthetic custody offer recorded.")
    return redirect("procurement_handoff_dispatch" if operations else "procurement_handoff_worker",task_id=task_id)
