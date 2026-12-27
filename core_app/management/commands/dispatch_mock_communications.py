"""Explicit bounded operator run, never scheduled by default."""
from urllib.parse import urlsplit
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from core_app.communications.gateway import enabled, due_ids, stale_ids, recover_attempt
from core_app.tasks import process_communication_outbox


class Command(BaseCommand):
    help = "Recover stale mock reservations and dispatch committed due IDs; no live delivery."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-synthetic", action="store_true")
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument("--via-celery", action="store_true", help="Explicitly queue IDs on configured isolated broker")

    def handle(self, *args, **options):
        if not options["confirm_synthetic"] or not enabled() or not 1 <= options["limit"] <= 100:
            raise CommandError("Mock gateway and explicit synthetic confirmation required; limit 1–100.")
        if options["via_celery"]:
            broker = urlsplit(settings.CELERY_BROKER_URL)
            if broker.scheme != "redis" or broker.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise CommandError("Only an explicitly isolated loopback Redis broker is supported in this mock command.")
        recovered = sum(recover_attempt(pk) for pk in stale_ids(options["limit"]))
        ids = due_ids(options["limit"])
        for pk in ids:
            if options["via_celery"]:
                process_communication_outbox.apply_async(args=[str(pk)], retry=False)
            else:
                process_communication_outbox(str(pk))
        self.stdout.write(f"Ambiguous reservations held: {recovered}; due IDs {'queued' if options['via_celery'] else 'processed'}: {len(ids)}.")
