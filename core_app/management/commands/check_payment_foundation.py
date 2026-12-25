"""Read-only configuration report. Not financial or production readiness."""
from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Inspect MD9.A payment foundation without provider, order or ledger operations."

    def handle(self, *args, **options):
        config = settings.MD9_PAYMENT
        self.stdout.write(f"MD9 mode: {config.mode}")
        self.stdout.write("Supported transaction currency: GHS (exact pesewas)")
        self.stdout.write(f"Synthetic instance attempt ceiling: {config.attempt_limit}")
        self.stdout.write(f"Future provider timeout: {config.timeout_seconds}s")
        self.stdout.write("No approved commercial rates, live provider, actual collection or payout enabled.")
        self.stdout.write("Synthetic PostgreSQL ledger only; run check_ledger_integrity for retained accounting evidence.")
        self.stdout.write("Historical orders are not certified as paid. Production readiness not asserted.")
