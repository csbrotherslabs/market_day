from django.core.management import BaseCommand, CommandError, call_command
from django.db import transaction, connection
from core_app.intelligence.integrity import GUARDED, inspect, protected
from core_app.management.commands.check_geospatial_integrity import preflight


class Command(BaseCommand):
    help = "Read-only MD10 PostgreSQL qualification. Run on a quiescent candidate."

    def add_arguments(self, parser):
        parser.add_argument("--integrated", action="store_true")
        for name in ("postgis", "complete-images", "mock-config"):
            parser.add_argument("--require-" + name, action="store_true")

    def handle(self, *args, **opts):
        preflight(True)
        flags = {
            k: opts[k]
            for k in (
                "require_postgis",
                "require_complete_images",
                "require_mock_config",
            )
        }
        if opts["integrated"] or any(flags.values()):
            call_command(
                "check_financial_readiness",
                require_postgresql=True,
                stdout=self.stdout,
                stderr=self.stderr,
                **flags,
            )
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                )
            guards = protected()
            findings = inspect()
            self.stdout.write(f"MD10 preservation triggers {guards}/{len(GUARDED)}")
            for key, n in findings.items():
                self.stdout.write(f"Invalid {key} = {n}")
            if guards != len(GUARDED) or any(findings.values()):
                raise CommandError("MD10 evidence qualification failed.")
        self.stdout.write(
            "Structural checks passed. No price, delivery or production certification."
        )
