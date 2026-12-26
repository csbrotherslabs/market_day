"""Operator-only synthetic exercises. No web route or alpha profile can activate these."""
from datetime import timedelta
from hashlib import sha256
import re
from secrets import token_urlsafe
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.utils.timezone import now

from .auth_security import revoke_sessions
from .communications.phone_identity import _session, eligible
from .models import Market, PhoneIdentity, RehearsalEvent as Event, User

SCENARIOS = tuple(f"T{i:02}" for i in range(1, 16))
MEMBERSHIP = ("joined", "suspended", "removed", "closed")
ROUTES = ("checkout", "route", "confirmation", "workspace", "proof", "worker", "handoff")


def require(ok):
    if not ok:
        raise PermissionDenied("Rehearsal unavailable")


def boundary():
    db = connection.settings_dict
    require(settings.DJANGO_ENV == "test" and getattr(settings, "MD13_REHEARSAL", False)
            and connection.vendor == "postgresql" and db["HOST"] in ("localhost", "127.0.0.1")
            and (db["NAME"].startswith("test_") or
                 (db["NAME"], db["USER"], db["PORT"]) == ("md13_founder", "md13_fixture", "57413"))
            and settings.MD8_COMMUNICATION.mode == settings.MD9_PAYMENT.mode == "mock"
            and not settings.MD7_MAPBOX_LIVE)


def digest(value):
    return sha256(value.encode()).hexdigest()


def operator(user):
    require(User.objects.filter(pk=user.pk, username="md13-operator", is_active=False,
                                is_staff=False, is_superuser=False).exists())


@transaction.atomic
def start(actor, market, revision):
    boundary()
    operator(actor)
    require(not settings.MD13_EMERGENCY_STOP and re.fullmatch("[0-9a-f]{40}", revision)
            and market.active and market.country_ref_id == "GH")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(130059)")
    require(not Event.objects.exists())
    return Event.objects.create(run=uuid4(), actor=actor, market=market, kind="opened",
                                reference=revision, expires_at=now() + timedelta(hours=24)).run


def locked(run, *, containment=False):
    boundary()
    rows = Event.objects.filter(run=run)
    root = rows.select_for_update().filter(kind="opened").first()
    require(root and not rows.filter(kind="closed").exists())
    if not containment:
        require(not settings.MD13_EMERGENCY_STOP and root.expires_at > now()
                and Market.objects.filter(pk=root.market_id, active=True).exists())
    return root, rows


def append(root, kind, actor=None, **fields):
    return Event.objects.create(run=root.run, market_id=root.market_id, kind=kind,
                                actor_id=actor or root.actor_id, **fields)


@transaction.atomic
def issue(run, actor, phone_key):
    root, rows = locked(run)
    operator(actor)
    require(root.actor_id == actor.pk and re.fullmatch("[0-9a-f]{64}", phone_key)
            and not rows.filter(kind__in=("joined", "removed")).exists())
    bearer = token_urlsafe(32)
    append(root, "issued", digest=digest(bearer), phone_key=phone_key, expires_at=root.expires_at)
    return bearer


@transaction.atomic
def bind(run, bearer, session):
    root, rows = locked(run)
    invitation = rows.filter(kind__in=("issued", "bound", "joined", "revoked")).last()
    require(invitation and invitation.kind == "issued" and invitation.digest == digest(bearer))
    append(root, "bound", binding=_session(session), phone_key=invitation.phone_key,
           expires_at=min(root.expires_at, now() + timedelta(minutes=10)))


@transaction.atomic
def redeem(run, session, user):
    root, rows = locked(run)
    pending = rows.filter(kind__in=("issued", "bound", "joined", "revoked")).last()
    require(pending and pending.kind == "bound" and pending.expires_at > now()
            and pending.binding == _session(session))
    claim = PhoneIdentity.objects.select_for_update().filter(
        user=user, phone_key=pending.phone_key, revoked_at=None, method="MOCK_OTP",
        request__purpose="REGISTER", request__state="COMPLETED",
        request__session_key=pending.binding, request__created_at__gte=pending.created_at).first()
    require(claim and eligible(User.objects.get(pk=user.pk)))
    return append(root, "joined", actor=user.pk, binding=pending.binding, phone_key=claim.phone_key).pk


@transaction.atomic
def authorize(run, user, session, generation, market_id, action):
    root, rows = locked(run)
    member = rows.filter(kind__in=MEMBERSHIP).last()
    require(member and member.kind == "joined" and member.pk == generation
            and member.actor_id == user.pk and member.binding == _session(session)
            and root.market_id == market_id and action in ROUTES
            and eligible(User.objects.get(pk=user.pk))
            and PhoneIdentity.objects.filter(user=user, phone_key=member.phone_key, revoked_at=None).exists())
    return True


@transaction.atomic
def contain(run, actor, action):
    root, rows = locked(run, containment=True)
    operator(actor)
    require(root.actor_id == actor.pk)
    member = rows.filter(kind__in=MEMBERSHIP).last()
    if action == "revoked":
        require(not member)
    elif action != "closed":
        require(member and ((action == "suspended" and member.kind == "joined") or
                            (action == "removed" and member.kind in ("joined", "suspended"))))
    if member and member.kind == "joined":
        revoke_sessions(member.actor)
        User.objects.filter(pk=member.actor_id).update(is_active=False)
    append(root, action)


def progress(rows):
    states = {key: "pending" for key in SCENARIOS}
    for event in rows.filter(scenario__in=SCENARIOS).order_by("pk"):
        states[event.scenario] = event.kind
    return states


@transaction.atomic
def record(run, actor, scenario, decision, evidence, severity=""):
    root, rows = locked(run)
    operator(actor)
    require(actor.pk == root.actor_id and scenario in SCENARIOS and re.fullmatch("[0-9a-f]{64}", evidence))
    require(rows.filter(kind="simulated").exists())
    states = progress(rows)
    require(scenario == next((s for s in SCENARIOS if states[s] != "passed"), None))
    allowed = {"pending": ("passed", "defect"), "defect": ("fixed",),
               "fixed": ("retested", "defect"), "retested": ("passed", "defect")}
    require(decision in allowed[states[scenario]] and not rows.filter(digest=evidence).exists())
    require(severity in ("P0", "P1", "P2", "P3") if decision == "defect" else not severity)
    append(root, decision, scenario=scenario, digest=evidence, severity=severity)


def score(run):
    boundary()
    rows = Event.objects.filter(run=run)
    root = rows.get(kind="opened")
    states = progress(rows)
    return dict(revision=root.reference, scenarios=states, simulated=rows.filter(kind="simulated").exists(),
                defects=list(rows.filter(kind="defect").values("scenario", "severity")),
                next=next((s for s in SCENARIOS if states[s] != "passed"), None),
                closed=rows.filter(kind="closed").exists(), expired=root.expires_at <= now(),
                admission=False, release="NO-GO", mandatory=["Pillow", "PostGIS"],
                outstanding=["G qualification", "staffed drill", "device tests", "founder authorization"])
