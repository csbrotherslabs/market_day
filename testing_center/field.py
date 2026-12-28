"""One short-lived, campaign-scoped tester listener. No tunnel management."""
from datetime import timedelta
import re
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponseNotFound
from django.utils.timezone import now

from .access import locked, operate, record, require
from .models import Campaign, Ticket


def valid_host(host):
    return bool(host and len(host) <= 253 and re.fullmatch(
        r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host
    ) and not host.endswith((".local", ".localhost")))


def live(gate):
    return bool(gate.opened and gate.field_id and gate.field_until
                and gate.field_until > now() and not settings.MD13_EMERGENCY_STOP
                and gate.field_campaign_id and not gate.field_campaign.archived)


@transaction.atomic
def start(campaign_id, host, window):
    gate = locked()
    require(valid_host(host) and gate.opened and not settings.MD13_EMERGENCY_STOP)
    require(not live(gate))
    campaign = Campaign.objects.filter(pk=campaign_id, archived=False).first()
    require(campaign and (hasattr(campaign, "round") or not campaign.runs.exists()))
    require(not campaign.runs.filter(founderdecision__verdict="hold").exists())
    gate.field_id = UUID(window)
    gate.field_host = host
    gate.field_campaign = campaign
    gate.field_until = now() + timedelta(hours=1)
    gate.save()
    record(gate, f"field start #{campaign.pk}")


def clear(gate):
    if gate.field_id:
        Ticket.objects.filter(field_id=gate.field_id, used=None, revoked=None).update(revoked=now())
    gate.field_id = gate.field_until = gate.field_campaign = None
    gate.field_host = ""


@transaction.atomic
def stop(window=None):
    gate = locked()
    if window is None or str(gate.field_id) == window:
        clear(gate)
        gate.save()
        record(gate, "field stop")


@transaction.atomic
def invite(alias, role):
    gate = locked()
    require(live(gate))
    campaign = gate.field_campaign
    require(hasattr(campaign, "round") or not campaign.runs.exists())
    token = operate("invite", alias, role)
    ticket = Ticket.objects.get(member__tester__alias=alias, used=None, revoked=None)
    if hasattr(campaign, "round"):
        require(ticket.member_id in campaign.round.roster.values())
    ticket.field_id = gate.field_id
    ticket.expires = min(ticket.expires, gate.field_until)
    ticket.save(update_fields=["field_id", "expires"])
    record(gate, "field invite", ticket.member)
    return f"https://{gate.field_host}/uat/join/#{token}"


def boundary(handler):
    def dispatch(request):
        if (request.META.get("REMOTE_ADDR") != "127.0.0.1"
                or not request.is_secure()
                or request.META.get("HTTP_HOST") != settings.FIELD_HOST
                or request.method not in ("GET", "HEAD", "POST")
                or (request.method == "POST" and
                    request.headers.get("Origin") != "https://" + settings.FIELD_HOST)):
            return HttpResponseNotFound()
        response = handler(request)
        response["Cache-Control"] = "private, no-store"
        response["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        response["X-Content-Type-Options"] = "nosniff"
        return response
    return dispatch


def authorize(request):
    # Called under the same transaction and gate lock as the protected action.
    gate = locked()
    if (not live(gate) or str(gate.field_id) != settings.FIELD_WINDOW
            or gate.field_host != settings.FIELD_HOST or request.session.get("founder")
            or request.session.get("tester") and request.session.get("field") != settings.FIELD_WINDOW):
        raise Http404
    request.field_campaign = gate.field_campaign_id
