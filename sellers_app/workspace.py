"""Seller-only read models. Values are quoted merchandise, not settlements."""
from datetime import timedelta
from decimal import Decimal
from django.db.models import Case, Count, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.core.paginator import Paginator
from django.utils import timezone
from core_app.models import Product, Order, SellerStore
from core_app.measurements import RULES, measurement

OPEN = ("CREATED", "SELLER_CONFIRMED")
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
    )
    counts["active"] = counts.pop("active_count")
    return counts


def orders_for(seller):
    return Order.objects.filter(items__seller=seller).annotate(
        own_value=Coalesce(Sum("items__line_total"), Value(Decimal("0")), output_field=MONEY),
        own_count=Count("items"),
        pending=Count("items", filter=Q(items__seller_stage="PENDING")),
        confirmed=Count("items", filter=Q(items__seller_stage="CONFIRMED")),
    ).order_by("-created_at", "-pk")


def order_metrics(orders):
    delivered = orders.filter(status="DELIVERED", created_at__gte=timezone.now()-timedelta(days=30))
    return {
        "incoming": orders.filter(status__in=OPEN, pending__gt=0).count(),
        "preparing": orders.filter(status__in=OPEN, pending=0, confirmed__gt=0).count(),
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
