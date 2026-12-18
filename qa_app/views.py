from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from core_app.decorators import role_required
from core_app.models import QAProfile, QAReport
from core_app.policies import qa_orders
from django.db import transaction


@login_required
@role_required(['QA'])
def dashboard(request):
    QAProfile.objects.get_or_create(user=request.user)
    orders = qa_orders(request.user)
    return render(request, 'qa_app/dashboard.html', {'orders': orders})


@login_required
@role_required(['QA'])
@transaction.atomic
def order_review(request, order_id):
    orders = qa_orders(request.user)
    if request.method == 'POST':
        orders = orders.select_for_update(of=('self',))
    order = get_object_or_404(orders, id=order_id)
    existing_report = QAReport.objects.filter(order=order).first()
    if request.method == 'POST':
        result = request.POST.get('result', '').strip()
        notes = request.POST.get('notes', '').strip()
        if result not in ['APPROVED', 'PARTIAL', 'REJECTED']:
            messages.error(request, 'Select a valid QA result.')
        else:
            report, created = QAReport.objects.update_or_create(
                order=order,
                defaults={'qa_user': request.user, 'result': result, 'notes': notes}
            )
            if result == 'APPROVED':
                order.status = 'DRIVER_PENDING_ASSIGNMENT'
            elif result == 'PARTIAL':
                order.status = 'QA_PARTIAL'
            else:
                order.status = 'QA_REJECTED'
            order.save(update_fields=['status'])
            messages.success(request, 'QA review submitted successfully.')
            return redirect('qa_dashboard')
    return render(request, 'qa_app/order_review.html', {'order': order, 'existing_report': existing_report})
