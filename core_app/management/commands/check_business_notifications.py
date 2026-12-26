"""Redacted E structural evidence; no real delivery or price certification."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from core_app.models import BusinessNotification, MarketPriceBriefing
from core_app.communications.notifications import EXTERNAL
from core_app.models import CommunicationOutbox


class Command(BaseCommand):
    help = "Check retained business notice provenance and external projection integrity."

    def handle(self, *args, **options):
        invalid_sources = 0
        guards = 0
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM pg_trigger WHERE tgname IN "
                    "('md8_business_notice_guard','md8_briefing_guard') AND tgenabled IN ('O','A') AND NOT tgisinternal")
                guards = cursor.fetchone()[0]
                if guards == 2:
                    cursor.execute("SELECT count(*) FROM core_app_businessnotification n WHERE NOT md8_notice_source_ok(n)")
                    invalid_sources = cursor.fetchone()[0]
        invalid_projection = 0
        for notice in BusinessNotification.objects.iterator():
            linked = list(CommunicationOutbox.objects.filter(event_key=notice.pk).select_related("claim","template"))
            if notice.outcome == "queued":
                invalid_projection += int(len(linked)!=1 or any(m.claim.user_id!=notice.recipient_id
                    or m.template.code!=EXTERNAL.get(notice.kind) or m.expires_at!=notice.expires_at for m in linked))
            else:
                invalid_projection += int(bool(linked))
        self.stdout.write(f"Business notices: {BusinessNotification.objects.count()}; briefings: {MarketPriceBriefing.objects.count()}; "
            f"invalid sources: {invalid_sources}; invalid projections: {invalid_projection}; PostgreSQL guards: {guards}/2.")
        if invalid_sources or invalid_projection or (connection.vendor=="postgresql" and guards!=2):
            raise CommandError("Business notification structural integrity failed.")
        self.stdout.write("Structural check passed; SQLite does not certify source triggers. Real consent, market prices and delivery are not certified.")
