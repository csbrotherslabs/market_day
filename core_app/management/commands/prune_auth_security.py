"""Bound retention of expired security artifacts. Schedule only with approval."""
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from core_app.models import AuthThrottle, EmailChallenge, RecoveryRequest


class Command(BaseCommand):
    help = "Delete expired authentication rate-limit, challenge and recovery request records."

    @transaction.atomic
    def handle(self, *args, **options):
        now = timezone.now()
        counts = [
            AuthThrottle.objects.filter(window__lt=now - timedelta(days=2)).delete()[0],
            EmailChallenge.objects.filter(expires_at__lt=now - timedelta(days=2)).delete()[0],
            RecoveryRequest.objects.filter(created_at__lt=now - timedelta(minutes=10)).delete()[0],
        ]
        self.stdout.write(f"Pruned throttle/challenge/recovery records: {counts}.")
