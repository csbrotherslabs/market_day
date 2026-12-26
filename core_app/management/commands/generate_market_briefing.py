from django.core.management.base import BaseCommand, CommandError
from core_app.communications.notifications import enabled, fanout_briefing
from core_app.communications.briefings import generate
from core_app.communications.mock import CommunicationDenied


class Command(BaseCommand):
    help = "Generate one Ghana-morning observed-price sample and bounded subscriber notices."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-synthetic", action="store_true")
        parser.add_argument("--market-id", required=True, type=int)
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *args, **options):
        if not enabled() or not options["confirm_synthetic"] or not 1 <= options["limit"] <= 100:
            raise CommandError("Explicit mock confirmation and limit 1–100 required.")
        try:
            briefing = generate(options["market_id"])
            if not briefing:
                self.stdout.write("No fresh eligible price observations; no briefing created.")
                return
            count = fanout_briefing(briefing.pk,options["limit"])
        except CommunicationDenied as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(f"Sampled catalog/measurement groups: {len(briefing.rows)}; new subscriber notices: {count}. No provider calls.")
