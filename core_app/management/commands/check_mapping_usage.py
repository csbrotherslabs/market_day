from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from core_app.models import MapUsageDay


class Command(BaseCommand):
    help = "Report today's aggregate server mapping attempts and threshold; no private details."
    def handle(self, *args, **opts):
        rows = dict(MapUsageDay.objects.filter(day=timezone.localdate()).values_list("endpoint","attempts"))
        limit = settings.MD7_MAPBOX_DAILY_LIMIT
        total = rows.get("all",0)
        self.stdout.write(f"Daily attempts: {total}; cap: {limit}; Directions: {rows.get('directions',0)}; Geocoding: {rows.get('geocoding',0)}")
        if limit > 0 and total * 100 >= 80 * limit:
            self.stdout.write(self.style.WARNING("Mapping usage at or above 80% of configured cap."))
        self.stdout.write("Attempts are not invoiced units; browser map loads and future matrix units require separate qualification.")
