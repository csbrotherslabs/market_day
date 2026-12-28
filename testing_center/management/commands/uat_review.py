import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from testing_center.commercial import report


class Command(BaseCommand):
    help = "Print the offline Ghana provider and cost review. Never changes settings."
    requires_system_checks = []

    def handle(self, *args, **options):
        result = report(settings)
        if not result["mock_configuration"]:
            raise CommandError("Review refused. Check " + ", ".join(
                name for name, passed in result["checks"].items() if not passed))
        return json.dumps(result, indent=2)
