"""Read-only MD8.A configuration report; no database or provider calls."""
from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Inspect MD8 foundation mode and synthetic budget without sending messages."

    def handle(self, *args, **options):
        config = settings.MD8_COMMUNICATION
        self.stdout.write(f"MD8 mode: {config.mode}")
        self.stdout.write(f"Synthetic daily attempt ceiling: {config.daily_attempt_limit}")
        self.stdout.write(f"Usage alert threshold: {config.alert_percent}%")
        self.stdout.write(f"Future transport timeout: {config.timeout_seconds}s")
        self.stdout.write("Live WhatsApp/SMS unavailable; no actual provider usage or delivery certified.")
