from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from core_app.decorators import role_required
from core_app.policies import driver_assignments
from core_app.models import DeliveryAssignment, DeliveryEvidence, DeliveryIncident, DriverProfile, Order, QAReport
from core_app.services import record_audit
from .workspace import assignment_queue, incidents, metrics, available_actions, visible_contact
from .commands import transition


@login_required
@role_required(["DRIVER"])
@never_cache
@require_GET
def dashboard(request):
    profile, _ = DriverProfile.objects.get_or_create(user=request.user)
    section = request.GET.get("section", "active")
    if section not in ("active", "history", "incidents"):
        section = "active"
    if section == "incidents":
        rows = incidents(request.user).select_related("assignment").order_by("-created_at", "-pk")
    else:
        rows = assignment_queue(request.user, section)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    from core_app.custody import enabled, driver_applications
    return render(request, "drivers_app/dashboard.html", {
        "has_custody":enabled() and driver_applications().filter(user=request.user).exists(),
        "profile": profile, "section": section, "page": page, "metrics": metrics(request.user),
    })


@login_required
@role_required(["DRIVER"])
@never_cache
@transaction.atomic
def profile_setup(request):
    profile, _ = DriverProfile.objects.get_or_create(user=request.user)
    if request.method == "POST":
        profile = DriverProfile.objects.select_for_update().get(pk=profile.pk)
        if not profile.active:
            messages.error(request, "Your driver profile is inactive. Contact operations.")
        else:
            values = {key: request.POST.get(key, "").strip() for key in ("vehicle_type", "license_id", "region")}
            availability = request.POST.get("availability")
            if any(len(v) > 100 for v in values.values()) or availability not in ("available", "unavailable"):
                messages.error(request, "Use up to 100 characters per field and select availability.")
            else:
                for key, value in values.items():
                    setattr(profile, key, value)
                profile.available = availability == "available"
                profile.save(update_fields=[*values, "available"])
                record_audit(request.user, "driver.profile.updated", profile)
                messages.success(request, "Driver profile updated.")
                return redirect("driver_dashboard")
    return render(request, "drivers_app/profile_setup.html", {"profile": profile})


@login_required
@role_required(["DRIVER"])
@never_cache
@transaction.atomic
def assignment_detail(request, assignment_id):
    assignment = get_object_or_404(driver_assignments(request.user).select_related("order__market"), pk=assignment_id)
    if request.method == "POST":
        # Lock barrier shared with operations: order, driver profile, assignment.
        if assignment.order.fulfillment_version:
            from django.contrib.auth.models import User
            User.objects.select_for_update().get(pk=request.user.pk)
        order = get_object_or_404(Order.objects.select_for_update(), pk=assignment.order_id)
        profile = DriverProfile.objects.select_for_update().filter(user=request.user).first()
        if profile and not profile.active:
            raise Http404
        assignment = get_object_or_404(driver_assignments(request.user).select_for_update(of=("self",)), pk=assignment_id, order=order)
        assignment.order = order
        try:
            with transaction.atomic():
                transition(assignment, request.user, request.POST, request.FILES)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Delivery assignment updated.")
        return redirect("driver_assignment_detail", assignment_id=assignment.pk)
    show_contact = visible_contact(assignment)
    actions = available_actions(assignment)
    return render(request, "drivers_app/assignment_detail.html", {
        "assignment": assignment, "actions": actions, "show_contact": show_contact,
        "items": assignment.order.items.select_related("product__catalog") if show_contact else [],
        "qa_report": QAReport.objects.filter(order=assignment.order).first() if show_contact else None,
        "has_proof": DeliveryEvidence.objects.filter(assignment=assignment).exists(),
        "reasons": DeliveryIncident.REASONS, "recipients": DeliveryAssignment.HANDOFF_CHOICES,
    })


def proof_response(assignment):
    evidence = get_object_or_404(DeliveryEvidence, assignment=assignment)
    response = HttpResponse(bytes(evidence.image_webp), content_type="image/webp")
    response["Content-Disposition"] = 'inline; filename="delivery-proof.webp"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@role_required(["DRIVER"])
@never_cache
@require_GET
def delivery_proof(request, assignment_id):
    assignment = get_object_or_404(driver_assignments(request.user), pk=assignment_id, status="COMPLETED")
    return proof_response(assignment)
