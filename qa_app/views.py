from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from core_app.decorators import role_required
from core_app.models import QAProfile, QAReport, OrderItem
from core_app.services import record_audit
from core_app.order_tracking import set_order_status
from core_app.measurements import inventory_quantity, Measurement, measurement
from decimal import Decimal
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
    items = list(order.items.select_related("product"))
    existing_report = QAReport.objects.filter(order=order).first()
    if request.method == 'POST':
        result = request.POST.get('result', '').strip()
        notes = request.POST.get('notes', '').strip()
        if result not in ['APPROVED', 'PARTIAL', 'REJECTED']:
            messages.error(request, 'Select a valid QA result.')
        else:
            try:
                if not items:
                    raise ValueError("Order has no items to inspect.")
                amounts = []
                for item in items:
                    unit = item.unit_snapshot
                    rule = measurement(unit) if unit in ("kg", "litre", "piece") else Measurement(unit, Decimal("1"), Decimal("1"))
                    raw = request.POST.get(f"approved_{item.pk}")
                    # Legacy orders retain unknown units; no conversion or inference.
                    amount = inventory_quantity(raw, rule)
                    if amount > item.qty_requested:
                        raise ValueError("Approved quantity cannot exceed requested quantity.")
                    amounts.append(amount)
                expected = ("APPROVED" if all(a == i.qty_requested for a, i in zip(amounts, items))
                            else "REJECTED" if all(a == 0 for a in amounts) else "PARTIAL")
                if result != expected:
                    raise ValueError("Decision must match the approved quantities.")
            except ValueError as exc:
                messages.error(request, str(exc))
                return render(request, "qa_app/order_review.html", {"order": order, "items": items, "existing_report": existing_report})
            for item, amount in zip(items, amounts):
                item.qty_approved = amount
            OrderItem.objects.bulk_update(items, ["qty_approved"])
            report, created = QAReport.objects.update_or_create(
                order=order,
                defaults={'qa_user': request.user, 'result': result, 'notes': notes}
            )
            if result == 'APPROVED':
                set_order_status(order, 'DRIVER_PENDING_ASSIGNMENT')
            elif result == 'PARTIAL':
                set_order_status(order, 'QA_PARTIAL')
            else:
                set_order_status(order, 'QA_REJECTED')
            record_audit(request.user, 'order.qa.measured', order)
            messages.success(request, 'QA review submitted successfully.')
            return redirect('qa_dashboard')
    return render(request, 'qa_app/order_review.html', {'order': order, 'items': items, 'existing_report': existing_report})


