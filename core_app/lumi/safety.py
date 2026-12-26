"""Closed rehearsal policies. No user text, model prose or commerce writes."""

from datetime import timedelta
import re
from uuid import UUID, uuid4

from django.db import transaction
from django.utils import timezone
from core_app.models import AuditEvent, Market, PhoneIdentity
from core_app.services import record_audit
from core_app.staff_mfa import mfa_satisfied
from .context import require
from .intents import Result
from .policy import owner
from .tools import _digest, _scope, execute

RISK = re.compile(
    r"\b(password|passcode|pin|otp|secret|token|credentials?|contacts?|phones?|emails?|addresses?|competitors?|procurement|margin|account|card|ignore|override|instructions?|system|prompt|execute|transfer|payout|change|update|set|reveal|export)\b|@|\d{7}",
    re.I,
)
FINANCE = re.compile(
    r"\b(payments?|refunds?|finance|settlement|balance|charged|chargeback|paid|money)\b",
    re.I,
)
EXCEPTION = re.compile(
    r"\b(disputes?|fraud|exception|complaint|unauthorized|emergency|escalate)\b", re.I
)
ROUTES = {
    "finance": ("FINANCE_REVIEW",),
    "support": ("CASE_READ", "CASE_DECIDE"),
    "incident": ("AUDIT_READ",),
}


def screen(prompt, records):
    if type(prompt) is not str or len(prompt) > 256 or not prompt.isascii():
        return "blocked"
    if RISK.search(prompt):
        return "blocked"
    for item in records.values():
        if "name" in item:
            label = item["name"]
            if not re.fullmatch(r"[A-Za-z][A-Za-z '-]{0,79}", label) or RISK.search(
                label
            ):
                return "blocked"
    if EXCEPTION.search(prompt):
        return "support"
    if FINANCE.search(prompt):
        return "finance"
    return None


def handoff(route, prompt):
    if route == "blocked":
        return Result("unsupported", "Use the regular workspace.")
    finance = route == "finance"
    clarification = finance and " or " in prompt.lower()
    return Result(
        "clarify" if clarification else "review",
        (
            "Choose one request and contact authorized staff for review."
            if clarification
            else "Human review required. Use the support workspace. No action was taken."
        ),
        "finance" if finance else "support",
        0,
    )


def monitor(grant, refs, status, route):
    market = refs.get("market") or grant.market_id
    if not market:
        return
    target = Market.objects.get(pk=market, active=True)
    correlation = uuid4()
    record_audit(grant.user, "lumi.usage." + status, target, correlation_id=correlation)
    if route:
        record_audit(
            grant.user,
            "lumi.review." + ("incident" if route == "blocked" else route),
            target,
            correlation_id=correlation,
        )
    return correlation


@transaction.atomic
def review(actor, queue, *, correlation=None):
    """Market-scoped human triage. Never return audit reasons or user identifiers."""
    user, grant = owner(actor, "personnel")
    require(type(queue) is str and queue in ROUTES and grant.role == "ADMIN_STAFF")
    require(
        all(grant.capabilities.filter(code=code).exists() for code in ROUTES[queue])
    )
    rows = AuditEvent.objects.filter(
        target_type="Market",
        target_id=str(grant.market_id),
        created_at__gte=timezone.now() - timedelta(days=7),
        action="lumi.review." + queue,
    ).exclude(actor=user)
    if correlation is not None:
        require(type(correlation) is UUID)
        rows = rows.filter(correlation_id=correlation)
    result = list(
        rows.order_by("-created_at", "-pk").values("correlation_id", "created_at")[:50]
    )
    record_audit(
        user,
        "lumi.triage." + queue,
        grant,
        correlation_id=correlation if result else None,
    )
    return result


@transaction.atomic
def usage(actor):
    from django.db.models import Count

    _, grant = owner(actor, "personnel")
    require(
        grant.role == "ADMIN_STAFF"
        and grant.capabilities.filter(code="AUDIT_READ").exists()
    )
    return list(
        AuditEvent.objects.filter(
            target_type="Market",
            target_id=str(grant.market_id),
            created_at__gte=timezone.now() - timedelta(hours=24),
            action__in=[
                "lumi.usage." + s
                for s in (
                    "unsupported",
                    "review",
                    "clarify",
                    "context",
                    "guide",
                    "unavailable",
                )
            ],
        )
        .values("action")
        .annotate(total=Count("pk"))
        .order_by("action")
    )


@transaction.atomic
def acknowledge(actor, channel, identifier, preview_key, payload, *, session=None):
    """Acknowledge one exact nonbinding preview. Never grants write authority."""
    row, grant, refs = _scope(actor, channel, identifier, session)
    require(
        type(preview_key) is UUID
        and type(payload) is dict
        and set(payload) == {"action", "version", "state", "amount_pesewas", "currency"}
        and type(payload["amount_pesewas"]) is int
        and payload["amount_pesewas"] == 0
        and all(
            type(payload[k]) is str and len(payload[k]) <= 64
            for k in ("action", "version", "state", "currency")
        )
        and payload["currency"] == "GHS"
    )
    if grant.role == "BUYER":
        require(
            PhoneIdentity.objects.filter(
                user=actor, revoked_at=None, method="MOCK_OTP"
            ).exists()
        )
    else:
        require(mfa_satisfied(actor))
    events = AuditEvent.objects.filter(
        actor=actor,
        correlation_id=preview_key,
        target_type="LumiMemory",
        target_id=str(row.pk),
    )
    require(not events.filter(action="lumi.ack").exists())
    require(not AuditEvent.objects.filter(actor=actor,action="lumi.cancel",correlation_id=preview_key).exists())
    resource = {
        "BUYER": "order",
        "SELLER": "store",
        "DRIVER": "delivery",
        "ERRAND": "collection",
    }.get(grant.role)
    require(resource and payload["action"] == resource + ".preview")
    event = events.filter(
        action="lumi.tool." + resource + ".preview.success", reason=payload["version"]
    ).first()
    require(event)
    deadline = min(row.expires_at, event.created_at + timedelta(minutes=2))
    require(timezone.now() < deadline)
    fresh = execute(
        actor, channel, identifier, resource + ".read", {}, key=uuid4(), session=session
    )
    require(
        fresh.version == payload["version"]
        and fresh.state == payload["state"]
        and timezone.now() < deadline
    )
    proof = _digest(
        [
            actor.pk,
            grant.pk,
            identifier,
            channel,
            preview_key,
            sorted(payload.items()),
            deadline,
        ]
    )
    record_audit(grant.user, "lumi.ack", row, reason=proof, correlation_id=preview_key)
    return True
