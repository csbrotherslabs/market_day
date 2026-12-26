"""Read-only verification of MD12 task evidence on a quiescent PostgreSQL copy."""

from django.core.management import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import CharField, Exists, OuterRef, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from core_app.lumi import execution as engine
from core_app.management.commands.check_geospatial_integrity import preflight
from core_app.models import AuditEvent


def valid_step(previous, row):
    if not row.linked or not constant_time_compare(row.seal, engine._seal(row)):
        return False
    if not previous:
        return row.sequence == 1 and row.state == "proposed" and row.completed == 0
    edges = engine.EDGES.get(previous.state, ())
    if not edges or row.state not in (*edges, "cancelled", "expired", "escalated"):
        return False
    increment = previous.state == "executing" and row.state in ("completed", "drafted")
    return (
        row.sequence == previous.sequence + 1
        and row.completed == previous.completed + int(increment)
        and (
            row.payload_hash == previous.payload_hash
            or (
                previous.state == "clarification"
                and row.state == "drafted"
                and not previous.payload_hash
                and bool(row.payload_hash)
            )
        )
        and all(
            getattr(row, key) == getattr(previous, key)
            for key in ("actor_id", "conversation", "version", "action", "expires_at")
        )
    )


def inspect():
    now = timezone.now()
    audits = AuditEvent.objects.filter(
        actor_id=OuterRef("actor_id"),
        correlation_id=OuterRef("task"),
        target_type="LumiTaskEvent",
        target_id=Cast(OuterRef("pk"),CharField()),
        action=Concat(Value("lumi.task."), OuterRef("state")),
    )
    rows = engine.Event.objects.annotate(linked=Exists(audits)).order_by(
        "task", "sequence"
    )
    previous = None
    count = invalid = overdue = streams = 0
    for row in rows.iterator(chunk_size=500):
        if not previous or previous.task != row.task:
            if (
                previous
                and previous.state not in engine.TERMINAL
                and previous.expires_at <= now
            ):
                overdue += 1
            previous = None
            streams += 1
        count += 1
        invalid += int(not valid_step(previous, row))
        previous = row
    if (
        previous
        and previous.state not in engine.TERMINAL
        and previous.expires_at <= now
    ):
        overdue += 1
    return streams, count, invalid, overdue


class Command(BaseCommand):
    help = "Verify task stream positions, immutable guards, seals, transitions and audit links."

    def handle(self, *args, **options):
        preflight(True)
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                )
                cursor.execute("""
                SELECT EXISTS(SELECT 1 FROM pg_trigger
                    WHERE tgrelid='core_app_lumitaskevent'::regclass AND NOT tgisinternal
                    AND tgname='md12_immutable' AND tgenabled IN ('O','A')
                    AND tgfoid='md12_preserve()'::regprocedure AND tgtype=27 AND tgqual IS NULL),
                    (SELECT count(*) FROM pg_constraint
                    WHERE conrelid='core_app_lumitaskevent'::regclass AND convalidated
                    AND ((conname='md12_stream_position' AND contype='u')
                      OR (conname='md12_plan_bounds' AND contype='c')))""")
                immutable, constraints = cursor.fetchone()
            streams, count, invalid, overdue = inspect()
            self.stdout.write(
                f"MD12 immutable {immutable}, constraints {constraints}/2, streams {streams}, events {count}, invalid {invalid}, overdue {overdue}."
            )
            if not immutable or constraints != 2 or invalid or overdue:
                raise CommandError("MD12 evidence or recovery requires review.")
