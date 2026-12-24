from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from core_app.decorators import role_required
from core_app.models import QAProfile, QAReport, QAInspectionEvidence, OrderItem
from core_app.services import record_audit
from core_app.order_tracking import set_order_status, lifecycle_feedback
from core_app.seller_orders import groups_consistent
from core_app.policies import qa_orders
from .workspace import queue, metrics, visible_orders
from .inspection import validate_review, sanitize_evidence


@login_required
@role_required(["QA"])
@never_cache
@require_GET
def dashboard(request):
    profile, _ = QAProfile.objects.get_or_create(user=request.user)
    status = request.GET.get("status", "inspect")
    if status not in ("inspect", "pack", "history", "exceptions"):
        status = "inspect"
    query = request.GET.get("q", "").strip()[:100]
    page = Paginator(queue(request.user, status, query), 20).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    from core_app import qa_inspection
    from core_app.auth_security import email_verified
    from core_app.staff_mfa import mfa_satisfied
    from core_app.grants import grants_for
    scoped_qa=qa_inspection._enabled() and profile.active and email_verified(request.user) and mfa_satisfied(request.user) and grants_for(request.user,"QA").filter(source="APPROVED",scope="MARKET",market__active=True).exists()
    if scoped_qa and "status" not in request.GET:
        return redirect("qa_inspection_queue")
    return render(request, "qa_app/dashboard.html", {
        "scoped_qa":scoped_qa,
        "profile": profile, "metrics": metrics(request.user), "page": page,
        "status": status, "query": query, "page_query": params.urlencode(),
    })


@login_required
@role_required(["QA"])
@never_cache
@lifecycle_feedback("qa_order_review")
@transaction.atomic
def order_review(request, order_id):
    orders = visible_orders(request.user)
    if request.method == "POST":
        from core_app.grants import lock_actor
        lock_actor(request.user)
        orders = orders.select_for_update(of=("self",))
    order = get_object_or_404(orders.select_related("market"), pk=order_id)
    items = list(order.items.select_related("product__catalog", "product__store", "seller").order_by("seller_id", "pk"))
    report = QAReport.objects.filter(order=order).first()
    group_ready = not order.seller_decomposition_version or groups_consistent(order, list(order.seller_orders.all()), items)
    verified_handoff = False
    if order.procurement_version:
        from core_app.procurement_handoff import order_ready, admitted, qa_actor
        verified_handoff = order_ready(order) and admitted(order) and qa_actor(request.user,order)
        group_ready = group_ready and verified_handoff
    can_inspect = group_ready and report is None and qa_orders(request.user).filter(pk=order.pk).exists()
    # Full approved measurements and explicit product identity/condition checks
    # required before releasing an order; do not fabricate historical packing.
    can_pack = bool(group_ready and report and report.result == "APPROVED" and report.packed_at is None
                    and order.status == "QA_APPROVED" and items and
                    all(i.qty_approved == i.qty_requested and i.qty_requested > 0 and i.qa_condition == "PASS" for i in items))
    posted = request.POST if request.method == "POST" else {}
    if request.method == "POST":
        action = request.POST.get("action", "inspect")
        if action == "inspect" and can_inspect:
            try:
                values, result, notes = validate_review(items, request.POST)
                if set(request.FILES) - {"photo"} or len(request.FILES.getlist("photo")) > 1:
                    raise ValueError("Attach at most one inspection photo.")
                evidence = sanitize_evidence(request.FILES.get("photo"))
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                for item, amount, condition in values:
                    item.qty_approved = amount
                    item.qa_condition = condition
                OrderItem.objects.bulk_update(items, ["qty_approved", "qa_condition"])
                report = QAReport.objects.create(order=order, qa_user=request.user, result=result, notes=notes)
                if evidence is not None:
                    QAInspectionEvidence.objects.create(report=report, image_webp=evidence)
                set_order_status(order, {"APPROVED": "QA_APPROVED", "PARTIAL": "QA_PARTIAL", "REJECTED": "QA_REJECTED"}[result], action="QA_INSPECT", actor=request.user)
                record_audit(request.user, "order.qa.measured", order)
                messages.success(request, "Inspection recorded. Confirm packaging before dispatch." if result == "APPROVED" else "Exception recorded for operations review.")
                return redirect("qa_order_review", order_id=order.pk)
        elif action == "pack" and can_pack:
            if request.POST.get("packed") != "yes":
                messages.error(request, "Confirm that the inspected products are packed and ready.")
            else:
                report.packed_at = timezone.now()
                report.packed_by = request.user
                report.save(update_fields=["packed_at", "packed_by"])
                set_order_status(order, "DRIVER_PENDING_ASSIGNMENT", action="QA_PACK", actor=request.user)
                record_audit(request.user, "order.qa.packed", order)
                messages.success(request, "Packaging confirmed. Order ready for driver assignment.")
                return redirect("qa_order_review", order_id=order.pk)
        else:
            messages.error(request, "This action is not available for the current order state.")
            return redirect("qa_order_review", order_id=order.pk)
    rows = [{"item": item, "amount": posted.get(f"approved_{item.pk}", ""),
             "condition": posted.get(f"condition_{item.pk}", "")} for item in items]
    return render(request, "qa_app/order_review.html", {
        "order": order, "verified_handoff": verified_handoff, "rows": rows, "report": report, "can_inspect": can_inspect, "can_pack": can_pack,
        "has_photo": bool(report and QAInspectionEvidence.objects.filter(report=report).exists()),
        "posted_result": posted.get("result", ""), "posted_notes": posted.get("notes", ""),
        "conditions": OrderItem.QA_CONDITIONS,
    })


@login_required
@role_required(["QA"])
@never_cache
@require_GET
def inspection_photo(request, order_id):
    order = get_object_or_404(visible_orders(request.user), pk=order_id)
    return evidence_response(order)


def evidence_response(order):
    evidence = get_object_or_404(QAInspectionEvidence, report__order=order)
    response = HttpResponse(bytes(evidence.image_webp), content_type="image/webp")
    response["Content-Disposition"] = 'inline; filename="inspection.webp"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
