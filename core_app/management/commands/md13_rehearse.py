import json
from django.core.management.base import BaseCommand
from core_app.md13_recovery import rehearse


class Command(BaseCommand):
    help = "Disposable MD13 PostgreSQL recovery exercise, never accepts an external database dump."

    def add_arguments(self, parser):
        parser.add_argument("--catalog-zip", required=True)

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(rehearse(options["catalog_zip"]), sort_keys=True))
