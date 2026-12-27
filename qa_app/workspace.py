"""Regional inspection/packaging read models; private per-actor completed history."""
from datetime import timedelta
from django.db.models import Count, Q, Exists, OuterRef, F
from core_app.models import OrderItem
from django.utils import timezone
from core_app.policies import qa_orders, qa_region_orders


def packaging_orders(user):
    items = OrderItem.objects.filter(order_id=OuterRef("pk"))
    invalid = items.filter(Q(qty_approved__isnull=True) | ~Q(qty_approved=F("qty_requested")) |
                           Q(qty_requested__lte=0) | ~Q(qa_condition="PASS"))
    return qa_region_orders(user).filter(fulfillment_version=0).filter(
        status="QA_APPROVED", qareport__result="APPROVED", qareport__packed_at__isnull=True
    ).filter(Exists(items), ~Exists(invalid))


def completed_orders(user):
    return qa_region_orders(user).filter(fulfillment_version=0).filter(
        Q(qareport__qa_user=user) | Q(qareport__packed_by=user)
    )


def visible_orders(user):
    return qa_region_orders(user).filter(fulfillment_version=0).filter(
        Q(pk__in=qa_orders(user).values("pk")) |
        Q(pk__in=packaging_orders(user).values("pk")) |
        Q(pk__in=completed_orders(user).values("pk"))
    )


def queue(user, status, query):
    if status == "pack":
        orders = packaging_orders(user)
    elif status == "history":
        orders = completed_orders(user)
    elif status == "exceptions":
        orders = completed_orders(user).filter(qareport__result__in=("PARTIAL", "REJECTED"))
    else:
        orders = qa_orders(user).filter(fulfillment_version=0)
    if query:
        orders = orders.filter(Q(market__name__icontains=query) |
                               (Q(pk=int(query)) if query.isascii() and query.isdigit() and len(query) <= 18 else Q(pk__isnull=True)))
    return orders.select_related("market", "qareport").annotate(
        item_count=Count("items"), seller_count=Count("items__seller", distinct=True)
    ).order_by(*(["created_at", "pk"] if status in ("inspect", "pack") else ["-qareport__created_at", "-pk"]))


def metrics(user):
    recent = completed_orders(user).filter(qareport__qa_user=user, qareport__created_at__gte=timezone.now()-timedelta(days=7))
    return {
        "inspect": qa_orders(user).filter(fulfillment_version=0).count(), "pack": packaging_orders(user).count(),
        "recent": recent.count(),
        "exceptions": recent.filter(qareport__result__in=("PARTIAL", "REJECTED")).count(),
    }
