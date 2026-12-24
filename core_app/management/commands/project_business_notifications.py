from django.core.management.base import BaseCommand, CommandError
from core_app.communications.notifications import enabled, pending_ids, project


class Command(BaseCommand):
    help = "Project committed mock business notices to the outbox; no message is sent."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-synthetic", action="store_true")
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *args, **options):
        if not enabled() or not options["confirm_synthetic"] or not 1 <= options["limit"] <= 100:
            raise CommandError("Explicit mock confirmation and limit 1–100 required.")
        count = sum(project(pk) for pk in pending_ids(options["limit"]))
        self.stdout.write(f"Business notices projected: {count}. No provider calls.")
