"""Explicit provisioning of fixed synthetic catalog, no contact/consent provisioning."""
from django.core.management.base import BaseCommand, CommandError
from core_app.communications.gateway import CATALOG, CHANNELS, enabled, publish_template


class Command(BaseCommand):
    help = "Publish fixed versioned English synthetic templates; paused versions remain paused."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-synthetic", action="store_true")

    def handle(self, *args, **options):
        if not enabled() or not options["confirm_synthetic"]:
            raise CommandError("Mock gateway and explicit synthetic confirmation required.")
        rows = [publish_template(code=code, version=version, channel=channel, locale=locale)
                for code, version, locale in CATALOG for channel in CHANNELS]
        self.stdout.write(f"Catalog versions present: {len(rows)}; synthetic approved: {sum(row.state=='synthetic' for row in rows)}.")
