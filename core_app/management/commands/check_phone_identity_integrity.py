"""Redacted preflight for legacy phone data and staged identity claims."""
from collections import Counter
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone
from core_app.communications.phone_crypto import normalize_phone, fingerprint, open_seal, validate_keys
from core_app.models import Profile, PhoneIdentity, PhoneIdentityRequest


class Command(BaseCommand):
    help = "Report legacy phone review counts and retained claim consistency; never print contact data."

    def handle(self, *args, **kwargs):
        invalid = missing = 0
        counts = Counter()
        for value in Profile.objects.values_list("phone", flat=True).iterator():
            if not value.strip():
                missing += 1
                continue
            try:
                counts[normalize_phone(value)] += 1
            except ValueError:
                invalid += 1
        self.stdout.write(f"Legacy contacts: missing {missing}; unsupported format {invalid}; duplicate number groups {sum(n > 1 for n in counts.values())}. Review only; never auto-link.")
        if "core_app_phoneidentity" not in connection.introspection.table_names():
            self.stdout.write("Phone identity migration not yet applied; no claims checked.")
            return
        keys = validate_keys(settings.MD8_PHONE_INDEX_KEY, settings.MD8_PHONE_ENCRYPTION_KEY)
        errors = total = 0
        for claim in PhoneIdentity.objects.select_related("request").iterator():
            total += 1
            request = claim.request
            if (request.state != "COMPLETED" or request.phone_key != claim.phone_key or request.purpose in ("RECOVER", "LOGIN")
                    or (request.user_id is not None and request.user_id != claim.user_id)
                    or request.closed_at != claim.verified_at):
                errors += 1
            if keys:
                try:
                    value = normalize_phone(open_seal(claim.encrypted_phone, settings.MD8_PHONE_ENCRYPTION_KEY))
                    if fingerprint(value, settings.MD8_PHONE_INDEX_KEY) != claim.phone_key:
                        errors += 1
                except ValueError:
                    errors += 1
        orphaned = PhoneIdentityRequest.objects.filter(state="COMPLETED", claim__isnull=True).exclude(purpose="LOGIN").count()
        expired = PhoneIdentityRequest.objects.filter(state="PENDING", expires_at__lte=timezone.now()).count()
        self.stdout.write(f"Retained claims: {total}; inconsistent evidence: {errors}; completed requests without claims: {orphaned}; expired pending requests: {expired}.")
        if errors or orphaned or (total and not keys):
            raise CommandError("Phone identity integrity could not be established.")
        self.stdout.write("Staged phone identity integrity passed; no provider or production verification certified.")
