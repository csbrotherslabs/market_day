"""Bounded operations read models. No pricing or settlement mutation."""
from datetime import timedelta
from decimal import Decimal
from django.db.models import Count, Q, Sum, Value, Prefetch, Exists, OuterRef
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.core.paginator import Paginator
from django.contrib.auth.models import User
from core_app.models import (Order, Dispute, Market, SellerStore, CatalogProduct, Product,
                             Profile, QAProfile, DeliveryAssignment, DeliveryIncident, AuditEvent, PersonnelApplication)
from core_app.policies import available_drivers
from core_app.grants import live_grants
from core_app.models import RoleGrant

QUEUES = {
    "seller": ("CREATED", "SELLER_CONFIRMED"),
    "inspection": ("QA_PENDING",),
    "packaging": ("QA_APPROVED",),
    "dispatch": ("DRIVER_PENDING_ASSIGNMENT",),
    "delivery": ("DRIVER_ASSIGNED", "OUT_FOR_DELIVERY"),
    "exceptions": ("QA_PARTIAL", "QA_REJECTED", "DISPUTED"),
}


def numeric_id(value):
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 18 else None


def page_context(request, queryset, size=20):
    page = Paginator(queryset, size).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return {"page": page, "page_query": params.urlencode()}


def order_rows(query="", status="", queue="", buyer_id=None):
    rows = Order.objects.select_related("market", "buyer").defer(
        "delivery_address", "delivery_phone", "delivery_landmark", "buyer__password", "buyer__email"
    ).annotate(item_count=Count("items")).order_by("-created_at", "-pk")
    if buyer_id is not None:
        rows = rows.filter(buyer_id=buyer_id)
    if status in dict(Order.STATUS_CHOICES):
        rows = rows.filter(status=status)
    if queue in QUEUES:
        rows = rows.filter(status__in=QUEUES[queue])
    if query:
        rows = rows.filter(Q(pk=numeric_id(query)) | Q(market__name__icontains=query) | Q(buyer__username__icontains=query))
    return rows


def overview(actor):
    from core_app import operations_policy as ops
    orders = ops.scoped(Order.objects.all(), actor, "ORDER_READ") if ops.has(actor, "ORDER_READ") else Order.objects.none()
    markets = ops.markets(actor, "MARKET_READ") if ops.has(actor, "MARKET_READ") else Market.objects.none()
    cases = ops.scoped(Dispute.objects.all(), actor, "CASE_READ", "order__market_id") if ops.has(actor, "CASE_READ") else Dispute.objects.none()
    by_status = dict(orders.values_list("status").annotate(count=Count("pk")))
    queues = [{"key": key, "count": sum(by_status.get(s, 0) for s in states)}
              for key, states in QUEUES.items()]
    recent = orders.filter(created_at__gte=timezone.now()-timedelta(days=7))
    delivered = recent.filter(status="DELIVERED").aggregate(
        count=Count("pk"), value=Coalesce(Sum("total"), Value(Decimal("0")), output_field=Order._meta.get_field("total"))
    )
    return {
        "orders": sum(by_status.values()), "queues": queues,
        "open_cases": cases.filter(status__in=("OPEN","IN_REVIEW")).count(),
        "available_drivers": available_drivers().count() if ops.legacy(actor) else (available_drivers().filter(pk__in=PersonnelApplication.objects.filter(role="DRIVER",status="APPROVED",market_id__in=ops.markets(actor,"PEOPLE_READ").values("pk"),grant__source="APPROVED",grant__status="ACTIVE").values("user_id")).count() if ops.has(actor,"PEOPLE_READ") else 0),
        "active_markets": markets.filter(active=True).count(),
        "active_stores": SellerStore.objects.filter(active=True, market_id__in=markets.values("pk")).count() if not ops.legacy(actor) else SellerStore.objects.filter(active=True).count(),
        "catalog_review": CatalogProduct.objects.exclude(image="").filter(image_approved=False).count() if ops.has(actor, "CATALOG_READ") else 0,
        "delivered": delivered,
    }


def directory_rows(section, query, status, market=None, store=None, catalog=None):
    if section == "markets":
        rows = Market.objects.annotate(store_count=Count("seller_stores")).order_by("name","pk")
        if query:
            rows = rows.filter(Q(name__icontains=query)|Q(city__icontains=query)|Q(region__icontains=query))
    elif section == "stores":
        rows = SellerStore.objects.select_related("seller__user","market").annotate(offer_count=Count("products")).order_by("name","pk")
        if market is not None:
            rows = rows.filter(market_id=market)
        if query:
            rows = rows.filter(Q(name__icontains=query)|Q(seller__user__username__icontains=query)|Q(market__name__icontains=query))
    elif section == "offers":
        rows = Product.objects.select_related("catalog","store__market","seller__user","category").order_by("name","pk")
        if store is not None:
            rows = rows.filter(store_id=store)
        if catalog is not None:
            rows = rows.filter(catalog_id=catalog)
        if query:
            rows = rows.filter(Q(name__icontains=query)|Q(catalog__code__icontains=query)|Q(store__name__icontains=query)|Q(seller__user__username__icontains=query))
    else:
        rows = CatalogProduct.objects.select_related("category").annotate(offer_count=Count("offers")).order_by("name","pk")
        if query:
            rows = rows.filter(Q(name__icontains=query)|Q(code__icontains=query)|Q(category__name__icontains=query))
        if status == "pending":
            return rows.exclude(image="").filter(image_approved=False)
        if status == "missing":
            return rows.filter(image="")
        if status == "approved":
            return rows.filter(image_approved=True).exclude(image="")
    if status in ("active","inactive"):
        rows = rows.filter(active=status=="active")
    return rows


def people_rows(role, query, status):
    rows = User.objects.select_related("profile","sellerprofile","driverprofile","qaprofile").defer(
        "password","email","profile__phone","profile__current_latitude","profile__current_longitude","driverprofile__license_id"
    ).annotate(can_drive=Exists(live_grants().filter(user_id=OuterRef("pk"), role="DRIVER"))).prefetch_related(Prefetch("role_grants", queryset=live_grants().exclude(role="DJANGO_ADMIN").order_by("role"), to_attr="active_grants")).order_by("username","pk")
    if role in dict(Profile.ROLE_CHOICES):
        rows = rows.filter(pk__in=RoleGrant.objects.filter(role=role, revoked_at__isnull=True).values("user_id"))
    if query:
        rows = rows.filter(Q(username__icontains=query)|Q(first_name__icontains=query)|Q(last_name__icontains=query))
    if status in ("active","inactive"):
        rows = rows.filter(is_active=status=="active")
    elif status=="available":
        rows = rows.filter(pk__in=available_drivers().values("pk"))
    return rows


def case_rows(query, status):
    rows = Dispute.objects.select_related("order","opened_by").defer(
        "order__delivery_address","order__delivery_phone","order__delivery_landmark","opened_by__password","opened_by__email"
    ).order_by("-created_at","-pk")
    if status == "open":
        rows = rows.filter(status__in=("OPEN","IN_REVIEW"))
    elif status in dict(Dispute.STATUS_CHOICES):
        rows = rows.filter(status=status)
    if query:
        rows = rows.filter(Q(order_id=numeric_id(query))|Q(category__icontains=query))
    return rows


def audit_rows(query, target):
    rows = AuditEvent.objects.select_related("actor").defer("actor__password","actor__email").order_by("-created_at","-pk")
    if query:
        rows = rows.filter(Q(action__icontains=query)|Q(target_id__iexact=query)|Q(actor__username__icontains=query))
    if target:
        rows = rows.filter(target_type=target)
    return rows
