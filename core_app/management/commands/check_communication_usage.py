"""Redacted shared cap and durable attempt breakdown, NOT billed consumption."""
from django.core.management.base import BaseCommand
from django.db.models import Count
from core_app.communications.budget import current_usage
from core_app.models import CommunicationAttempt, PhoneOTPChallenge


class Command(BaseCommand):
    help = "Report UTC-day C/D attempt reservations and synthetic outcomes; no customer data."

    def handle(self, *args, **kwargs):
        start, used, cap, alert = current_usage()
        self.stdout.write(f"UTC-day reservation count: {used}; cap: {cap}; alert threshold reached: {'yes' if alert else 'no'}.")
        for row in CommunicationAttempt.objects.filter(reserved_at__gte=start).values(
                "provider", "message__purpose", "outcome").annotate(count=Count("pk")).order_by("provider", "message__purpose", "outcome"):
            self.stdout.write(f"{row['provider']} / {row['message__purpose']} / {row['outcome']}: {row['count']}")
        for row in PhoneOTPChallenge.objects.filter(created_at__gte=start).values("channel", "outcome").annotate(count=Count("pk")).order_by("channel", "outcome"):
            self.stdout.write(f"OTP {row['channel']} / {row['outcome']}: {row['count']}")
        self.stdout.write("Synthetic reservations include conservative holds; paid cost: zero. No invoice reconciliation certified.")
