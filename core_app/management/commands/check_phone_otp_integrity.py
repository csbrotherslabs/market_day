"""Read-only challenge evidence qualification; never print credentials or contacts."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import F
from django.utils import timezone
from core_app.models import PhoneIdentity, PhoneIdentityRequest, PhoneOTPChallenge


class Command(BaseCommand):
    help = "Inspect retained mock OTP provenance, bounds, closure and PostgreSQL guards."

    def handle(self, *args, **options):
        if "core_app_phoneotpchallenge" not in connection.introspection.table_names():
            raise CommandError("Apply migration 0041 before OTP integrity checks.")
        missing = 0
        for claim in PhoneIdentity.objects.filter(method="MOCK_OTP").iterator():
            if not PhoneOTPChallenge.objects.filter(request=claim.request, state="CONSUMED", closed_at=claim.verified_at).exists():
                missing += 1
        for request in PhoneIdentityRequest.objects.filter(purpose="LOGIN", state="COMPLETED").iterator():
            if not PhoneOTPChallenge.objects.filter(request=request, state="CONSUMED", closed_at=request.closed_at,
                    login_claim__phone_key=request.phone_key, login_claim__method="MOCK_OTP").exists():
                missing += 1
        orphan = PhoneOTPChallenge.objects.filter(state="OPEN").exclude(request__state="PENDING").count()
        invalid = PhoneOTPChallenge.objects.filter(expires_at__gt=F("request__expires_at")).count()
        expired = PhoneOTPChallenge.objects.filter(state="OPEN", expires_at__lte=timezone.now()).count()
        guard_error = False
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT tgname FROM pg_trigger WHERE tgname IN (%s,%s,%s) AND tgenabled IN ('O','A') AND NOT tgisinternal",
                    ["md8_otp_guard","md8_otp_claim_proof","md8_otp_request_guard"])
                guard_error = len(set(row[0] for row in cursor.fetchall())) != 3
        self.stdout.write(f"Mock challenges: {PhoneOTPChallenge.objects.count()}; missing proof: {missing}; open on closed request: {orphan}; expiry outside request: {invalid}; expired pending: {expired}.")
        self.stdout.write(f"PostgreSQL guards: {'not qualified on SQLite' if connection.vendor != 'postgresql' else 'missing' if guard_error else '3/3 enabled'}.")
        if missing or orphan or invalid or guard_error:
            raise CommandError("OTP evidence integrity failed.")
        self.stdout.write("Mock OTP structural integrity passed; no real provider or production authentication certified.")
