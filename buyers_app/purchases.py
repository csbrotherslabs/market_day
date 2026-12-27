"""Owner-scoped, bounded read models for the post-purchase experience."""
from django.db.models import Count, Exists, OuterRef, Prefetch, Q
from core_app.models import Dispute, Order, OrderItem, OrderTrackingEvent, Rating
from core_app.policies import buyer_orders
from core_app.seller_orders import groups_consistent

ACTIVE = ("CREATED", "SELLER_CONFIRMED", "QA_PENDING", "QA_APPROVED", "DRIVER_PENDING_ASSIGNMENT", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY")
ISSUES = ("QA_PARTIAL", "QA_REJECTED", "DISPUTED")
OPEN_CASE = ("OPEN", "IN_REVIEW")
CANCELLATION = "Cancellation request"
FILTERS = {"all": "All orders", "active": "In progress", "delivered": "Delivered",
           "issues": "Needs attention", "cancelled": "Cancelled"}
LABELS = {
    "CREATED": ("Order placed", "Awaiting seller confirmation."),
    "SELLER_CONFIRMED": ("Seller confirmed", "The sellers are preparing your order."),
    "QA_PENDING": ("Quality check", "Your products are awaiting inspection."),
    "QA_APPROVED": ("Quality check completed", "Your products passed inspection and await packaging."),
    "DRIVER_PENDING_ASSIGNMENT": ("Awaiting driver", "A driver has not been confirmed yet."),
    "DRIVER_ASSIGNED": ("Driver assigned", "Delivery is being coordinated."),
    "OUT_FOR_DELIVERY": ("Out for delivery", "Your order is on its way."),
    "DELIVERED": ("Delivered", "Delivery has been recorded as complete."),
    "QA_PARTIAL": ("Partial approval", "Some products require additional review."),
    "QA_REJECTED": ("Quality issue", "The order requires additional review."),
    "CANCELLED": ("Cancelled", "This order was cancelled."),
    "DISPUTED": ("Order under review", "Operations needs to review this order."),
}


def own_orders(user):
    return buyer_orders(user)


# These are display phases, not transitions or estimated completion times.
PHASES = (
    ("placed", "Placed", ("CREATED",)),
    ("preparation", "Preparation", ("SELLER_CONFIRMED",)),
    ("quality", "Quality check", ("QA_PENDING", "QA_APPROVED", "QA_PARTIAL", "QA_REJECTED")),
    ("delivery", "Delivery", ("DRIVER_PENDING_ASSIGNMENT", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY")),
    ("delivered", "Delivered", ("DELIVERED",)),
)


def observed_progress(status, events, *, observed_statuses=None):
    """Only recorded milestones are marked observed; legacy gaps remain unknown."""
    seen = set(observed_statuses) if observed_statuses is not None else {event.status for event in events}
    return [
        {"key": key, "label": label, "current": status in states,
         "observed": bool(seen.intersection(states))}
        for key, label, states in PHASES
    ]


def with_case_flags(queryset, user):
    cases = Dispute.objects.filter(order_id=OuterRef("pk"), opened_by=user, status__in=OPEN_CASE)
    return queryset.annotate(has_open_case=Exists(cases),
                             has_cancellation_request=Exists(cases.filter(category=CANCELLATION)))


def with_previews(queryset):
    preview = OrderItem.objects.select_related("product__catalog").order_by("pk")[:3]
    return queryset.select_related("market").annotate(item_count=Count("items"), group_count=Count("items__seller_order", distinct=True)).prefetch_related(
        Prefetch("items", queryset=preview, to_attr="preview_items")).order_by("-created_at", "-pk")


def history_query(user, selected, search):
    qs = with_case_flags(own_orders(user), user)
    if selected == "active":
        qs = qs.filter(status__in=ACTIVE)
    elif selected == "delivered":
        qs = qs.filter(status="DELIVERED")
    elif selected == "issues":
        qs = qs.filter(Q(status__in=ISSUES) | Q(has_open_case=True))
    elif selected == "cancelled":
        qs = qs.filter(status="CANCELLED")
    if search:
        query = Q(market__name__icontains=search) | Q(Exists(OrderItem.objects.filter(
            order_id=OuterRef("pk")).filter(
                Q(product_name_snapshot__icontains=search) | Q(store_name_snapshot__icontains=search) |
                Q(product_name_snapshot="", product__name__icontains=search))))
        number = search.removeprefix("#").strip()
        if number.isascii() and number.isdigit() and len(number) <= 18:
            query |= Q(pk=int(number))
        qs = qs.filter(query)
    return with_previews(qs)


def account_context(user):
    base = with_case_flags(own_orders(user), user)
    counts = base.aggregate(total=Count("pk"), active=Count("pk", filter=Q(status__in=ACTIVE)),
                            delivered=Count("pk", filter=Q(status="DELIVERED")),
                            issues=Count("pk", filter=Q(status__in=ISSUES) | Q(has_open_case=True)))
    return {"counts": counts, "orders": with_previews(base)[:5],
            "active_order": base.filter(status__in=ACTIVE).select_related("market").order_by("-created_at", "-pk").first(),
            "updates": OrderTrackingEvent.objects.filter(order_id__in=base.values("pk")).select_related("order")[:6],
            "open_cases": Dispute.objects.filter(order_id__in=base.values("pk"), opened_by=user, status__in=OPEN_CASE).select_related("order")[:5]}


def detail_context(order, user):
    cases = list(Dispute.objects.filter(order=order, opened_by=user).order_by("-created_at", "-pk")[:20])
    active_cases = Dispute.objects.filter(order=order, opened_by=user, status__in=OPEN_CASE)
    cancellation_pending = active_cases.filter(category=CANCELLATION).exists()
    rating = Rating.objects.filter(order=order, buyer=user).order_by("-created_at", "-pk").first()
    title, description = LABELS.get(order.status, (order.get_status_display(), "Review the recorded order status."))
    events = list(order.tracking_events.all()[:30])
    # A long sequence of assignment/decline events can push creation out of
    # the 30-event timeline; retain its observed phase without loading all rows.
    observed_statuses = (order.tracking_events.order_by().filter(status__in=dict(Order.STATUS_CHOICES))
                         .values_list("status", flat=True).distinct() if len(events) == 30 else None)
    timeline = [{"title": LABELS.get(event.status, (event.get_status_display(), ""))[0],
                 "time": event.created_at} for event in events]
    seller_groups = []
    items = list(order.items.all())
    if order.seller_decomposition_version:
        groups = list(order.seller_orders.all())
        if groups_consistent(order, groups, items, quote=order.checkout_quote):
            members_by_group = {}
            for item in items:
                members_by_group.setdefault(item.seller_order_id, []).append(item)
            for group in groups:
                members = members_by_group[group.pk]
                seller_groups.append({"group": group, "items": members,
                    "stores": sorted({item.store_name_snapshot for item in members if item.store_name_snapshot})})
    ready_count = sum(entry["group"].stage == "READY" for entry in seller_groups)
    return {"order": order, "seller_groups": seller_groups, "recorded_items": items,
            "ready_count": ready_count, "status_title": title, "status_description": description,
            "progress": observed_progress(order.status, events, observed_statuses=observed_statuses), "latest_event": events[0] if events else None,
            "is_exception": order.status in ISSUES, "is_cancelled": order.status == "CANCELLED",
            "timeline": timeline, "cases": cases, "rating": rating,
            "cancellation_pending": cancellation_pending,
            "can_cancel_request": order.status in ("CREATED", "SELLER_CONFIRMED") and not cancellation_pending,
            "can_dispute": not active_cases.exclude(category=CANCELLATION).exists(),
            "can_rate": order.status == "DELIVERED" and not rating}
