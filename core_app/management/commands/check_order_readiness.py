"""MD4 integrated, read-only qualification of a quiescent migrated database."""
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


class Command(BaseCommand):
    help = "Check identity, commercial and transaction integrity; does not authorize release."

    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql", action="store_true")
        parser.add_argument("--require-complete-images", action="store_true")

    def handle(self, *args, **options):
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Unapplied migrations; qualify the migrated candidate.")
        failed = []
        for name, kwargs in (
            ("check_identity_integrity", {}),
            ("check_role_grants", {}),
            ("check_identity_readiness", {}),
            ("check_marketplace_readiness", {
                "require_postgresql": options["require_postgresql"],
                "require_complete_images": options["require_complete_images"],
            }),
            ("check_order_integrity", {}),
        ):
            self.stdout.write(f"--- {name} ---")
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr, **kwargs)
            except CommandError:
                failed.append(name)
        if options["require_postgresql"] and connection.vendor != "postgresql":
            failed.append("PostgreSQL backend")
        if failed:
            raise CommandError("Integrated order integrity failed: " + ", ".join(failed) + ". No data changed.")
        self.stdout.write("Integrated order integrity passed; review historical and operational findings separately.")
        self.stdout.write("Production readiness not asserted. Payment, physical stock, delivery and staffing are not independently certified.")
