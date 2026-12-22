from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from core_app.decorators import role_required
from core_app.policies import driver_assignments
from core_app.models import DeliveryAssignment, DriverProfile, Order
from core_app.order_tracking import set_order_status
from django.db import transaction
from django.views.decorators.cache import never_cache


@login_required
@role_required(['DRIVER'])
def dashboard(request):
    DriverProfile.objects.get_or_create(user=request.user)
    assignments = driver_assignments(request.user).select_related("order")
    return render(request, 'drivers_app/dashboard.html', {'assignments': assignments})


@login_required
@role_required(['DRIVER'])
def profile_setup(request):
    profile, created = DriverProfile.objects.get_or_create(user=request.user)
    if request.method == 'POST':
        profile.vehicle_type = request.POST.get('vehicle_type', '').strip()
        profile.license_id = request.POST.get('license_id', '').strip()
        profile.region = request.POST.get('region', '').strip()
        profile.save()
        messages.success(request, 'Driver profile updated successfully.')
        return redirect('driver_dashboard')
    return render(request, 'drivers_app/profile_setup.html', {'profile': profile})


@login_required
@role_required(['DRIVER'])
@never_cache
@transaction.atomic
def assignment_detail(request, assignment_id):
    assignment = get_object_or_404(driver_assignments(request.user), id=assignment_id)
    if request.method == 'POST':
        # Same lock ordering as operations assignment/reassignment.
        order = get_object_or_404(Order.objects.select_for_update(), pk=assignment.order_id)
        assignment = get_object_or_404(driver_assignments(request.user).select_for_update(), pk=assignment_id, order=order)
        action = request.POST.get('action')
        if action == 'accept' and assignment.status == 'ASSIGNED' and order.status == 'DRIVER_ASSIGNED':
            assignment.status = 'ACCEPTED'
            assignment.save(update_fields=['status'])
            messages.success(request, 'Assignment accepted.')
        elif action == 'decline' and assignment.status == 'ASSIGNED' and order.status == 'DRIVER_ASSIGNED':
            assignment.status = 'DECLINED'
            assignment.save(update_fields=['status'])
            set_order_status(order, 'DRIVER_PENDING_ASSIGNMENT')
            messages.success(request, 'Assignment declined and returned for reassignment.')
        elif action == 'out_for_delivery' and assignment.status == 'ACCEPTED' and order.status == 'DRIVER_ASSIGNED':
            set_order_status(order, 'OUT_FOR_DELIVERY')
            messages.success(request, 'Order marked out for delivery.')
        elif action == 'delivered' and assignment.status == 'ACCEPTED' and order.status == 'OUT_FOR_DELIVERY':
            assignment.status = 'COMPLETED'
            assignment.delivered_at = timezone.now()
            if request.FILES.get('proof_image'):
                assignment.proof_image = request.FILES['proof_image']
            assignment.save()
            set_order_status(order, 'DELIVERED')
            messages.success(request, 'Delivery completed.')
        else:
            messages.error(request, 'This action is not available for the current delivery state.')
        return redirect('driver_assignment_detail', assignment_id=assignment.id)
    return render(request, 'drivers_app/assignment_detail.html', {'assignment': assignment})
