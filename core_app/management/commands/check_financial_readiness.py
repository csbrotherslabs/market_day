"""Integrated MD1–MD9 qualification, with no live payment access."""
from django.core.management import BaseCommand, CommandError, call_command
from core_app.management.commands.check_geospatial_integrity import preflight


class Command(BaseCommand):
    help = "Run integrated MD1–MD9 structural qualification on quiescent PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql", action="store_true", help="PostgreSQL is always required for MD9.")
        parser.add_argument("--require-postgis", action="store_true")
        parser.add_argument("--require-complete-images", action="store_true")
        parser.add_argument("--require-mock-config", action="store_true", help="Require explicit MD8 and MD9 mock configuration.")

    def handle(self, *args, **opts):
        preflight(True)
        failed = []
        for name, kwargs in (
            ("check_communication_readiness", dict(require_postgresql=True,
                require_postgis=opts["require_postgis"], require_complete_images=opts["require_complete_images"],
                require_mock_config=opts["require_mock_config"])),
            ("check_financial_integrity", dict(require_mock_config=opts["require_mock_config"])),
        ):
            self.stdout.write(f"--- {name} ---")
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr, **kwargs)
            except CommandError:
                failed.append(name)
        if failed:
            raise CommandError("Integrated MD1–MD9 integrity failed: " + ", ".join(failed))
        self.stdout.write("Integrated MD1–MD9 structural integrity passed. Production readiness NOT asserted.")
        self.stdout.write("Open gates: Ghana PSP qualification, accountant/legal funds flow, commercial policies, actual bank settlement, staffing/MFA, live mapping/communications, PostGIS, device and dependency qualification.")
