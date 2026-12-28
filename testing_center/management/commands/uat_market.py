from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from testing_center import market_seed


class Command(BaseCommand):
    help = "Prepare isolated marketplace actors for one local controlled campaign."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["prepare", "finance"])
        parser.add_argument("campaign", type=int)

    def handle(self, action, campaign, **options):
        try:
            if action == "prepare":
                trial = market_seed.prepare(campaign)
                return f"Trial {trial.pk} prepared. Use My tests to begin."
            market_seed.finance(campaign)
            return "Synthetic finance seats provisioned for the current approval window."
        except (ObjectDoesNotExist, PermissionDenied):
            raise CommandError("Check campaign, build, phase and mock configuration.") from None
