"""Remove encrypted payloads of expired synthetic requests, retaining metadata."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from core_app.models import PhoneIdentityRequest


class Command(BaseCommand):
    help = "Close up to 500 expired synthetic phone requests; no account or claim changes."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-synthetic", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        if settings.DJANGO_ENV not in ("development", "test") or not options["confirm_synthetic"]:
            raise CommandError("Explicit synthetic environment confirmation required.")
        now = timezone.now()
        rows = list(PhoneIdentityRequest.objects.select_for_update().filter(
            state="PENDING", expires_at__lte=now).order_by("expires_at", "pk").values_list("pk", flat=True)[:500])
        count = PhoneIdentityRequest.objects.filter(pk__in=rows, state="PENDING").update(
            state="CANCELLED", closed_at=now, payload="")
        self.stdout.write(f"Expired synthetic requests closed: {count}; retained metadata unchanged.")
