"""Synthetic seller PWA services. No provider or financial execution authority."""

import re
from datetime import timedelta
from decimal import Decimal
from uuid import UUID
from types import MappingProxyType

from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.db.models import Sum, Count, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from sellers_app import workspace
from core_app import inventory, services, ordering, policies, measurements
from core_app.catalog_policy import eligible_catalog, eligible_stores
from core_app.intelligence import notifications as intelligence
from core_app.intelligence.collection import ACCRA
from core_app.models import (
    SellerOrder,
    Order,
    OrderItem,
    MarketBriefingPreference,
    AuditEvent,
    SettlementLine,
)
from core_app.payments import reports
from . import tools, context, execution as engine
from .config import enabled
from .context import require

STOCK = ("add", "damage", "correct", "reconcile")
ORDERS = ("accept", "ready", "exception")
FIELDS = MappingProxyType(
    {
        "price": ("offer", "unit", "currency", "before", "after", "effective"),
        "availability": ("offer", "active"),
        **{name: ("offer", "unit", "quantity") for name in STOCK},
        "accept": ("group",),
        "ready": ("group",),
        "exception": ("group", "item", "reason"),
    }
)


def _gate(request, action):
    require(
        enabled()
        and settings.MD12_SYNTHETIC is True
        and connection.vendor == "postgresql"
        and type(settings.MD12_SUSPEND) is tuple
        and "seller" not in settings.MD12_SUSPEND
        and "seller." + action not in settings.MD12_SUSPEND
    )
    user, grant = tools.owner(request.user, "pwa")
    require(
        grant.role == "SELLER"
        and request.session.get(SESSION_KEY) == str(user.pk)
        and Session.objects.filter(
            pk=request.session.session_key, expire_date__gt=timezone.now()
        ).exists()
    )
    return user


def _stores(user):
    return policies.seller_stores(user).filter(pk__in=eligible_stores().values("pk"))


@transaction.atomic
def select(request, store_id=None):
    user = _gate(request, "select")
    stores = _stores(user).order_by("pk")
    if store_id is None:
        options = list(stores.values("id", "name", "market_id"))
        require(options)
        if len(options) > 1:
            return {"choose_store": options}
        store_id = options[0]["id"]
    require(type(store_id) is int)
    store = stores.filter(pk=store_id).first()
    require(store)
    return context.start(
        request.user, "pwa", dict(store=store.pk, market=store.market_id)
    )


def _scope(request, conversation, action):
    user = _gate(request, action)
    row, grant, refs = tools._scope(request.user, "pwa", conversation, request.session)
    require("store" in refs)
    snapshot = tools._snapshot(tools.resolve("store.read", role="SELLER"), refs, grant)
    _, live, current = tools._scope(request.user, "pwa", conversation, request.session)
    require(live.pk == grant.pk and current == refs)
    store = (
        _stores(user)
        .select_related("seller")
        .filter(pk=refs["store"], market_id=refs["market"])
        .first()
    )
    require(store)
    return (
        user,
        store,
        engine._hash(
            [
                "seller.v1",
                context.binding(row, live, "pwa"),
                refs,
                snapshot,
                request.session.session_key,
            ]
        ),
    )


def _products(store):
    return workspace.commercial_inventory(
        workspace.inventory(store.seller).filter(store=store)
    ).select_related("catalog", "category")


@transaction.atomic
def catalog(request, conversation, query="", description=""):
    _, store, _ = _scope(request, conversation, "catalog")
    require(
        type(query) is str
        and len(query) <= 100
        and type(description) is str
        and len(description) <= 1000
    )
    existing = set(_products(store).values_list("catalog_id", flat=True))
    return [
        dict(
            catalog=p.pk,
            category=p.category.name,
            name=p.name,
            unit=p.unit,
            image=p.image.name if p.image_approved and p.image else None,
            description=description.strip(),
            duplicate=p.pk in existing,
            available=False,
            eligible=p.pk not in existing,
        )
        for p in eligible_catalog()
        .select_related("category")
        .filter(name__icontains=query)
        .order_by("name", "pk")[:100]
    ]


def _stock(p):
    return dict(
        offer=p.pk,
        name=p.name,
        unit=p.unit,
        available=p.available_qty,
        reserved=p.reserved,
        review=p.reservation_review,
        state=p.stock_state,
        active=p.active,
        revision=p.stock_revision,
    )


@transaction.atomic
def stock(request, conversation):
    _, store, _ = _scope(request, conversation, "stock")
    return [_stock(p) for p in _products(store).order_by("pk")]


def _references(user, store):
    if not intelligence.enabled():
        return []
    allowed = set(
        _products(store)
        .filter(
            active=True,
            is_wholesale=False,
            catalog__active=True,
            catalog__category__active=True,
        )
        .values_list("catalog__code", "unit")
    )
    return [
        r
        for r in intelligence.seller_insights(user)
        if r["point"].market_id == store.market_id
        and (r["point"].product, r["point"].unit) in allowed
        and r["point"].expires > timezone.now()
    ]


@transaction.atomic
def detail(request, conversation, offer):
    user, store, _ = _scope(request, conversation, "detail")
    require(type(offer) is int)
    p = _products(store).filter(pk=offer).first()
    require(p)
    filters = dict(
        seller_id_snapshot=store.seller_id,
        store_id_snapshot=store.pk,
        market_id_snapshot=store.market_id,
        unit=p.unit,
    )
    history = list(
        p.price_events.filter(**filters, currency="GHS").values(
            "revision", "before_price", "after_price", "after_discount"
        )[:20]
    )
    movements = list(
        p.stock_movements.filter(**filters).values(
            "revision", "kind", "before_qty", "after_qty"
        )[:20]
    )
    references = []
    if p.catalog_id and not p.is_wholesale and p.active and p.catalog.unit == p.unit:
        for row in _references(user, store):
            point = row["point"]
            if (
                point.product == p.catalog.code
                and point.unit == p.unit
                and point.expires > timezone.now()
            ):
                references.append(
                    dict(
                        reference=point,
                        movement=row["change"],
                        difference=p.current_price - point.ghs,
                    )
                )
    return dict(
        stock=_stock(p),
        movements=movements,
        history=history,
        price=p.price,
        effective=p.current_price,
        currency="GHS",
        references=references,
        reference_status="published" if references else "insufficient verified data",
    )


def _groups(store):
    # MD4 transitions operate on the entire seller group. Never act across stores.
    return (
        SellerOrder.objects.filter(
            seller=store.seller,
            order__market_id=store.market_id,
            items__store_id_snapshot=store.pk,
        )
        .exclude(
            pk__in=OrderItem.objects.exclude(
                store_id_snapshot=store.pk, seller_id=store.seller_id
            )
            .values("seller_order_id")
            .filter(seller_order_id__isnull=False)
        )
        .distinct()
    )


def _group_view(group):
    return dict(
        group=group.pk,
        stage=group.stage,
        status=group.order.status,
        revision=group.order.lifecycle_revision,
        items=list(
            group.items.order_by("pk").values(
                "id",
                "product_name_snapshot",
                "unit_snapshot",
                "qty_requested",
                "seller_stage",
            )
        ),
    )


@transaction.atomic
def orders(request, conversation):
    _, store, _ = _scope(request, conversation, "orders")
    return [
        _group_view(g)
        for g in _groups(store)
        .select_related("order")
        .filter(stage__in=["PENDING", "CONFIRMED"])
        .order_by("pk")
    ]


def _sales(store, day):
    # Sales count this store's own quoted lines, including split seller groups.
    lines = OrderItem.objects.filter(
        seller=store.seller,
        store_id_snapshot=store.pk,
        order__market_id=store.market_id,
        seller_order__seller=store.seller,
        seller_order__created_at__date=day,
    ).exclude(seller_order__stage="CANCELLED")
    result = lines.aggregate(
        orders=Count("order_id", distinct=True),
        completed=Count("order_id", distinct=True, filter=Q(order__status="DELIVERED")),
        pending=Count(
            "order_id",
            distinct=True,
            filter=Q(seller_order__stage__in=["PENDING", "CONFIRMED"]),
        ),
        gmv=Sum("line_total", default=Decimal(0)),
    )
    return dict(day=day, currency="GHS", **result)


def _statement(line):
    deduction = None
    if line.batch.state == "posted":
        fee = (
            SettlementLine.objects.filter(
                batch=line.batch, seller_order_id=line.seller_order_id, kind="fee"
            ).aggregate(total=Sum("amount_minor"))["total"]
            or 0
        )
        if reports.major(fee + line.amount_minor) == line.seller_order.subtotal:
            deduction = reports.major(fee)
    return dict(
        group=line.seller_order_id,
        amount=reports.major(line.amount_minor),
        verified_deduction=deduction,
        currency="GHS",
        status=reports.line_status(line),
        date=line.batch.created_at,
    )


@transaction.atomic
def business(request, conversation, days=7):
    user, store, _ = _scope(request, conversation, "business")
    require(type(days) is int and 1 <= days <= 31)
    today = timezone.now().astimezone(ACCRA).date()
    lines = reports.participant_statement(user, "seller").filter(
        seller_order__in=_groups(store)
    )
    return dict(
        sales=[_sales(store, today - timedelta(days=i)) for i in range(days)],
        statements=[
            _statement(line) for line in lines.select_related("seller_order")[:100]
        ],
    )


@transaction.atomic
def briefing(request, conversation):
    user, store, _ = _scope(request, conversation, "briefing")
    selected = MarketBriefingPreference.objects.filter(
        user=user, market=store.market
    ).exists()
    groups = _groups(store)
    return dict(
        sales=_sales(store, timezone.now().astimezone(ACCRA).date()),
        decisions=groups.filter(stage__in=["PENDING", "CONFIRMED"]).count(),
        exceptions=groups.filter(order__status__in=workspace.EXCEPTIONS).count(),
        reported_items=AuditEvent.objects.filter(
            actor=user,
            action="lumi.seller.exception",
            target_type="OrderItem",
            target_id__in=[
                str(i)
                for i in OrderItem.objects.filter(
                    seller_order__in=groups.filter(order__status__in=workspace.OPEN)
                ).values_list("pk", flat=True)
            ],
        )
        .values("target_id")
        .distinct()
        .count(),
        attention=[
            _stock(p)
            for p in _products(store)
            if p.stock_state in ("Low stock", "Out of stock") or p.reservation_review
        ],
        references=_references(user, store) if selected else [],
    )


def _preview(store, action, args):
    require(type(args) is dict and set(args) == set(FIELDS[action]))
    if action in ORDERS:
        require(type(args["group"]) is int)
        group = _groups(store).filter(pk=args["group"]).first()
        require(group)
        group.order = Order.objects.select_for_update().get(pk=group.order_id)
        group.refresh_from_db()
        require(
            _groups(store).filter(pk=group.pk).exists()
            and group.order.status in workspace.OPEN
        )
        view = _group_view(group)
        if action == "exception":
            require(
                type(args["item"]) is int
                and group.items.filter(pk=args["item"]).exists()
                and args["reason"] in ("unavailable", "damaged", "quantity_shortfall")
            )
        else:
            require(group.stage == ("PENDING" if action == "accept" else "CONFIRMED"))
        return group, view
    require(type(args["offer"]) is int)
    p = (
        _products(store)
        .select_for_update(of=("self",))
        .filter(pk=args["offer"])
        .first()
    )
    require(p and not p.reservation_review)
    view = dict(
        _stock(p),
        price=p.price,
        discount=p.discount_price,
        price_revision=p.price_revision,
        catalog=p.catalog_id,
        category=p.category_id,
        listing_event=AuditEvent.objects.filter(
            target_type="Product",
            target_id=str(p.pk),
            action__in=("product.listing.updated", "lumi.seller.availability"),
        )
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first(),
    )
    if action == "availability":
        require(type(args["active"]) is bool and args["active"] != p.active)
        if args["active"]:
            require(
                eligible_catalog()
                .filter(pk=p.catalog_id, category_id=p.category_id, unit=p.unit)
                .exists()
            )
        view["target"] = args["active"]
    elif action == "price":
        require(
            args["unit"] == p.unit
            and args["currency"] == "GHS"
            and args["effective"] == "now"
            and all(
                type(args[k]) is str
                and re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", args[k])
                for k in ("before", "after")
            )
            and services.validate_price(args["before"]) == p.price
        )
        target, _ = services.validate_offer_prices(args["after"], p.discount_price)
        require(target != p.price)
        view.update(
            target=target,
            effective_price=(
                p.discount_price if p.discount_price is not None else target
            ),
            consequence="Immediate listing change. Existing orders retain quoted prices.",
        )
    else:
        require(
            args["unit"] == p.unit
            and type(args["quantity"]) is str
            and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,3})?", args["quantity"])
        )
        rule = measurements.offer_measurement(p)
        qty = measurements.inventory_quantity(args["quantity"], rule)
        target = {"add": p.available_qty + qty, "damage": p.available_qty - qty}.get(
            action, qty
        )
        require(target != p.available_qty)
        view["target"] = measurements.inventory_quantity(target, rule)
    return p, view


@transaction.atomic
def prepare(request, conversation, action, args, key):
    require(
        type(action) is str
        and action in FIELDS
        and type(key) is UUID
        and key.version == 4
    )
    user, store, binding = _scope(request, conversation, action)
    now = timezone.now()
    require(
        not engine._last(key)
        and engine.Event.objects.filter(
            actor=user, sequence=1, created_at__gt=now - timedelta(minutes=1)
        ).count()
        < 10
    )
    _, preview = _preview(store, action, args)
    event = engine.Event(
        task=key,
        sequence=0,
        actor=user,
        conversation=conversation,
        action="seller." + action,
        version=binding,
        payload_hash=engine._hash([args, preview]),
        expires_at=now + timedelta(minutes=5),
    )
    for state in ("proposed", "drafted", "awaiting_confirmation"):
        engine._append(event, state)
    return dict(
        task=key,
        store=store.name,
        action=action,
        proposed=args.copy(),
        preview=preview,
        approval=engine._authorization(event),
        expires=event.expires_at,
    )


@transaction.atomic
def confirm(request, conversation, key, args, approval):
    require(type(key) is UUID)
    first = engine._last(key)
    require(first and first.action.startswith("seller."))
    action = first.action.split(".")[1]
    require(action in FIELDS)
    user, store, binding = _scope(request, conversation, action)
    event = engine._last(key)
    require(
        event.actor_id == user.pk
        and event.conversation == conversation
        and event.version == binding
        and event.state == "awaiting_confirmation"
        and event.expires_at > timezone.now()
        and type(approval) is str
        and approval.isascii()
        and constant_time_compare(approval, engine._authorization(event))
    )
    obj, view = _preview(store, action, args)
    require(
        engine._hash([args, view]) == event.payload_hash
        and event.expires_at > timezone.now()
    )
    engine._append(event, "authorized")
    engine._append(event, "executing")
    if action == "price":
        services.set_seller_price(
            user, obj.pk, view["target"], expected_revision=obj.price_revision
        )
    elif action in STOCK:
        inventory.set_seller_stock(
            user,
            obj.pk,
            view["target"],
            expected_revision=obj.stock_revision,
            expected_qty=obj.available_qty,
        )
    elif action == "availability":
        obj.active = view["target"]
        obj.save(update_fields=["active"])
    elif action in ("accept", "ready"):
        ordering.seller_transition(
            obj.order,
            store.seller,
            "confirm" if action == "accept" else "qa_pending",
            actor=user,
        )
    else:
        require(action == "exception")
        obj = obj.items.get(pk=args["item"])
    services.record_audit(
        user,
        "lumi.seller." + action,
        obj,
        correlation_id=key,
        reason=args.get("reason", ""),
    )
    return engine._append(event, "completed").state


@transaction.atomic
def discard(request, conversation, key):
    require(type(key) is UUID)
    user, _, binding = _scope(request, conversation, "discard")
    event = engine._last(key)
    require(
        event
        and event.actor_id == user.pk
        and event.conversation == conversation
        and event.version == binding
        and event.action.startswith("seller.")
        and event.state == "awaiting_confirmation"
    )
    return engine._append(
        event, "expired" if event.expires_at <= timezone.now() else "cancelled"
    ).state


@transaction.atomic
def listing_draft(request, conversation, catalog_id, description, price, available):
    _, store, _ = _scope(request, conversation, "catalog")
    require(
        type(catalog_id) is int
        and type(description) is str
        and len(description) <= 1000
        and type(price) is str
        and type(available) is str
        and len(available) <= 16
    )
    item = eligible_catalog().select_related("category").filter(pk=catalog_id).first()
    require(item and not _products(store).filter(catalog=item).exists())
    return dict(
        store=store.pk,
        market=store.market_id,
        catalog=item.pk,
        name=item.name,
        category=item.category.name,
        unit=item.unit,
        description=description.strip(),
        image=item.image.name if item.image_approved and item.image else None,
        price=services.validate_price(price),
        currency="GHS",
        active=False,
        available=measurements.inventory_quantity(
            available, measurements.measurement(item.unit, item.code)
        ),
    )
