from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.shortcuts import get_object_or_404, redirect, render
from core_app.decorators import role_required
from core_app.services import record_audit
from core_app.ordering import cancel_locked_order
from core_app.order_tracking import set_order_status
from django.db import transaction
from core_app.models import AdminActionLog, DeliveryAssignment, Dispute, DriverProfile, Order, QAReport, QAInspectionEvidence, DeliveryEvidence, DeliveryIncident
from core_app.policies import available_drivers
from django.utils import timezone
from drivers_app.views import proof_response
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from qa_app.views import evidence_response


@login_required
@role_required(['ADMIN_STAFF'])
def dashboard(request):
    context = {
        'orders_count': Order.objects.count(),
        'disputes_open': Dispute.objects.filter(status__in=['OPEN', 'IN_REVIEW']).count(),
        'drivers_count': DriverProfile.objects.count(),
        'recent_orders': Order.objects.all()[:8],
    }
    return render(request, 'adminops_app/dashboard.html', context)


@login_required
@role_required(['ADMIN_STAFF'])
def order_list(request):
    status = request.GET.get('status', '').strip()
    orders = Order.objects.all()
    if status:
        orders = orders.filter(status=status)
    return render(request, 'adminops_app/orders.html', {'orders': orders, 'status': status})


@login_required
@role_required(['ADMIN_STAFF'])
@never_cache
@transaction.atomic
def order_detail(request, order_id):
    order = get_object_or_404(Order.objects.select_for_update() if request.method == 'POST' else Order.objects.all(), id=order_id)
    drivers = available_drivers().order_by("username")
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'assign_driver':
            if order.status != 'DRIVER_PENDING_ASSIGNMENT':
                messages.error(request, 'Only orders released after QA packaging can be assigned.')
                return redirect('admin_order_detail', order_id=order.id)
            driver_id = request.POST.get('driver_id', '')
            if not driver_id.isascii() or not driver_id.isdigit() or len(driver_id) > 18:
                messages.error(request, 'Select an active driver.')
                return redirect('admin_order_detail', order_id=order.id)
            profile = DriverProfile.objects.select_for_update().filter(user_id=driver_id, active=True, available=True).first()
            driver = available_drivers().filter(pk=driver_id).first() if profile else None
            if not driver:
                messages.error(request, "Select an active, available driver.")
                return redirect("admin_order_detail", order_id=order.id)
            assignment = DeliveryAssignment.objects.select_for_update().filter(order=order).first()
            if assignment and (assignment.status != "DECLINED" or DeliveryEvidence.objects.filter(assignment=assignment).exists()):
                messages.error(request, "Existing delivery requires operations review before reassignment.")
                return redirect("admin_order_detail", order_id=order.id)
            if assignment is None:
                assignment = DeliveryAssignment(order=order)
            else:
                assignment.dispatch_version += 1
            assignment.driver = driver
            assignment.assigned_by = request.user
            assignment.status = "ASSIGNED"
            assignment.assigned_at = timezone.now()
            assignment.accepted_at = None
            assignment.picked_up_at = None
            assignment.delivered_at = None
            assignment.handoff_recipient = ""
            assignment.save()
            set_order_status(order, 'DRIVER_ASSIGNED')
            AdminActionLog.objects.create(admin_user=request.user, action_type='Assign Driver', target_type='Order', target_id=order.id, details=f'Driver: {driver.username}')
            record_audit(request.user, 'order.driver.assigned', order)
            messages.success(request, 'Driver assigned successfully.')
        elif action == 'cancel_order':
            try:
                with transaction.atomic():
                    cancel_locked_order(order)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('admin_order_detail', order_id=order.id)
            AdminActionLog.objects.create(admin_user=request.user, action_type='Cancel Order', target_type='Order', target_id=order.id)
            record_audit(request.user, 'order.cancelled', order)
            messages.success(request, 'Order cancelled.')
        elif action == 'mark_disputed':
            if order.status in ('CANCELLED', 'DISPUTED'):
                messages.error(request, 'This order cannot be moved to disputed status.')
                return redirect('admin_order_detail', order_id=order.id)
            set_order_status(order, 'DISPUTED')
            AdminActionLog.objects.create(admin_user=request.user, action_type='Mark Disputed', target_type='Order', target_id=order.id)
            record_audit(request.user, 'order.disputed', order)
            messages.success(request, 'Order marked as disputed.')
        return redirect('admin_order_detail', order_id=order.id)
    report = QAReport.objects.filter(order=order).first()
    delivery = DeliveryAssignment.objects.filter(order=order).select_related("driver").first()
    return render(request, 'adminops_app/order_detail.html', {
        'order': order, 'drivers': drivers, 'items': order.items.select_related("product"),
        'qa_report': report, 'qa_photo': bool(report and QAInspectionEvidence.objects.filter(report=report).exists()),
        'delivery': delivery, 'delivery_proof': bool(delivery and DeliveryEvidence.objects.filter(assignment=delivery).exists()),
        'delivery_incidents': DeliveryIncident.objects.filter(assignment__order=order).select_related("driver").order_by("-created_at")[:20],
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def qa_photo(request, order_id):
    # Same authorized operations scope as order_detail.
    return evidence_response(get_object_or_404(Order, pk=order_id))



@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def delivery_proof(request, order_id):
    return proof_response(get_object_or_404(DeliveryAssignment, order_id=order_id, status="COMPLETED"))


@login_required
@role_required(['ADMIN_STAFF'])
def user_list(request):
    users = User.objects.select_related('profile').all()
    return render(request, 'adminops_app/users.html', {'users': users})


@login_required
@role_required(['ADMIN_STAFF'])
@transaction.atomic
def dispute_list(request):
    disputes = Dispute.objects.select_related('order', 'opened_by').all()
    if request.method == 'POST':
        dispute_id = request.POST.get('dispute_id')
        status = request.POST.get('status')
        resolution_notes = request.POST.get('resolution_notes', '').strip()
        if status not in dict(Dispute.STATUS_CHOICES):
            messages.error(request, 'Invalid dispute status.')
            return redirect('admin_disputes')
        dispute = get_object_or_404(Dispute.objects.select_for_update(), id=dispute_id)
        dispute.status = status
        dispute.resolution_notes = resolution_notes
        dispute.save()
        AdminActionLog.objects.create(admin_user=request.user, action_type='Resolve Dispute', target_type='Dispute', target_id=dispute.id, details=status)
        record_audit(request.user, 'dispute.updated', dispute)
        messages.success(request, 'Dispute updated successfully.')
        return redirect('admin_disputes')
    return render(request, 'adminops_app/disputes.html', {'disputes': disputes})


