"""Mock only. The principal never crosses the provider boundary."""

from uuid import UUID
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from core_app.grants import live_grants
from core_app.models import LumiRequest, LumiExecution
from core_app.services import record_audit
from .config import enabled, suspended
from .policy import owner
from .conversations import accept, response
from .providers import MockProvider, Provider


def answer(provider: Provider, topic):
    try:
        value = provider.reply(topic)
    except (TimeoutError, ValueError, ConnectionError):
        return "failed"
    return topic if type(value) is str and value == topic else "failed"


@transaction.atomic
def process(request_id, *, principal=None):
    if not enabled() or type(request_id) is not UUID:
        return
    owner_id = (
        LumiRequest.objects.filter(pk=request_id)
        .values_list("owner_id", flat=True)
        .first()
    )
    if not owner_id:
        return
    actor = User.objects.select_for_update().get(pk=owner_id)
    row = LumiRequest.objects.select_for_update().get(pk=request_id)
    if LumiExecution.objects.filter(request=row).exists():
        return
    now = timezone.now()
    if now >= row.expires_at:
        code = "expired"
    elif (
        suspended(actor.pk)
        or actor.profile.session_generation != row.generation
        or not live_grants().filter(pk=row.grant_id, user=actor, role=row.role).exists()
    ):
        code = "denied"
    elif row.channel == "personnel":
        # Worker has no authenticated staff session. Never reconstruct MFA.
        if principal is None:
            return

        user, grant = owner(principal, row.channel)
        if user.pk != owner_id or grant.pk != row.grant_id:
            raise PermissionDenied
        code = answer(MockProvider(), row.topic)
    else:
        required_scope = "SELF" if row.role == "BUYER" else "OWNED"
        code = (
            answer(MockProvider(), row.topic)
            if row.grant.scope == required_scope
            else "denied"
        )
    finished = timezone.now()
    if finished >= row.expires_at:
        code = "expired"
    result = LumiExecution.objects.create(
        request=row, result=code, finished_at=finished
    )
    record_audit(actor, "lumi." + code, result, correlation_id=row.pk)


@transaction.atomic
def submit(actor, envelope, *, background=False):
    if type(background) is not bool or (
        background and type(envelope) is dict and envelope.get("channel") == "personnel"
    ):
        raise PermissionDenied
    row, created = accept(actor, envelope)
    if background:
        if created:
            from .jobs import dispatch

            transaction.on_commit(lambda: dispatch(str(row.pk)))
    else:
        process(row.pk, principal=actor)
    return response(actor, row.pk)


class _Breaker:
    """Short-lived failure counters only. Never cache private results."""

    key = "md11:mock:classification:failures"

    def open(self):
        from django.core.cache import cache

        return cache.get(self.key, 0) >= 3

    def fail(self):
        from django.core.cache import cache

        if not cache.add(self.key, 1, timeout=30):
            try:
                cache.incr(self.key)
            except ValueError:
                cache.add(self.key, 1, timeout=30)


@transaction.atomic
def interpret(actor, channel, identifier, prompt, *, session=None):
    """Internal synchronous rehearsal. No broker payload or operational tools."""
    from core_app.auth_security import _consume
    from core_app.models import Market, CatalogProduct
    from core_app.services import record_audit
    from .context import current
    from .intents import MockClassifier, evaluate, unavailable

    row, grant, data = current(actor, channel, identifier, session)
    if row.archived:
        raise PermissionDenied
    if not _consume("md11_intent", "actor", str(actor.pk), 60, 10) or not _consume(
        "md11_intent", "global", "all", 60, 200
    ):
        return unavailable()
    records = {
        key: {"id": value} for key, value in data["refs"].items() if key != "cart"
    }
    for key, model, columns in (
        ("market", Market, ("name",)),
        ("product", CatalogProduct, ("name", "unit")),
    ):
        if key in records:
            details = (
                model.objects.filter(pk=records[key]["id"], active=True)
                .values(*columns)
                .first()
            )
            if not details:
                raise PermissionDenied
            records[key].update(details)
    from .safety import screen, handoff, monitor

    route = screen(prompt, records)
    result = (
        handoff(route, prompt)
        if route
        else evaluate(
            prompt, records, timezone.now().isoformat(), MockClassifier(), _Breaker()
        )
    )
    # Recheck revocation and expiry after classification.
    current(actor, channel, identifier, session)
    correlation = monitor(grant, data["refs"], result.status, route)
    record_audit(
        grant.user,
        "lumi.intent." + result.status,
        row,
        correlation_id=correlation or row.pk,
    )
    return result
