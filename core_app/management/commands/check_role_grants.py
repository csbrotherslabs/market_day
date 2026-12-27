"""Privacy-safe counts for legacy compatibility and scope review."""
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models.functions import Trim
from core_app.models import Profile, QAProfile, RoleGrant
from core_app.grants import live_grants


class Command(BaseCommand):
    help = "Report role migration and compatibility counts without identity details."

    def handle(self, *args, **opts):
        if RoleGrant._meta.db_table not in connection.introspection.table_names():
            known = dict(Profile.ROLE_CHOICES)
            qa = Profile.objects.filter(role="QA")
            scoped = QAProfile.objects.annotate(cleaned_region=Trim("region")).exclude(cleaned_region="").filter(user_id__in=qa.values("user_id"))
            self.stdout.write(f"Legacy QA accounts without region: {qa.exclude(user_id__in=scoped.values('user_id')).count()}")
            self.stdout.write(f"Legacy operations accounts: {Profile.objects.filter(role='ADMIN_STAFF').count()}")
            self.stdout.write(f"Unknown legacy role labels: {Profile.objects.exclude(role__in=known).count()}")
            self.stdout.write("Before migration: unknown roles and QA without a region will not acquire privileged grants.")
            return
        grants = live_grants()
        self.stdout.write(f"Active grant records: {grants.count()}")
        for scope in ("LEGACY_REGION", "LEGACY_OPS", "TECHNICAL"):
            self.stdout.write(f"Active {scope} grants: {grants.filter(scope=scope).count()}")
        self.stdout.write(f"Revoked grants retained: {RoleGrant.objects.filter(status='REVOKED').count()}")
        if "core_app_staffmfa" in connection.introspection.table_names():
            from core_app.models import StaffMFA, StaffAuthorityChange
            approved_staff = RoleGrant.objects.filter(role__in=("ERRAND","QA","ADMIN_STAFF","PERSONNEL_REVIEWER","DJANGO_ADMIN","STAFF_GOVERNOR"),source="APPROVED",status="ACTIVE")
            self.stdout.write(f"Approved active staff grants: {approved_staff.count()}")
            self.stdout.write(f"Approved staff accounts without enrolled MFA: {approved_staff.exclude(user_id__in=StaffMFA.objects.filter(enabled_at__isnull=False).values('user_id')).values('user_id').distinct().count()}")
            self.stdout.write(f"Pending authority proposals: {StaffAuthorityChange.objects.filter(decided_at__isnull=True).count()}")
        self.stdout.write("Review legacy scopes before production; this report is not a production readiness approval.")
