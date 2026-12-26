"""Metadata-only mock channel intake and one-use authenticated read continuations."""

from datetime import timedelta
from uuid import UUID, uuid4
from types import MappingProxyType
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from core_app import models as m
from core_app.grants import actor_role
from core_app.catalog_policy import eligible_catalog, ghana_markets
from core_app.communications import lumi as inbound, gateway
from core_app.communications.phone_identity import eligible
from core_app.intelligence import notifications, workspaces
from core_app.intelligence.collection import ACCRA
from . import buyer, seller, personnel, operations, context, tools, execution as engine
from .context import require

FIELDS = MappingProxyType(
    dict(
        PRODUCT_SEARCH=("text",),
        SHOPPING_LIST=("text", "budget"),
        ORDER_STATUS=("order",),
        MARKET_PRICES=("product", "source"),
        SUPPORT=("order", "text"),
        SELLER_BRIEFING=(),
        WORK_QUEUE=(),
        SUPPORT_QUEUE=(),
    )
)


def _enabled():
    require(inbound.extended_enabled())


@transaction.atomic
def compare(
    request,
    conversation,
    product,
    source="field",
    *,
    other_market=None,
    other_product=None
):
    user, market, _ = buyer._scope(request, conversation, "intelligence")
    require(
        notifications.enabled()
        and eligible(user)
        and source in ("field", "offer")
        and type(product) is int
        and not (other_market is not None and other_product is not None)
    )
    now = timezone.now()
    day = now.astimezone(ACCRA).date()

    def read(mid, pid):
        require(type(mid) is int and type(pid) is int)
        place = ghana_markets().filter(pk=mid).first()
        item = eligible_catalog().filter(pk=pid).first()
        require(place and item)
        line = workspaces.prices(place, [item], source, now).get(pid)
        history = workspaces.week(place, item, source, day)
        change = line["change"] if line and history[-1][1] is not None else None
        return dict(
            market=place.name,
            product=item.name,
            point=line["point"] if line else None,
            history=[(d, value) for d, value, _ in history],
            change_percent=change,
            movement=(
                "insufficient verified data"
                if change is None
                else (
                    "higher than yesterday"
                    if change > 0
                    else (
                        "lower than yesterday"
                        if change < 0
                        else "unchanged since yesterday"
                    )
                )
            ),
        )

    first = read(market, product)
    result = dict(
        first=first, currency="GHS", source=source, available=bool(first["point"])
    )
    if other_market is not None or other_product is not None:
        require(other_market != market and other_product != product)
        second = read(
            other_market if other_market is not None else market,
            other_product if other_product is not None else product,
        )
        a, b = first["point"], second["point"]
        comparable = bool(
            a
            and b
            and a.unit == b.unit
            and abs(a.as_of - b.as_of) <= timedelta(hours=2)
        )
        result.update(
            second=second,
            comparable=comparable,
            difference=b.ghs - a.ghs if comparable else None,
        )
    return result


@transaction.atomic
def daily(request, conversation, *, desk=None, stopped=False):
    require(
        type(settings.MD12_SUSPEND) is tuple and "briefing" not in settings.MD12_SUSPEND
    )

    actor = request.user
    role = actor_role(actor)
    channel = "pwa" if role in ("BUYER", "SELLER") else "personnel"
    if channel == "personnel":
        _, _, market, _ = personnel._scope(
            request, conversation, "daily", stopped, role
        )
    else:
        _, _, refs = tools._scope(actor, channel, conversation, request.session)
        market = refs.get("market")
    require(market and context.preferences(actor, channel).get("market") == market)
    if role == "BUYER":
        buyer._scope(request, conversation, "briefing")
        require(
            notifications.enabled()
            and eligible(actor)
            and m.MarketBriefingPreference.objects.filter(
                user=actor, market_id=market
            ).exists()
        )
        watches = m.PriceWatch.objects.filter(
            user=actor,
            market_id=market,
            active=True,
            catalog__active=True,
            catalog__category__active=True,
        ).order_by("pk")[:10]
        return dict(
            public=[
                compare(request, conversation, w.catalog_id, w.source) for w in watches
            ],
            private=None,
        )
    if role == "SELLER":
        data = seller.briefing(request, conversation)
        return dict(public=data.pop("references"), private=data)
    if role == "ADMIN_STAFF" and desk is not None:
        return dict(private=operations.report(request, market, [desk]), public=[])
    return dict(
        private=personnel.queue(request, conversation, stopped=stopped), public=[]
    )


def _intent(event):
    if event.intent != "OTHER":
        return event.intent
    for name in inbound.EXTENDED:
        if event.payload_digest == inbound.extended_digest(
            event.pk, event.claim_id, name
        ):
            return name
    require(False)


def _source(actor, key):
    require(gateway.enabled() and type(key) is UUID)
    event = (
        m.LumiInboundIntent.objects.select_related("claim")
        .filter(
            pk=key,
            claim__user=actor,
            claim__revoked_at=None,
            claim__method="MOCK_OTP",
            disposition="PWA_REQUIRED",
        )
        .first()
    )
    now = timezone.now()
    require(
        event
        and event.claim.verified_at <= event.signed_at + timedelta(seconds=1)
        and event.received_at <= now
        and now - timedelta(minutes=5) < event.signed_at <= now + timedelta(seconds=1)
    )
    intent = _intent(event)
    require(intent in FIELDS and inbound.metadata_allowed(actor, intent))
    return intent, event


def _principal(actor):
    channel = "pwa" if actor_role(actor) in ("BUYER", "SELLER") else "personnel"
    tools.owner(actor, channel)


def _workspace(request, conversation, intent, stopped):
    require(type(intent) is str and intent in FIELDS)
    channel = "pwa"
    if intent in ("WORK_QUEUE", "SUPPORT_QUEUE"):
        channel = "personnel"
        _, role, market, _ = personnel._scope(request, conversation, "handoff", stopped)
        if intent == "SUPPORT_QUEUE":
            operations._staff(request, "support", market)
        else:
            require(role in ("DRIVER", "ERRAND", "QA"))
    elif intent == "SELLER_BRIEFING":
        seller._scope(request, conversation, "briefing")
    else:
        buyer._scope(request, conversation, "handoff")
    row, grant, refs = tools._scope(
        request.user, channel, conversation, request.session
    )
    return engine._hash(
        ["continuation.v1", context.binding(row, grant, channel), refs, intent]
    )


@transaction.atomic
def issue(request, conversation, *, inbound_key=None, intent=None, stopped=False):
    """Trusted authenticated source only. No arguments or confirmations in the ticket."""
    _enabled()
    require((inbound_key is None) != (intent is None))
    actor = request.user
    _principal(actor)
    now = timezone.now()
    deadline = now + timedelta(minutes=2)
    if inbound_key is not None:
        intent, event = _source(actor, inbound_key)
        deadline = min(deadline, event.signed_at + timedelta(minutes=5))
    version = _workspace(request, conversation, intent, stopped)
    key = inbound_key or uuid4()
    require(
        not engine._last(key)
        and engine.Event.objects.filter(
            actor=actor, sequence=1, created_at__gt=now - timedelta(minutes=1)
        ).count()
        < 10
    )
    row = engine.Event(
        task=key,
        sequence=0,
        actor=actor,
        conversation=conversation,
        action=("wa." if inbound_key else "pwa.") + intent,
        version=version,
        payload_hash=engine._hash(["read", intent]),
        expires_at=deadline,
    )
    engine._append(row, "proposed")
    engine._append(row, "drafted")
    return dict(task=key, token=engine._hash(["continue", row.seal]), expires=deadline)


@transaction.atomic
def resume(request, task, token, args, *, stopped=False, cancel=False):
    _enabled()
    require(
        type(task) is UUID
        and type(token) is str
        and token.isascii()
        and len(token) == 64
    )
    actor = request.user
    _principal(actor)
    event = engine._last(task)
    require(
        event
        and event.actor_id == actor.pk
        and event.state == "drafted"
        and event.action.startswith(("wa.", "pwa."))
        and event.expires_at > timezone.now()
        and constant_time_compare(token, engine._hash(["continue", event.seal]))
    )
    channel, intent = event.action.split(".")
    if channel == "wa":
        require(_source(actor, task)[0] == intent)
    c = event.conversation
    require(
        _workspace(request, c, intent, stopped) == event.version and type(args) is dict
    )
    if cancel is True:
        require(not args and channel == "wa")
        engine._append(event, "cancelled")
        return dict(task=task, conversation=c, intent=intent, result=None)
    require(cancel is False and set(args) == set(FIELDS[intent]))
    engine._append(event, "authorized")
    engine._append(event, "executing")
    read = {
        "PRODUCT_SEARCH": buyer.discover,
        "SHOPPING_LIST": buyer.shopping,
        "MARKET_PRICES": compare,
        "SELLER_BRIEFING": daily,
    }
    if intent == "WORK_QUEUE":
        result = personnel.queue(request, c, stopped=stopped)
    elif intent == "SUPPORT_QUEUE":
        _, _, market, _ = personnel._scope(request, c, "handoff", False, "ADMIN_STAFF")
        result = operations.escalations(request, market)
    elif intent == "ORDER_STATUS":
        result = buyer.status(request, c, args["order"])
    elif intent == "SUPPORT":
        result = operations.support_draft(request, c, args["order"], args["text"])
    else:
        result = read[intent](request, c, **args)
    require(event.expires_at > timezone.now())
    engine._append(event, "completed")
    return dict(task=task, conversation=c, intent=intent, result=result)


@transaction.atomic
def tasks(request, conversation, *, stopped=False):
    """Read current tasks across devices. Existing transaction proofs stay session-bound."""

    role = actor_role(request.user)
    if role == "BUYER":
        buyer._scope(request, conversation, "tasks")
    elif role == "SELLER":
        seller._scope(request, conversation, "tasks")
    else:
        personnel._scope(request, conversation, "tasks", stopped, role)
    from django.db.models import Max, Subquery

    stream = engine.Event.objects.filter(actor=request.user, conversation=conversation)
    heads = stream.values("task").annotate(last=Max("pk")).values("last")
    rows = stream.filter(pk__in=Subquery(heads)).exclude(state__in=engine.TERMINAL)
    return list(
        rows.filter(expires_at__gt=timezone.now())
        .order_by("expires_at")
        .values("task", "action", "state", "expires_at")[:50]
    )
