"""Private rehearsal UI. History retains only controlled display codes."""

from datetime import timedelta
from uuid import UUID, uuid4
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction, DatabaseError
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from core_app.models import LumiMemory, LumiInboundIntent, AuditEvent
from core_app.grants import actor_role
from core_app.services import record_audit
from core_app.communications import lumi as inbound
from . import context, tools, safety, panels, continuity
from .policy import owner
from .config import enabled
from .orchestration import interpret

TOPICS = {
    "BUYER": ("Shopping list", "Compare offers", "Order tracking"),
    "SELLER": ("Store overview", "Inventory"),
    "DRIVER": ("Delivery assignment",),
    "ERRAND": ("Collection assignment",),
    "ADMIN_STAFF": ("Support",),
    "QA": ("Inspection support",),
}
RESOURCE = {
    "BUYER": "order",
    "SELLER": "store",
    "DRIVER": "assignment",
    "ERRAND": "assignment",
}
HANDOFF = {
    "ORDER_STATUS": "Order tracking",
    "MARKET_PRICES": "Compare offers",
    "SUPPORT": "Support",
    "OTHER": "Support",
}


def latest(user, role="BUYER"):
    if not inbound.enabled() or not inbound.metadata_allowed(
        user, "SELLER_BRIEFING" if role == "SELLER" else "ORDER_STATUS"
    ):
        return None
    now = timezone.now()
    return (
        LumiInboundIntent.objects.filter(
            claim__user=user,
            claim__method="MOCK_OTP",
            claim__revoked_at=None,
            disposition="PWA_REQUIRED",
            received_at__range=(now - timedelta(minutes=5), now),
        )
        .exclude(pk__in=panels.LumiTaskEvent.objects.filter(actor=user).values("task"))
        .exclude(
            pk__in=AuditEvent.objects.filter(actor=user, action="lumi.handoff").values(
                "correlation_id"
            )
        )
        .order_by("-received_at")
        .first()
    )


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
def workspace(request):
    if not enabled():
        raise Http404
    try:
        with transaction.atomic():
            return page(request)
    except (PermissionDenied, ValueError, signing.BadSignature):
        return HttpResponse(
            "This private view is unavailable. Reopen Lumi from your workspace.",
            status=403,
        )
    except DatabaseError:
        return HttpResponse(
            "Lumi is unavailable. Retry from your workspace.", status=503
        )


def page(request):
    actor = request.user
    role = actor_role(actor)
    channel = "pwa" if role in ("BUYER", "SELLER") else "personnel"
    user, grant = owner(actor, channel)
    context.cipher()
    topics = TOPICS[role]
    p = request.POST
    if request.method == "POST":
        context.require(
            request.META.get("CONTENT_LENGTH", "").isdigit()
            and int(request.META["CONTENT_LENGTH"]) <= 8192
        )
    guard = salted_hmac(
        "lumi.workspace",
        f"{request.session.session_key}:{grant.pk}:{role}:{user.profile.session_generation}",
        algorithm="sha256",
    ).hexdigest()
    action = p.get("action", "")
    if request.method == "POST":
        context.require(
            p.get("guard") == guard and all(len(p.getlist(k)) == 1 for k in p)
        )
    selected = p.get("chat") if request.method == "POST" else request.GET.get("chat")
    chat = UUID(selected) if selected else None
    now = timezone.now()
    studio = panels.enabled()
    incoming = (
        latest(user, role) if role == "BUYER" or (studio and role == "SELLER") else None
    )
    intent = ""
    if incoming and studio:
        try:
            intent, _ = continuity._source(user, incoming.pk)
        except PermissionDenied:
            incoming = None
    panel = {}
    panel_action = ""
    notice = ""
    preview = None
    ticket = ""
    if action.startswith("panel."):
        panel_action = action[6:]
        try:
            chat, panel = panels.dispatch(
                request, role, chat, guard, panel_action, incoming
            )
            if panel_action in ("connect", "continue"):
                incoming = None
        except (PermissionDenied, ValueError, ValidationError, signing.BadSignature):
            panel = {"error": True}
            notice = "Request unavailable. Check your entries, permissions and expiry. Refresh the task before trying again."
    elif action == "new":
        chat = context.start(actor, channel)
    elif action == "bind":
        resource = RESOURCE.get(role)
        context.require(
            resource
            and all(
                0 < len(p.get(k, "")) <= 18 and p[k].isascii() and p[k].isdecimal()
                for k in ("market", "resource")
            )
        )
        chat = context.start(
            actor, channel, {"market": int(p["market"]), resource: int(p["resource"])}
        )
    elif action == "handoff":
        context.require(not studio and incoming and str(incoming.pk) == p.get("event"))
        chat = context.start(actor, channel)
        record_audit(user, "lumi.handoff", incoming, correlation_id=incoming.pk)
        notice = (
            "WhatsApp demo • "
            + HANDOFF[incoming.intent]
            + ". Choose the details here. No message was sent."
        )
        incoming = None
    elif action == "forget":
        context.forget(actor, channel, chat)
        chat = None
    elif action == "archive":
        context.archive(actor, channel, chat)
    elif action == "memory":
        on = p.get("memory") == "on"
        values = context.preferences(actor, channel)
        if on:
            values["interaction"] = "brief"
        else:
            values.pop("interaction", None)
        context.preferences(actor, channel, opt_in=bool(values), values=values or None)
        notice = "Compact cards enabled for 30 days." if on else "Preference removed."
    elif action in ("ask", "sample"):
        if not chat:
            chat = context.start(actor, channel)
        row, live, data = context.current(actor, channel, chat, None)
        context.require(not row.archived)
        if action == "ask":
            prompt = p.get("prompt", "")
            context.require(0 < len(prompt.strip()) <= 256)
            result = interpret(actor, channel, chat, prompt)
            topic = result.intent.title() if result.intent else "Workspace help"
            turn = dict(topic=topic, text=result.text, checked=result.checked_at)
        else:
            topic = p.get("topic")
            context.require(topic in topics)
            turn = dict(topic=topic, sample=True)
        data["display"] = data.get("display", [])[-5:] + [turn]
        context.save(row, live, channel, data, "display")
    elif action in ("read", "preview", "confirm", "cancel"):
        names = tools.discover(actor, channel, chat)
        context.require(names)
        if action in ("read", "preview"):
            read = tools.execute(actor, channel, chat, names[0], {}, key=uuid4())
            notice = (
                "Verified workspace state • " + read.state.replace("_", " ").title()
            )
            if action == "preview":
                preview = tools.execute(
                    actor,
                    channel,
                    chat,
                    names[1],
                    dict(read=read.key, version=read.version),
                    key=uuid4(),
                )
                ticket = signing.dumps(
                    [
                        guard,
                        str(chat),
                        str(preview.key),
                        dict(
                            action=preview.capability,
                            version=preview.version,
                            state=preview.state,
                            currency="GHS",
                            amount_pesewas=0,
                        ),
                    ],
                    salt="lumi.preview",
                )
        else:
            scope, identifier, key, payload = signing.loads(
                p.get("ticket", ""), salt="lumi.preview", max_age=120
            )
            context.require((scope, identifier) == (guard, str(chat)))
            if action == "confirm":
                safety.acknowledge(actor, channel, chat, UUID(key), payload)
                notice = "Preview acknowledged. Nothing was changed or charged."
            else:
                context.require(
                    not AuditEvent.objects.filter(
                        actor=user,
                        correlation_id=UUID(key),
                        action__in=("lumi.ack", "lumi.cancel"),
                    ).exists()
                )
                record_audit(user, "lumi.cancel", grant, correlation_id=UUID(key))
                notice = "Preview cancelled."
    else:
        context.require(not action)
    history = []
    task_chats = []
    turns = []
    active = None
    for row in LumiMemory.objects.filter(
        owner=user, role=role, preference=False, expires_at__gt=now
    ).order_by("-expires_at")[:10]:
        try:
            data = context.unlock(row, grant, channel, None)
        except PermissionDenied:
            continue
        display = data.get("display", [])
        if studio and not row.archived and data["refs"].get("market"):
            label = (
                "Shopping list" if data.get("shopping") else role.title() + " workspace"
            )
            task_chats.append((row.pk, label, row.expires_at))
        history.append(
            (
                row,
                (
                    display[-1]["topic"]
                    if display
                    else ("Shopping list" if data.get("shopping") else "Private chat")
                ),
                " ".join(t["topic"] for t in display),
            )
        )
        if row.pk == chat:
            active = row
            turns = display
    context.require(not chat or active)
    try:
        brief = bool(context.preferences(actor, channel).get("interaction") == "brief")
    except PermissionDenied:
        brief = False
    bound = (
        active and not active.archived and bool(tools.discover(actor, channel, chat))
    )
    choices = []
    if studio and (not panel_action or panel.get("error") or panel.get("outcome")):
        try:
            choices = panels.locations(request, role, grant)
        except PermissionDenied:
            pass
    return render(
        request,
        "lumi/workspace.html",
        dict(
            task_chats=task_chats,
            choices=choices,
            studio=studio,
            panel=panel,
            panel_action=panel_action,
            intent=intent,
            last_topic=turns[-1]["topic"] if turns else "",
            role=role,
            guard=guard,
            topics=topics,
            chat=chat,
            active=active,
            history=history,
            turns=turns,
            notice=notice,
            preview=preview,
            ticket=ticket,
            incoming=incoming,
            brief=brief,
            bound=bound,
            resource=RESOURCE.get(role),
        ),
    )
