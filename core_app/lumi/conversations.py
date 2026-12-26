"""One synthetic turn per conversation until the Batch B lifecycle is approved."""

from datetime import timedelta
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from core_app.auth_security import _consume
from core_app.models import LumiRequest
from core_app.services import record_audit
from .contracts import Request
from .policy import owner
from .responses import present


@transaction.atomic
def accept(actor, envelope):
    request = Request.parse(envelope)
    user, grant = owner(actor, request.channel)
    binding = dict(
        owner=user,
        grant=grant,
        generation=user.profile.session_generation,
        role=grant.role,
        channel=request.channel,
        topic=request.topic,
    )
    prior = LumiRequest.objects.filter(owner=user, replay_key=request.key)
    if prior.exists():
        row = prior.filter(**binding).first()
        if not row:
            raise PermissionDenied
        return row, False
    if not _consume("md11", "actor", str(user.pk), 60, 10) or not _consume(
        "md11", "global", "all", 60, 200
    ):
        raise PermissionDenied
    now = timezone.now()
    row = LumiRequest.objects.create(
        **binding,
        replay_key=request.key,
        created_at=now,
        expires_at=now + timedelta(minutes=5)
    )
    record_audit(user, "lumi.accept", row, correlation_id=row.pk)
    return row, True


@transaction.atomic
def response(actor, request_id):
    row = LumiRequest.objects.filter(pk=request_id, owner_id=actor.pk).first()
    if not row:
        raise PermissionDenied
    user, grant = owner(actor, row.channel)
    if (row.grant_id, row.role, row.generation) != (
        grant.pk,
        grant.role,
        user.profile.session_generation,
    ):
        raise PermissionDenied
    return present(row)
