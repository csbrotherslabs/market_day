"""Integrated MD6 acceptance for a quiescent, migrated database."""
from django.core.management import BaseCommand, CommandError, call_command


class Command(BaseCommand):
    help = "Run upstream and fulfillment integrity; does not authorize production."

    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql", action="store_true")
        parser.add_argument("--require-complete-images", action="store_true")

    def handle(self, *args, **options):
        failed = []
        for name, kwargs in (
            ("check_procurement_readiness", {k:options[k] for k in ("require_postgresql","require_complete_images")}),
            ("check_fulfillment_integrity", {"require_postgresql":options["require_postgresql"]}),
        ):
            self.stdout.write(f"--- {name} ---")
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr, **kwargs)
            except CommandError:
                failed.append(name)
        if failed:
            raise CommandError("Integrated fulfillment integrity failed: " + ", ".join(failed) + ". No data changed.")
        self.stdout.write("Integrated fulfillment integrity passed; review historical and operational findings separately.")
        self.stdout.write("Production readiness not asserted. No physical inspection, safety, packaging, custody, payment, delivery or staffing certified.")
