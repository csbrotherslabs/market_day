"""Serialize access decisions and the audit record on the one local gate."""
import re
import secrets
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.timezone import now

from .models import Event, Gate, Membership, Tester, Ticket

ACTIONS = ("status", "open", "stop", "invite", "revoke", "suspend", "reactivate", "assign")
TTL = timedelta(minutes=15)


def require(condition):
    if not condition:
        raise PermissionDenied("Testing access unavailable")


def locked():
    require(getattr(settings, "MD14_UAT", False))
    return Gate.objects.select_for_update().get(pk=1)


def record(gate, action, member=None, actor="local-operator"):
    Event.objects.create(epoch=gate.generation, action=action, actor=actor,
                         subject=member.tester.alias if member else "",
                         role=member.role if member else "")


@transaction.atomic
def operate(action, alias=None, role=None):
    gate = locked()
    require(action in ACTIONS)
    if action in ("open", "stop", "status"):
        require(alias is None and role is None)
        if action == "status":
            return f"Local access {'open' if gate.opened else 'closed'}, epoch {gate.generation}"
        if action == "open":
            from .operations import active
            require(not active() and not gate.opened and not settings.MD13_EMERGENCY_STOP)
            gate.opened = True
        else:
            from .field import clear
            clear(gate)
            gate.opened = False
            gate.generation += 1
            Ticket.objects.filter(used=None, revoked=None).update(revoked=now())
        gate.save()
        record(gate, action)
        return
    require(alias not in ("anonymous", "local-operator"))
    require(re.fullmatch(r"[a-z][a-z0-9-]{2,23}", alias or ""))
    require(role in Membership.Role.values if action in ("invite", "assign") else role is None)
    tester = Tester.objects.filter(alias=alias).first()
    if not tester:
        require(action == "invite")
        tester = Tester.objects.create(alias=alias)
        Membership.objects.create(tester=tester, role=role)
    member = tester.membership
    if action == "invite":
        require(gate.opened and tester.active and role == member.role and not settings.MD13_EMERGENCY_STOP)
    elif action == "assign":
        require(role != member.role)
        member.role = role
        member.save(update_fields=["role"])
    elif action in ("suspend", "reactivate"):
        require(tester.active == (action == "suspend"))
        tester.active = action == "reactivate"
    # Replacing a link, changing authority or revoking always ends the old session.
    tester.generation += 1
    tester.save()
    Ticket.objects.filter(member=member, used=None, revoked=None).update(revoked=now())
    record(gate, action, member)
    if action == "invite":
        token = secrets.token_urlsafe(32)
        Ticket.objects.create(member=member, digest=sha256(token.encode()).hexdigest(),
                              generation=tester.generation, epoch=gate.generation, expires=now()+TTL)
        return token


@transaction.atomic
def redeem(request):
    gate = locked()
    if getattr(settings, "FIELD_WINDOW", None):
        recent = Event.objects.filter(epoch=gate.generation, action="field denied",
                                      at__gt=now()-timedelta(minutes=1))
        if recent.order_by("-pk")[19:20].exists():
            return False
    token = request.POST.get("ticket", "")
    ticket = None
    if gate.opened and not settings.MD13_EMERGENCY_STOP and re.fullmatch(r"[\w-]{43}", token, re.ASCII):
        ticket = Ticket.objects.select_related("member__tester").filter(
            digest=sha256(token.encode()).hexdigest(), epoch=gate.generation,
            used=None, revoked=None, expires__gt=now()).first()
    window = getattr(settings, "FIELD_WINDOW", None)
    audience = str(ticket.field_id) if ticket and ticket.field_id else None
    if not ticket or audience != window or not ticket.member.tester.active or (
            ticket.generation != ticket.member.tester.generation
            or request.POST.get("alias") != ticket.member.tester.alias
            or request.POST.get("consent") != "yes"):
        record(gate, "field denied" if window else "denied", actor="anonymous")
        return False
    member = ticket.member
    ticket.used = now()
    ticket.save(update_fields=["used"])
    first = member.joined is None
    if first:
        member.joined = now()
        member.save(update_fields=["joined"])
    request.session.flush()
    request.session["tester"] = [member.pk, ticket.generation, gate.generation]
    if ticket.field_id:
        request.session["field"] = str(ticket.field_id)
        request.session.set_expiry(gate.field_until)
    else:
        request.session.set_expiry(3600)
    record(gate, "joined" if first else "login", member, member.tester.alias)
    return True


def current(request, role=None):
    """Call inside the same atomic block as any protected read or mutation."""
    gate = locked()
    identity = request.session.get("tester")
    if gate.opened and not settings.MD13_EMERGENCY_STOP and identity and identity[2] == gate.generation:
        member = Membership.objects.select_related("tester").filter(
            pk=identity[0], joined__isnull=False, tester__active=True,
            tester__generation=identity[1]).first()
        if member and (role is None or member.role == role):
            return member
    return None
