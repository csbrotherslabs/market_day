"""Seller-only read models. Values are quoted merchandise, not settlements."""
from datetime import timedelta
from decimal import Decimal
from django.db.models import Case, Count, DecimalField, Exists, F, OuterRef, Prefetch, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce
from django.core.paginator import Paginator
from django.utils import timezone
from core_app.models import Product, Order, OrderItem, SellerStore, SellerOrder
from core_app.measurements import RULES, measurement
from core_app.inventory import pending_reservations
from core_app.discovery import effective_price_expression

OPEN = ("CREATED", "SELLER_CONFIRMED")
EXCEPTIONS = ("QA_PARTIAL", "QA_REJECTED", "DISPUTED")
SELLER_ORDER_FILTERS = {"all": "All orders", "incoming": "New", "preparing": "Preparing",
                        "handed-off": "Ready / handed off", "issues": "Needs review",
                        "delivered": "Delivered", "cancelled": "Cancelled"}
MONEY = DecimalField(max_digits=20, decimal_places=2)
QUANTITY = DecimalField(max_digits=13, decimal_places=3)


def inventory(seller):
    minimum = Case(
        When(unit="kg", catalog__code__in=("plantain", "rice"), then=Value(measurement("kg", "rice").minimum)),
        *[When(unit=unit, then=Value(rule.minimum)) for unit, rule in RULES.items()],
        default=Value(Decimal("1")), output_field=QUANTITY,
    )
    return Product.objects.filter(seller=seller).annotate(
        purchase_minimum=minimum,
    ).annotate(stock_state=Case(
        When(active=False, then=Value("Inactive")),
        When(available_qty__lt=F("purchase_minimum"), then=Value("Out of stock")),
        When(available_qty__lte=F("purchase_minimum") * 4, then=Value("Low stock")),
        default=Value("In stock"),
    ))


def stock_metrics(products):
    counts = products.aggregate(
        total=Count("pk"), active_count=Count("pk", filter=Q(active=True)),
        low=Count("pk", filter=Q(stock_state="Low stock")),
        out=Count("pk", filter=Q(stock_state="Out of stock")),
        inactive=Count("pk", filter=Q(active=False)),
        discounted=Count("pk", filter=Q(active=True, discount_price__gte=0, discount_price__lt=F("price"))),
        unmapped=Count("pk", filter=Q(catalog__isnull=True)),
    )
    counts["active"] = counts.pop("active_count")
    return counts


def orders_for(seller):
    group = SellerOrder.objects.filter(order_id=OuterRef("pk"), seller=seller)
    return Order.objects.filter(items__seller=seller).annotate(
        seller_group_id=Subquery(group.values("pk")[:1]),
        seller_group_stage=Subquery(group.values("stage")[:1]),
        own_value=Coalesce(Subquery(group.values("subtotal")[:1], output_field=MONEY),
            Sum("items__line_total"), Value(Decimal("0")), output_field=MONEY),
        own_count=Count("items"),
        pending=Count("items", filter=Q(items__seller_stage="PENDING")),
        confirmed=Count("items", filter=Q(items__seller_stage="CONFIRMED")),
    ).order_by("-created_at", "-pk")


def seller_order_filters(orders, status):
    # Use modern group status, falling back to line stage only for genuinely historical orders.
    legacy = Q(seller_decomposition_version=0)
    modern = Q(seller_decomposition_version=1)
    if status == "incoming":
        return orders.filter(status__in=OPEN).filter(
            Q(modern, seller_group_stage="PENDING") | Q(legacy, pending__gt=0))
    if status == "preparing":
        return orders.filter(status__in=OPEN).filter(
            Q(modern, seller_group_stage="CONFIRMED") | Q(legacy, pending=0, confirmed__gt=0))
    if status == "handed-off":
        return orders.exclude(status__in=(*EXCEPTIONS, "CANCELLED", "DELIVERED")).filter(
            Q(modern, seller_group_stage="READY") | Q(legacy, pending=0, confirmed=0))
    if status == "issues":
        return orders.filter(Q(status__in=EXCEPTIONS) | Q(modern, seller_group_id__isnull=True))
    if status == "delivered":
        return orders.filter(status="DELIVERED")
    if status == "cancelled":
        return orders.filter(status="CANCELLED")
    return orders


def search_seller_orders(orders, seller, search):
    if not search:
        return orders
    # Never match a rival's item, shop, group identifier, or buyer contact details.
    matching = OrderItem.objects.filter(order_id=OuterRef("pk"), seller=seller).filter(
        Q(product_name_snapshot__icontains=search) | Q(store_name_snapshot__icontains=search) |
        Q(product_name_snapshot="", product__name__icontains=search))
    predicate = Q(Exists(matching))
    number = search.removeprefix("#").strip()
    if number.isascii() and number.isdigit() and len(number) <= 18:
        predicate |= Q(pk=int(number)) | Q(seller_group_id=int(number))
    return orders.filter(predicate)


def seller_order_previews(orders, seller):
    preview = OrderItem.objects.filter(seller=seller).select_related("product__catalog").order_by("pk")[:2]
    return orders.prefetch_related(Prefetch("items", queryset=preview, to_attr="own_preview_items"))


def order_queue_metrics(orders):
    return {
        "incoming": seller_order_filters(orders, "incoming").count(),
        "preparing": seller_order_filters(orders, "preparing").count(),
        "ready": seller_order_filters(orders, "handed-off").count(),
        "issues": seller_order_filters(orders, "issues").count(),
    }


def order_metrics(orders):
    delivered = orders.filter(status="DELIVERED", created_at__gte=timezone.now()-timedelta(days=30))
    return {**order_queue_metrics(orders),
        "delivered": delivered.aggregate(count=Count("pk"), value=Coalesce(Sum("own_value"), Value(Decimal("0")), output_field=MONEY)),
    }


def stores_for(seller):
    return SellerStore.objects.filter(seller=seller).select_related("market").annotate(
        product_count=Count("products", filter=Q(products__seller=seller)),
    ).order_by("name", "pk")


def page_context(request, queryset, size=20):
    page = Paginator(queryset, size).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return {"page": page, "page_query": params.urlencode()}


def commercial_inventory(products):
    # Only aggregate recorded positive reservations with matching owner and unit.
    pending = pending_reservations(product_id=OuterRef("pk"), seller_id=OuterRef("seller_id"))
    matching = pending.filter(unit_snapshot=OuterRef("unit")).order_by().values("product_id").annotate(
        total=Sum("reserved_qty")).values("total")
    return products.annotate(
        current_price=effective_price_expression(),
        reserved=Coalesce(Subquery(matching, output_field=QUANTITY), Value(Decimal("0")), output_field=QUANTITY),
        reservation_review=Exists(pending.exclude(unit_snapshot=OuterRef("unit"))),
    )


def history_context(product):
    # Actual observed rows only; chart scales are local to this offer and unit.
    prices = list(product.price_events.filter(seller_id_snapshot=product.seller_id, unit=product.unit, currency="GHS")[:10])
    movements = list(product.stock_movements.filter(seller_id_snapshot=product.seller_id, unit=product.unit)[:10])
    return {
        "price_events": prices, "stock_movements": movements,
        "price_chart_max": max([Decimal("0.01"), *(event.after_price for event in prices)]),
        "stock_chart_max": max([Decimal("0.001"), *(event.after_qty for event in movements)]),
    }
