"""One-turn technical records. No free text, chat history or provider payload."""

from uuid import uuid4
from django.db import models
from django.db.models import Q, F
from .contracts import CHANNELS, TOPICS, RESULTS


class LumiRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    conversation_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    message_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    owner = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    grant = models.ForeignKey("core_app.RoleGrant", on_delete=models.PROTECT)
    generation = models.PositiveBigIntegerField()
    role = models.CharField(max_length=20)
    channel = models.CharField(max_length=12)
    topic = models.CharField(max_length=8)
    replay_key = models.UUIDField()
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        indexes = [models.Index(fields=["created_at", "id"], name="lumi_recovery")]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "replay_key"], name="lumi_owner_replay"
            ),
            models.CheckConstraint(
                condition=Q(topic__in=TOPICS, expires_at__gt=F("created_at"))
                & (
                    Q(channel=CHANNELS[0], role__in=("BUYER", "SELLER"))
                    | Q(
                        channel=CHANNELS[1],
                        role__in=("ADMIN_STAFF", "ERRAND", "QA", "DRIVER"),
                    )
                ),
                name="lumi_fixture_only",
            ),
        ]


class LumiExecution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    request = models.OneToOneField(
        LumiRequest, on_delete=models.PROTECT, related_name="execution"
    )
    response_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    provider = models.CharField(max_length=16, default="mock-v1")
    result = models.CharField(max_length=8)
    finished_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(result__in=RESULTS, provider="mock-v1"),
                name="lumi_mock_only",
            )
        ]
