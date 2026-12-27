"""Internal synthetic workflow. No model, HTTP or broker execution authority."""

from datetime import timedelta
from decimal import Decimal
import json
import re
from uuid import UUID

from celery import shared_task
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Subquery, Max
from django.utils import timezone
from django.utils.crypto import salted_hmac, constant_time_compare

from core_app.models import LumiTaskEvent as Event
from core_app.services import record_audit
from . import tools, context
from .context import require
from .jobs import OPTIONS

TERMINAL = ("completed", "partial", "failed", "cancelled", "expired", "escalated")
EDGES = {
    "proposed": ("clarification", "drafted"),
    "clarification": ("drafted",),
    "drafted": ("awaiting_confirmation", "authorized"),
    "awaiting_confirmation": ("authorized",),
    "authorized": ("executing",),
    "executing": ("completed", "partial", "failed", "drafted"),
}


def _hash(value):
    return salted_hmac(
        "md12.synthetic.v1",
        json.dumps(value, default=str, sort_keys=True),
        algorithm="sha256",
    ).hexdigest()


def normalize(spec, data):
    require(type(data) is dict and set(data) == set(spec.inputs))
    if not spec.inputs:
        return {}
    require(
        all(type(v) is str for v in data.values())
        and data["unit"] == "kg"
        and data["currency"] == "GHS"
    )
    out = data.copy()
    for key, places in (("quantity", 3), ("amount", 2)):
        raw = data[key]
        require(re.fullmatch(rf"[0-9]{{1,6}}(?:\.[0-9]{{1,{places}}})?", raw))
        value = Decimal(raw)
        require(value > 0)
        out[key] = format(value, f".{places}f")
    return out


def _scope(actor, channel, conversation, plan, session):
    row, grant, refs = tools._scope(actor, channel, conversation, session)
    spec = plan[-1][1].resource
    require(grant.role == spec.role and spec.ref in refs and "market" in refs)
    snapshot = tools._snapshot(spec, refs, grant)
    # Re-read ownership, assignment, grant and session after resource locks.
    _, live, current = tools._scope(actor, channel, conversation, session)
    require(live.pk == grant.pk and current == refs)
    return _hash(
        [
            context.binding(row, live, channel),
            live.scope,
            refs,
            snapshot,
            [(name, step.version) for name, step in plan],
        ]
    )


def _seal(event):
    return _hash(
        [
            event.task,
            event.sequence,
            event.actor_id,
            event.conversation,
            event.action,
            event.version,
            event.payload_hash,
            event.state,
            event.completed,
            event.expires_at.isoformat(),
        ]
    )


def _last(task):
    event = Event.objects.filter(task=task).order_by("-sequence").first()
    if event:
        require(constant_time_compare(event.seal, _seal(event)))
    return event


def _append(event, state):
    if event.sequence:
        require(
            event.state in EDGES
            and (
                state in EDGES[event.state]
                or state in ("cancelled", "expired", "escalated")
            )
        )
    else:
        require(state == "proposed")
    if event.state == "executing" and state in ("completed", "drafted"):
        event.completed += 1
    event.state = state
    event.sequence += 1
    event.pk = None
    event.created_at = timezone.now()
    event.seal = _seal(event)
    event.save(force_insert=True)
    record_audit(event.actor, "lumi.task." + state, event, correlation_id=event.task)
    return event


def _checkpoint(event, plan):
    _append(event, "drafted")
    if plan[event.completed][1].confirmation:
        _append(event, "awaiting_confirmation")
    return event


@transaction.atomic
def propose(actor, channel, conversation, action, data, *, key, session=None):
    require(type(key) is UUID and key.version == 4)
    plan = tools.task_plan(action)
    version = _scope(actor, channel, conversation, plan, session)
    payload = "" if data is None else _hash(normalize(plan[-1][1], data))
    old = _last(key)
    if old:
        require(
            (old.actor_id, old.version, old.action, old.payload_hash)
            == (actor.pk, version, action, payload)
        )
        return old
    now = timezone.now()
    require(
        Event.objects.filter(
            actor=actor, sequence=1, created_at__gt=now - timedelta(minutes=1)
        ).count()
        < 10
    )
    event = Event(
        task=key,
        actor=actor,
        conversation=conversation,
        sequence=0,
        action=action,
        version=version,
        payload_hash=payload,
        expires_at=now + timedelta(minutes=5),
    )
    _append(event, "proposed")
    if not payload:
        return _append(event, "clarification")
    return _checkpoint(event, plan)


def _perform(actor, channel, event, step, session):
    # Only the scoped read has a domain adapter. Other steps produce local
    # rehearsal evidence only, including reversible mark and final attestation.
    if step.tier == 1:
        name = event.action.split(".")[0] + ".read"
        receipt = tools.execute(
            actor,
            channel,
            event.conversation,
            name,
            {},
            key=event.task,
            session=session,
        )
        require(receipt.capability == name and not receipt.nonbinding)
    else:
        require(step.tier in (0, 2, 3, 4))


def _authorization(event):
    return _hash(["confirm-synthetic-step", event.seal, event.completed])


@transaction.atomic
def review(actor, channel, task, data, *, session=None):
    """Trusted PWA review only. Never supply this token to an assistant."""
    require(type(task) is UUID)
    first = _last(task)
    require(first and first.actor_id == actor.pk)
    plan = tools.task_plan(first.action)
    version = _scope(actor, channel, first.conversation, plan, session)
    event = _last(task)
    normalized = normalize(plan[-1][1], data)
    require(
        event.state == "awaiting_confirmation"
        and event.version == version
        and event.expires_at > timezone.now()
        and event.payload_hash == _hash(normalized)
    )
    return dict(
        step=plan[event.completed][0],
        revision=event.sequence,
        payload=normalized,
        expires=event.expires_at,
        approval=_authorization(event),
    )


@transaction.atomic
def advance(
    actor, channel, task, command, *, revision, data=None, approval=None, session=None
):
    """Called by trusted workspace code. One step per revision, never auto-confirm."""
    require(type(task) is UUID and type(revision) is int)
    first = _last(task)
    require(first and first.actor_id == actor.pk)
    plan = tools.task_plan(first.action)
    version = _scope(actor, channel, first.conversation, plan, session)
    event = _last(task)  # serialized by MD2 actor lock
    require(event.sequence == revision and event.state not in TERMINAL)
    if event.expires_at <= timezone.now():
        return _append(event, "expired")
    if command in ("cancel", "escalate"):
        return _append(event, "cancelled" if command == "cancel" else "escalated")
    require(version == event.version)
    payload = _hash(normalize(plan[-1][1], data))
    if command == "clarify":
        require(event.state == "clarification")
        event.payload_hash = payload
        return _checkpoint(event, plan)
    require(event.payload_hash == payload)
    _, step = plan[event.completed]
    if step.confirmation:
        require(
            command == "confirm"
            and event.state == "awaiting_confirmation"
            and type(approval) is str
            and approval.isascii()
            and constant_time_compare(approval, _authorization(event))
        )
    else:
        require(command == "run" and event.state == "drafted" and approval is None)
    _append(event, "authorized")
    _append(event, "executing")
    try:
        with transaction.atomic():
            _perform(actor, channel, event, step, session)
            require(timezone.now() < event.expires_at)
    except ValidationError:
        return _append(event, "partial" if event.completed else "failed")
    if event.completed + 1 == len(plan):
        return _append(event, "completed")
    event = _append(event, "drafted")
    if plan[event.completed][1].confirmation:
        return _append(event, "awaiting_confirmation")
    return event


def _heads():
    return Event.objects.filter(
        pk__in=Subquery(
            Event.objects.values("task").annotate(last=Max("pk")).values("last")
        )
    )


def health():
    return dict(
        states=dict(_heads().values_list("state").annotate(Count("pk"))),
        provider_calls=0,
        ceiling_pesewas=0,
    )


@shared_task(**OPTIONS)
def expire_tasks():
    # Redis/Celery carries no identity, payload or grant. Never replay user actions.
    overdue = (
        _heads().exclude(state__in=TERMINAL).filter(expires_at__lte=timezone.now())
    )
    for task, actor in overdue.values_list("task", "actor_id")[:100]:
        with transaction.atomic():
            from django.contrib.auth.models import User

            User.objects.select_for_update().get(pk=actor)
            event = _last(task)
            if event.state not in TERMINAL and event.expires_at <= timezone.now():
                _append(event, "expired")
