"""Remove encrypted payloads of expired synthetic requests, retaining metadata."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from core_app.models import PhoneIdentityRequest, PhoneOTPChallenge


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
        PhoneOTPChallenge.objects.filter(request_id__in=rows, state="OPEN").update(
            state="EXPIRED", digest="", closed_at=now)
        count = PhoneIdentityRequest.objects.filter(pk__in=rows, state="PENDING").update(
            state="CANCELLED", closed_at=now, payload="")
        parent_ids = list(PhoneOTPChallenge.objects.filter(state="OPEN", expires_at__lte=now,
            request__state="PENDING").order_by("expires_at").values_list("request_id", flat=True)[:500])
        parents = list(PhoneIdentityRequest.objects.select_for_update().filter(pk__in=parent_ids).order_by("pk").values_list("pk", flat=True))
        codes = PhoneOTPChallenge.objects.filter(request_id__in=parents, state="OPEN", expires_at__lte=now).update(
            state="EXPIRED", digest="", closed_at=now)
        self.stdout.write(f"Expired synthetic requests closed: {count}; expired open OTPs closed: {codes}; retained metadata unchanged.")
