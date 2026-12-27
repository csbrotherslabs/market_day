"""Authenticated form adapter. Only explicit review posts may commit a synthetic change."""

from datetime import timedelta
from uuid import uuid4, UUID
from django.conf import settings
from django.core import signing
from django.db import connection, transaction
from django.db.models import Max, Subquery
from django.utils import timezone
from core_app.models import CatalogProduct, LumiTaskEvent, Market
from core_app.measurements import measurement, decimal_text
from . import buyer, seller, operations, personnel, continuity, context, execution
from .context import require

SALT = "lumi.panel.v1"


def enabled():
    return (
        settings.MD12_SYNTHETIC is True
        and connection.vendor == "postgresql"
        and type(settings.MD12_SUSPEND) is tuple
        and "workspace" not in settings.MD12_SUSPEND
    )


def number(raw):
    require(
        raw and raw.isascii() and raw.isdecimal() and len(raw) <= 18 and int(raw) > 0
    )
    return int(raw)


@transaction.atomic
def locations(request, role, grant):
    if role == "BUYER":
        return buyer.markets(request)
    if role == "SELLER":
        actor = seller._gate(request, "select")
        return list(seller._stores(actor).order_by("name").values("id", "name")[:100])
    if role == "DRIVER":
        return []  # No assignment data before the safe-stop check.
    return list(
        Market.objects.filter(pk=grant.market_id, active=True).values("id", "name")
    )


def feed(request, role, chat, stopped):
    if role == "BUYER":
        buyer._gate(request, "tasks")
    elif role == "SELLER":
        seller._gate(request, "tasks")
    else:
        personnel._gate(request, "tasks", stopped)
    events = LumiTaskEvent.objects.filter(actor=request.user, conversation=chat)
    heads = events.values("task").annotate(last=Max("pk")).values("last")
    active = []
    history = []
    for row in events.filter(pk__in=Subquery(heads)).order_by("-pk")[:50]:
        state = row.state
        if state not in execution.TERMINAL and row.expires_at <= timezone.now():
            state = "expired"
        dest = history if state in execution.TERMINAL else active
        dest.append(
            dict(
                label=row.action.replace(".", " · ").replace("_", " ").title(),
                state=state.replace("_", " "),
                at=row.created_at,
            )
        )
    channel = "pwa" if role in ("SELLER", "BUYER") else "personnel"
    row, _, data = context.current(request.user, channel, chat, request.session)
    require(not row.archived)
    return dict(open_tasks=active, done_tasks=history, draft=bool(data.get("shopping")))


def enrich(plan):
    products = {
        p.code: p
        for p in CatalogProduct.objects.filter(
            code__in=[x["code"] for x in plan["lines"]]
        )
    }
    for line in plan["lines"]:
        product = products[line["code"]]
        rule = measurement(line["unit"], line["code"])
        line.update(
            step=decimal_text(rule.increment),
            minimum=decimal_text(rule.minimum),
            name=product.name,
            image=product.image.url if product.image_approved and product.image else "",
        )
    return plan


def review(guard, chat, action, args, prepared):
    ticket = signing.dumps(
        [guard, str(chat), action, args, str(prepared["task"]), prepared["approval"]],
        salt=SALT,
    )
    return dict(
        review=prepared,
        change=action,
        params=args,
        proof=ticket,
        deadline=prepared["expires"],
    )


@transaction.atomic
def dispatch(request, role, chat, guard, action, incoming):
    require(enabled())
    p = request.POST
    stopped = p.get("parked") == "yes"
    if role == "DRIVER":
        require(stopped)
    key = p.get("choice", "")
    out = {}
    if action == "tasks" and key:
        chat = UUID(key)
    if action == "tasks" and not chat:
        return None, {}
    if action == "open":
        mid = number(p.get("location")) if role != "SELLER" else None
        if role == "BUYER":
            chat = buyer.select(request, mid)
        elif role == "SELLER":
            chat = seller.select(request, number(p.get("location")))
        elif role == "ADMIN_STAFF":
            operations._staff(request, "support", mid)
            chat = context.start(request.user, "personnel", {"market": mid})
        else:
            chat = personnel.start(request, mid, stopped=stopped)
        action = "desk"
    require(chat)
    if action == "unpin" and role == "SELLER":
        _, store, _ = seller._scope(request, chat, "briefing")
        values = context.preferences(request.user, "pwa")
        require(values.pop("market", None) == store.market_id)
        context.preferences(
            request.user, "pwa", opt_in=bool(values), values=values or None
        )
        return chat, dict(outcome="Market preference removed.")
    if action == "pin" and role == "SELLER":
        _, store, _ = seller._scope(request, chat, "briefing")
        values = context.preferences(request.user, "pwa")
        context.preferences(
            request.user,
            "pwa",
            opt_in=True,
            values=dict(values, market=store.market_id),
        )
        return chat, dict(outcome="Market saved for 30 days. No messages enabled.")
    if action == "resume":
        require(role == "BUYER")
        _, _, data = context.current(request.user, "pwa", chat, request.session)
        require(data.get("shopping"))
        query, budget = data["shopping"]
        return chat, dict(
            plan=enrich(buyer.shopping(request, chat, query, budget or None)),
            query=query,
            budget=budget,
        )
    if action == "tasks":
        return chat, feed(request, role, chat, stopped)
    if action in ("approve", "reject"):
        scope, identifier, kind, args, task, token = signing.loads(
            p.get("proof", ""), salt=SALT, max_age=300
        )
        require(scope == guard and identifier == str(chat))
        require(
            (role, kind)
            in (
                ("DRIVER", "incident"),
                ("BUYER", "add"),
                ("BUYER", "remove"),
                ("SELLER", "price"),
                ("ADMIN_STAFF", "ESCALATE"),
                ("ADMIN_STAFF", "TAKE"),
            )
        )
        if role == "DRIVER":
            if action == "approve":
                personnel.confirm(
                    request,
                    chat,
                    UUID(task),
                    args["job"],
                    dict(reason=args["reason"]),
                    token,
                    stopped=True,
                )
            else:
                personnel.discard(request, chat, UUID(task), stopped=True)
        elif role == "ADMIN_STAFF":
            from core_app.models import AuditEvent
            from core_app.services import record_audit

            require(
                not AuditEvent.objects.filter(
                    actor=request.user,
                    action="lumi.routing.closed",
                    correlation_id=UUID(task),
                ).exists()
            )
            record_audit(
                request.user,
                "lumi.routing.closed",
                request.user,
                correlation_id=UUID(task),
            )
            if action == "approve":
                _, _, market, _ = personnel._scope(request, chat, "tasks", False, role)
                operations.route_case(
                    request,
                    market,
                    UUID(args["case"]),
                    kind,
                    args["revision"],
                    UUID(task),
                    confirmed=True,
                )
        else:
            service = buyer if role == "BUYER" else seller
            if action == "approve":
                service.confirm(request, chat, UUID(task), args, token)
            else:
                service.discard(request, chat, UUID(task))
        return chat, dict(
            outcome=(
                "Confirmed · " + kind.title() + " completed in the synthetic workspace."
                if action == "approve"
                else "Cancelled · No change applied."
            )
        )
    if action == "connect":
        require(incoming and p.get("event") == str(incoming.pk))
        intent, _ = continuity._source(request.user, incoming.pk)
        proof = continuity.issue(request, chat, inbound_key=incoming.pk)
        return chat, dict(transfer=proof, intent=intent, deadline=proof["expires"])
    if action in ("continue", "withdraw"):
        task = UUID(p.get("transfer", ""))
        intent, _ = continuity._source(request.user, task)
        event = execution._last(task)
        require(event and event.conversation == chat and event.action == "wa." + intent)
        if action == "withdraw":
            continuity.resume(request, task, p.get("secret", ""), {}, cancel=True)
            return chat, dict(
                outcome="Handoff cancelled. Request a new link to start again."
            )
        args = {}
        for name in continuity.FIELDS[intent]:
            value = p.get("wa_" + name, "")
            if name in ("product", "order"):
                value = number(value)
            if name == "budget":
                value = value or None
            args[name] = value
        result = continuity.resume(request, task, p.get("secret", ""), args)["result"]
        if intent == "SHOPPING_LIST":
            return chat, dict(
                plan=enrich(result), query=args["text"], budget=args["budget"] or ""
            )
        return chat, dict(received=intent, result=result)
    if role == "BUYER":
        if action == "desk":
            out["basket"] = buyer.basket(request, chat)
            _, mid, _ = buyer._scope(request, chat, "basket")
            out["market"] = Market.objects.get(pk=mid).name
        elif action == "plan":
            query = p.get("list", "").strip()
            budget = p.get("budget", "")
            plan = enrich(buyer.shopping(request, chat, query, budget or None))
            if not plan["clarify"] and plan["lines"]:
                row, grant, data = context.current(
                    request.user, "pwa", chat, request.session
                )
                normalized = ", ".join(
                    f"{line['quantity']} {line['unit']} {line['code']}"
                    for line in plan["lines"]
                )
                if len(normalized) <= 1000:
                    data["shopping"] = [
                        normalized,
                        str(plan["budget"]) if plan["budget"] is not None else "",
                    ]
                    context.save(row, grant, "pwa", data, "shopping")
            out.update(plan=plan, query=query, budget=budget)
        elif action in ("add", "remove"):
            args = dict(offer=number(key))
            if action == "add":
                args["quantity"] = p.get("amount", "")
            out = review(
                guard,
                chat,
                action,
                args,
                buyer.prepare(request, chat, action, args, uuid4()),
            )
        else:
            require(False)
    elif role == "SELLER":
        if action == "desk":
            _, store, _ = seller._scope(request, chat, "briefing")
            out.update(
                store=store.name,
                market=store.market.name,
                pinned=context.preferences(request.user, "pwa").get("market")
                == store.market_id,
                stock=seller.stock(request, chat),
                business=seller.business(request, chat, 1),
                orders=seller.orders(request, chat),
            )
        elif action == "detail":
            out["item"] = seller.detail(request, chat, number(key))
        elif action == "price":
            args = dict(
                offer=number(key),
                unit=p.get("unit"),
                before=p.get("before"),
                after=p.get("after"),
                currency="GHS",
                effective="now",
            )
            out = review(
                guard,
                chat,
                action,
                args,
                seller.prepare(request, chat, action, args, uuid4()),
            )
        elif action == "daily":
            out.update(
                received="SELLER_BRIEFING", result=continuity.daily(request, chat)
            )
        else:
            require(False)
    elif role == "ADMIN_STAFF":
        _, _, market, _ = personnel._scope(request, chat, "tasks", False, role)
        cases = operations.escalations(request, market)
        if action == "desk":
            out.update(cases=cases)
        else:
            require(action in ("TAKE", "ESCALATE"))
            case = next((c for c in cases if str(c["case"]) == key), None)
            require(case)
            out = review(
                guard,
                chat,
                action,
                dict(case=str(case["case"]), revision=case["revision"]),
                dict(
                    task=uuid4(),
                    approval="",
                    expires=timezone.now() + timedelta(seconds=300),
                    preview=case,
                ),
            )
    elif action == "desk":
        queue = personnel.queue(request, chat, stopped=stopped)
        out.update(queue=queue["assignments"] if role == "DRIVER" else queue)
    elif role == "DRIVER" and action == "incident":
        args = dict(reason=p.get("reason"))
        prepared = personnel.prepare(
            request, chat, "incident", number(key), args, uuid4(), stopped=True
        )
        out = review(guard, chat, action, dict(args, job=number(key)), prepared)
    elif role == "DRIVER" and action in ("route", "delivery"):
        out.update(
            job=personnel.delivery(request, chat, number(key), stopped=True),
            assignment=key,
        )
        if action == "route":
            out["route"] = personnel.directions(
                request, chat, number(key), stopped=True
            )["mode"]
    elif role == "ERRAND" and action == "pick":
        out["run"] = personnel.purchases(request, chat, number(key))
        out["task"] = next(
            row["task_id"]
            for row in personnel.queue(request, chat)
            if row["id"] == number(key)
        )
    elif role == "QA" and action in ("inspect", "pack"):
        out["qa"] = (
            personnel.inspection if action == "inspect" else personnel.packing
        )(request, chat, number(key))
    else:
        require(False)
    return chat, out
