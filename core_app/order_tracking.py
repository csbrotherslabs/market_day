"""Transactional, customer-safe order status recording."""
from core_app.models import Order, OrderTrackingEvent


def record_order_created(order):
    OrderTrackingEvent.objects.create(order=order, status=order.status)


def set_order_status(order, status):
    """Call inside an atomic command holding the order row lock (or on a new row)."""
    if status not in dict(Order.STATUS_CHOICES):
        raise ValueError("Unknown order status.")
    if order.status == status:
        return False
    order.status = status
    order.save(update_fields=["status", "updated_at"])
    OrderTrackingEvent.objects.create(order=order, status=status)
    return True
