"""Local operator attestations. No remote commands, messaging or release authority."""
import re
from uuid import uuid4

from django.db import transaction
from django.utils.timezone import now

from .access import locked, operate, record, require
from .models import Custody, Defect, Evidence, IncidentEntry


def active():
    last = IncidentEntry.objects.order_by("-pk").first()
    return last if last and last.action != "closed" else None


def alias(value):
    require(re.fullmatch(r"[a-z][a-z0-9-]{2,23}", value or ""))
    return value


def reference(value):
    require(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9._-]{1,47}", value or ""))
    return value


@transaction.atomic
def duty(primary, backup):
    gate = locked()
    require(alias(primary) != alias(backup) and not gate.opened)
    require(not active() or not gate.primary)
    gate.primary, gate.backup = primary, backup
    gate.save(update_fields=["primary", "backup"])
    record(gate, "primary", actor=primary)
    record(gate, "backup", actor=backup)


def append(gate, incident, priority, action, actor, ref):
    return IncidentEntry.objects.create(
        incident=incident, priority=priority, action=action, actor=actor,
        primary=gate.primary, backup=gate.backup, reference=reference(ref),
    )


@transaction.atomic
def contain(priority, ref):
    gate = locked()
    require(priority in ("P0", "P1") and not active())
    operate("stop")
    return append(gate, uuid4(), priority, "contained", "system", ref)


@transaction.atomic
def transition(action, version, actor, ref):
    gate = locked()
    last = active()
    require(last and str(last.pk) == str(version) and not gate.opened)
    require(alias(actor) in (gate.primary, gate.backup))
    allowed = {
        "contained": ("ack",),
        "ack": ("handoff", "recovered"),
        "handoff": ("recovered",),
        "recovered": ("closed",),
    }
    require(action in allowed[last.action])
    if action == "recovered":
        require(actor == last.actor)
    elif action in ("handoff", "closed"):
        require(actor != last.actor)
    return append(gate, last.incident, last.priority, action, actor, ref)


def summary(gate):
    last = active()
    result = dict(primary=gate.primary, backup=gate.backup, local=gate.opened,
                  release="blocked", gates=["Pillow", "PostGIS"], transport="mock",
                  open_defects=Defect.objects.exclude(state="closed").count(),
                  retained_images=Evidence.objects.filter(removed=None).count(),
                  incident=None, escalate=False, owner=gate.primary)
    if last:
        entries = IncidentEntry.objects.filter(incident=last.incident).order_by("pk")
        minutes = int((now() - entries.first().at).total_seconds() // 60)
        escalate = last.action == "contained" and (last.priority == "P0" or minutes >= 15)
        result.update(incident=str(last.incident), priority=last.priority,
                      version=last.pk, state=last.action, minutes=minutes,
                      escalate=escalate, reference=last.reference,
                      owner=(gate.backup if escalate else gate.primary)
                      if last.action == "contained" else last.actor)
    for action in ("backup", "verified"):
        item = Custody.objects.filter(action=action).order_by("-pk").first()
        result["last_" + action] = item.at.isoformat() if item else None
    return result


def monitor():
    """Single sample, no notification side effects or automatic recovery."""
    from core_app.md13_ops import metrics, report
    from .field import live
    from .models import Gate

    values = metrics()
    sample = report(values)
    if not values.get("database") or not values.get("migrated"):
        return sample
    gate = Gate.objects.get(pk=1)
    state = summary(gate)
    sample["operations"] = dict(state, field=live(gate))
    if not gate.primary or not gate.backup:
        sample["alerts"].append(dict(code="unstaffed", owner="founder", severity="P1",
                                     transport="mock", escalate=True, action="assign duty"))
    if state["incident"]:
        sample["alerts"].append(dict(code="incident", owner=state["owner"] or "founder",
                                     severity=state["priority"], transport="mock",
                                     escalate=state["escalate"], action="remain contained"))
    return sample
