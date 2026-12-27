"""Trusted authenticated PWA adapter. Synthetic PostgreSQL workspaces only."""

import re
from datetime import timedelta
from decimal import Decimal
from uuid import UUID
from types import MappingProxyType

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from core_app import cart, ordering, quotations, geo_discovery, delivery_tracking
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from core_app import procurement_workspace, fulfillment_workspace
from core_app.models import GeoLocation
from core_app.geo import Coordinate, distance_m
from core_app.catalog_policy import ghana_markets, eligible_offers
from core_app.communications import support
from core_app.delivery_zones import destination_terms
from core_app.measurements import measurement, quantity, decimal_text
from core_app.models import CatalogProduct, Order, CheckoutQuote, Market
from . import tools, context, execution as engine
from .context import require
from .config import enabled

ISSUES = {
    "missing": "Missing item",
    "damaged": "Damaged item",
    "incorrect": "Incorrect item",
    "cancel": "Please review my cancellation request.",
}
FIELDS = MappingProxyType(
    {
        "add": {"offer", "quantity"},
        "set": {"offer", "quantity"},
        "remove": {"offer"},
        "checkout": {"destination", "address", "phone", "landmark"},
        "case": {"order", "issue"},
    }
)
WORDS = dict(
    one="1", two="2", three="3", four="4", five="5", half="0.5", quarter="0.25"
)
UNITS = {
    "kg": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "g": "kg",
    "grams": "kg",
    "litre": "litre",
    "litres": "litre",
    "l": "litre",
    "pieces": "piece",
    "piece": "piece",
}


def _gate(request, name):
    require(
        enabled()
        and settings.MD12_SYNTHETIC is True
        and connection.vendor == "postgresql"
        and type(settings.MD12_SUSPEND) is tuple
        and "buyer" not in settings.MD12_SUSPEND
        and "buyer." + name not in settings.MD12_SUSPEND
        and request.session.session_key
    )
    user, grant = tools.owner(request.user, "pwa")
    require(
        grant.role == "BUYER"
        and request.session.get(SESSION_KEY) == str(user.pk)
        and Session.objects.filter(
            pk=request.session.session_key, expire_date__gt=timezone.now()
        ).exists()
    )
    return user


@transaction.atomic
def markets(request):
    _gate(request, "markets")
    nearby = geo_discovery.request_nearby_ids(request)
    point = geo_discovery.shopping_point(request)
    distances = {}
    if point and nearby:
        for location in GeoLocation.objects.filter(
            kind="MARKET", market_id__in=nearby, country_id="GH", country__active=True
        ):
            distances[location.market_id] = distance_m(
                point, Coordinate(location.latitude, location.longitude)
            )
    return [
        dict(
            distance_m=distances.get(m.pk),
            id=m.pk,
            name=m.name,
            city=m.city,
            nearby=m.pk in nearby if nearby is not None else None,
        )
        for m in geo_discovery.rank_markets(request, ghana_markets())[:100]
    ]


@transaction.atomic
def select(request, market):
    _gate(request, "markets")
    require(type(market) is int and ghana_markets().filter(pk=market).exists())
    return context.start(request.user, "pwa", {"market": market})


def _scope(request, conversation, name):
    user = _gate(request, name)
    row, grant, refs = tools._scope(request.user, "pwa", conversation, request.session)
    market = refs.get("market")
    require(market and ghana_markets().filter(pk=market).exists())
    binding = engine._hash(
        [
            "buyer.v1",
            context.binding(row, grant, "pwa"),
            refs,
            request.session.session_key,
        ]
    )
    return user, market, binding


def _catalog(text):
    text = text.strip().casefold()
    if not text:
        return []
    return [
        p
        for p in CatalogProduct.objects.filter(active=True, category__active=True)
        if text
        in {
            p.name.casefold(),
            p.code.casefold(),
            *[a.strip().casefold() for a in re.split("[,;|]", p.aliases)],
        }
    ]


def _offers(market, product, qty, preference="price"):
    rows = []
    for p in eligible_offers().filter(store__market_id=market, catalog=product):
        try:
            line = ordering.priced_line(p, qty)
        except ValueError:
            continue
        subtotal, fee, total = ordering.cart_totals([line])
        rows.append(
            dict(
                offer=p.pk,
                store=p.store.name,
                market=p.store.market.name,
                rating=p.seller.rating_avg or None,
                available=p.available_qty,
                unit=p.unit,
                unit_price=line["unit_price"],
                subtotal=subtotal,
                standalone_fee=fee,
                total=total,
            )
        )
    if preference == "rating":
        return sorted(rows, key=lambda x: (-(x["rating"] or 0), x["total"], x["offer"]))
    return sorted(rows, key=lambda x: (x["total"], x["offer"]))


@transaction.atomic
def discover(request, conversation, text, qty=None, preference="price"):
    _, market, _ = _scope(request, conversation, "discover")
    require(
        type(text) is str and 0 < len(text) <= 120 and preference in ("price", "rating")
    )
    return [
        dict(
            code=p.code,
            name=p.name,
            unit=p.unit,
            offers=_offers(
                market,
                p,
                quantity(
                    qty if qty is not None else measurement(p.unit, p.code).minimum,
                    measurement(p.unit, p.code),
                ),
                preference,
            ),
        )
        for p in _catalog(text)
    ]


@transaction.atomic
def shopping(request, conversation, text, budget=None):
    """Editable draft. Re-submit edited lines to refresh prices and validation."""
    _, market, _ = _scope(request, conversation, "shopping")
    require(type(text) is str and 0 < len(text) <= 1000)
    prefix = re.match(
        r"(?i)^\s*(?:i have |budget )?(?:gh₵|ghs)\s*([0-9]+(?:\.[0-9]+)?)[,.: ]+(.+)$",
        text,
    )
    if prefix:
        require(budget is None)
        budget, text = prefix.groups()
    if budget is not None:
        require(
            type(budget) is str and re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", budget)
        )
        budget = Decimal(budget)
    text = re.sub(r"^(i need|buy|please buy|add) ", "", text.strip().lower()).rstrip(
        "."
    )
    parts = re.split(r",\s*(?:and )?|\s+and\s+", text)
    require(len(parts) <= 20)
    grouped = {}
    questions = []
    for i, part in enumerate(parts):
        match = re.fullmatch(
            r"([0-9]{1,7}(?:\.[0-9]{1,3})?|one|two|three|four|five|half|quarter)\s*(?:a )?([a-z]+) (?:of )?(.+)",
            part.strip(),
        )
        if not match:
            questions.append((i, "Specify quantity, unit and product"))
            continue
        raw, unit, name = match.groups()
        products = _catalog(name)
        if len(products) != 1:
            questions.append((i, "Choose product", [p.code for p in products]))
            continue
        p = products[0]
        amount = Decimal(WORDS.get(raw, raw)) / (1000 if unit in ("g", "grams") else 1)
        try:
            if UNITS.get(unit) != p.unit:
                raise ValueError
            grouped[p] = quantity(
                grouped.get(p, 0) + amount, measurement(p.unit, p.code)
            )
        except ValueError:
            questions.append((i, "Check purchase increment and unit", p.unit))
    lines = []
    subtotal = Decimal(0)
    for p, qty in grouped.items():
        offers = _offers(market, p, qty)
        lines.append(dict(code=p.code, quantity=qty, unit=p.unit, offers=offers))
        if offers:
            subtotal += offers[0]["subtotal"]
        else:
            questions.append((p.code, "No eligible offer for quantity"))
    result = dict(lines=lines, clarify=questions, currency="GHS", budget=budget)
    if not questions and lines:
        subtotal, fee, total = ordering.cart_totals([{"line_total": subtotal}])
        result.update(subtotal=subtotal, delivery_fee=fee, total=total)
        if budget is not None:
            result.update(remaining=budget - total, affordable=budget >= total)
            if total > budget:
                for line in lines:
                    rule = measurement(line["unit"], line["code"])
                    reduced = line["quantity"] - rule.increment
                    if reduced >= rule.minimum:
                        line["alternative"] = dict(
                            quantity=reduced,
                            offers=_offers(
                                market,
                                CatalogProduct.objects.get(code=line["code"]),
                                reduced,
                            ),
                        )
    return result


def _state(request):
    request.__dict__.pop("_shopping_cart", None)
    state = cart.read_cart(request)
    require(not state.needs_reset)
    return state


def _versions(lines):
    return [
        [p.pk, p.price_revision, p.stock_revision, decimal_text(p.available_qty)]
        for p in (line["product"] for line in lines)
    ]


def _terms(items, market, lock=False):
    if not items:
        return dict(lines=[], subtotal="0", total="0", delivery_fee="0", currency="GHS")
    lines, subtotal, fee, total = ordering.cart_lines(items, lock=lock)
    require(all(x["product"].store.market_id == market for x in lines))
    return quotations.quote_snapshot(lines, subtotal, fee, total) | dict(
        versions=_versions(lines)
    )


@transaction.atomic
def basket(request, conversation):
    _, market, _ = _scope(request, conversation, "basket")
    state = _state(request)
    invalid = []
    for key, value in state.items.items():
        try:
            _terms({key: value}, market)
        except (ValueError, PermissionDenied):
            invalid.append(key)
    return dict(
        revision=state.revision,
        items=state.items.copy(),
        unavailable=invalid,
        terms=None if invalid else _terms(state.items, market),
    )


def _owned(user, market, pk):
    require(type(pk) is int)
    order = (
        Order.objects.select_for_update()
        .filter(pk=pk, buyer=user, market_id=market)
        .first()
    )
    require(order)
    return order


@transaction.atomic
def status(request, conversation, pk, tracking=False):
    user, market, _ = _scope(request, conversation, "status")
    order = _owned(user, market, pk)
    result = dict(
        status=order.status,
        procurement=procurement_workspace.party_progress(order),
        fulfillment=fulfillment_workspace.party_progress(order, buyer=True),
        items=list(order.items.values("product_name_snapshot", "seller_stage")),
    )
    if tracking and delivery_tracking.enabled():
        try:
            result["tracking"] = delivery_tracking.buyer_update(user, pk)
        except (PermissionDenied, delivery_tracking.TrackingUnavailable):
            result["tracking"] = None
    return result


@transaction.atomic
def reorder(request, conversation, pk, destination=None):
    user, market, _ = _scope(request, conversation, "reorder")
    order = _owned(user, market, pk)
    require(
        order.status != "CANCELLED"
        and order.checkout_quote_id
        and quotations.quote_matches_order(order.checkout_quote, order)
    )
    original = {
        line["offer_id"]: line for line in order.checkout_quote.snapshot["lines"]
    }
    Market.objects.select_for_update().get(pk=market)
    coverage = destination_terms(user, market, destination)
    result = []
    for item in order.items.select_related("product"):
        p = (
            eligible_offers()
            .filter(
                pk=item.product_id,
                catalog_id=original[item.product_id]["catalog_id"],
                store_id=item.store_id_snapshot,
                store__market_id=market,
                seller_id=item.seller_id,
                unit=item.unit_snapshot,
            )
            .first()
        )
        line = dict(
            offer=item.product_id,
            quantity=item.qty_requested,
            previous_price=item.unit_price,
            unit=item.unit_snapshot,
            name=item.product_name_snapshot,
            available=False,
        )
        if (
            p
            and p.name == item.product_name_snapshot
            and (
                not p.catalog_id
                or p.catalog.code == original[item.product_id]["catalog_code"]
            )
        ):
            try:
                price = ordering.priced_line(p, item.qty_requested)["unit_price"]
                line.update(
                    available=True,
                    current_price=price,
                    changed=price != item.unit_price,
                )
            except ValueError:
                pass
        if not line["available"]:
            line["reason"] = "Recheck product identity, seller, unit or current stock"
        result.append(line)
    return dict(draft=result, coverage_verified=coverage is not None)


def _preview(request, user, market, action, args, quote=None):
    require(type(args) is dict and args.keys() == FIELDS[action])
    if "quantity" in args:
        require(type(args["quantity"]) is str)
    if action == "case":
        order = _owned(user, market, args["order"])
        require(type(args["issue"]) is str and args["issue"] in ISSUES)
        return dict(
            order=order.pk,
            status=order.status,
            revision=order.lifecycle_revision,
            message=ISSUES[args["issue"]],
        )
    state = _state(request)
    items = state.items.copy()
    scope = cart.quote_context(request, state)
    if action == "checkout":
        require(
            all(type(args[k]) is str for k in ("address", "phone", "landmark"))
            and args["address"].strip()
            and args["phone"].strip()
            and len(args["phone"]) <= 30
            and len(args["landmark"]) <= 255
            and len(args["address"]) <= 255
        )
        lines, _, _, total = ordering.cart_lines(items, lock=True)
        require(all(x["product"].store.market_id == market for x in lines))
        if quote is None:
            quote = ordering.prepare_quote(
                user,
                lines,
                total,
                cart_context=scope,
                destination_id=args["destination"],
            )
        require(quote.cart_context == scope and quote.expires_at > timezone.now())
        return dict(
            merchants=sorted(
                {(x["store_id"], x["store_name"]) for x in quote.snapshot["lines"]}
            ),
            terms=quote.snapshot,
            versions=_versions(lines),
            quote=str(quote.pk),
            expires=quote.expires_at,
            contact=args,
        )
    require(type(args["offer"]) is int and args["offer"] > 0)
    key = str(args["offer"])
    if action == "remove":
        require(key in items)
        del items[key]
    else:
        require(action == "add" or key in items)
        value = Decimal(ordering.cart_quantity_text(args["quantity"]))
        require(value > 0)
        if action == "add":
            value += Decimal(items.get(key, "0"))
        items[key] = decimal_text(value)
    require(items != state.items)
    return dict(
        before=state.items, items=items, scope=scope, terms=_terms(items, market, True)
    )


@transaction.atomic
def prepare(request, conversation, action, args, key):
    require(
        type(action) is str
        and action in FIELDS
        and type(key) is UUID
        and key.version == 4
    )
    user, market, binding = _scope(request, conversation, action)
    require(not engine._last(key))
    now = timezone.now()
    require(
        engine.Event.objects.filter(
            actor=user, sequence=1, created_at__gt=now - timedelta(minutes=1)
        ).count()
        < 10
    )
    preview = _preview(request, user, market, action, args)
    event = engine.Event(
        task=key,
        sequence=0,
        actor=user,
        conversation=conversation,
        action="buyer." + action,
        version=binding,
        payload_hash=engine._hash([args, preview]),
        expires_at=min(
            now + timedelta(minutes=5),
            preview.get("expires", now + timedelta(minutes=5)),
        ),
    )
    for state in ("proposed", "drafted", "awaiting_confirmation"):
        engine._append(event, state)
    return dict(
        task=key,
        preview=preview,
        approval=engine._authorization(event),
        expires=event.expires_at,
    )


@transaction.atomic
def confirm(request, conversation, key, args, approval, quote_id=None):
    require(type(key) is UUID)
    first = engine._last(key)
    require(first and first.action.startswith("buyer."))
    action = first.action.split(".")[1]
    require(action in FIELDS)
    user, market, binding = _scope(request, conversation, action)
    event = engine._last(key)
    require(
        event.actor_id == user.pk
        and event.version == binding
        and event.conversation == conversation
        and event.state == "awaiting_confirmation"
        and event.expires_at > timezone.now()
        and type(approval) is str
        and approval.isascii()
        and constant_time_compare(approval, engine._authorization(event))
    )
    quote = None
    if action == "checkout":
        require(quote_id)
        quote = CheckoutQuote.objects.filter(pk=quote_id, buyer=user).first()
        require(quote)
    preview = _preview(request, user, market, action, args, quote)
    require(
        event.payload_hash == engine._hash([args, preview])
        and event.expires_at > timezone.now()
    )
    engine._append(event, "authorized")
    engine._append(event, "executing")
    if action == "case":
        result = support.open_case(
            request.user,
            args["order"],
            "ORDER" if args["issue"] == "cancel" else "QUALITY",
            preview["message"],
            key,
        )[0].pk
    else:
        state = _state(request)
        if action == "checkout":
            order, _ = ordering.place_order(
                user,
                state.items,
                quotations.quote_token(quote),
                args["address"],
                args["landmark"],
                args["phone"],
                cart_context=cart.quote_context(request, state),
                destination_id=args["destination"],
            )
            result = order.pk
            cart.write_cart(request, state, {})
        else:
            result = cart.write_cart(request, state, preview["items"]).revision
    engine._append(event, "completed")
    return result


@transaction.atomic
def discard(request, conversation, key):
    """Withdraw an unconsumed review without changing any marketplace record."""
    require(type(key) is UUID)
    user, _, binding = _scope(request, conversation, "discard")
    event = engine._last(key)
    require(
        event
        and event.actor_id == user.pk
        and event.conversation == conversation
        and event.version == binding
        and event.action.startswith("buyer.")
        and event.state == "awaiting_confirmation"
    )
    return engine._append(
        event, "expired" if event.expires_at <= timezone.now() else "cancelled"
    ).state
