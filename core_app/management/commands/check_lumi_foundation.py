"""Metadata only. No provider, worker, customer or record identifiers."""

from django.core.management import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, F, Q, CharField
from django.db.models.functions import Cast, Concat
from django.db.models import Value
from django.utils import timezone
from core_app.management.commands.check_geospatial_integrity import preflight
from core_app.models import AuditEvent, LumiRequest, LumiExecution


class Command(BaseCommand):
    help = "Read-only Lumi foundation structural audit on quiescent PostgreSQL."

    def handle(self, *args, **options):
        preflight(True)
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                )
                cursor.execute(
                    """SELECT count(*) FROM pg_trigger
                 WHERE tgname='md11_guard' AND NOT tgisinternal AND tgenabled IN ('A','O')
                 AND tgfoid='md11_preserve()'::regprocedure AND tgtype=27 AND tgqual IS NULL
                 AND tgrelid IN ('core_app_lumirequest'::regclass,'core_app_lumiexecution'::regclass)"""
                )
                guards = cursor.fetchone()[0]

            def events(model, action, actor, key):
                return Exists(
                    AuditEvent.objects.filter(
                        target_type=model,
                        action=action,
                        actor_id=OuterRef(actor),
                        correlation_id=OuterRef(key),
                        target_id=Cast(OuterRef("pk"), CharField()),
                    )
                )

            accepted = events("LumiRequest", "lumi.accept", "owner_id", "pk")
            done = events(
                "LumiExecution",
                Concat(Value("lumi."), OuterRef("result"), output_field=CharField()),
                "request__owner_id",
                "request_id",
            )
            invalid = LumiRequest.objects.exclude(
                accepted, owner_id=F("grant__user_id"), role=F("grant__role")
            ).count()
            invalid += LumiExecution.objects.exclude(
                done,
                Q(result="expired", finished_at__gte=F("request__expires_at"))
                | (
                    Q(finished_at__lt=F("request__expires_at"))
                    & (
                        Q(result=F("request__topic"))
                        | Q(result__in=("denied", "failed"))
                    )
                ),
                finished_at__gte=F("request__created_at"),
            ).count()
            overdue = LumiRequest.objects.filter(
                execution__isnull=True, expires_at__lte=timezone.now()
            ).count()
            self.stdout.write(
                f"Lumi guards {guards}/2. Invalid links {invalid}. Overdue {overdue}."
            )
            if guards != 2 or invalid or overdue:
                raise CommandError("Lumi integrity or recovery requires review.")
