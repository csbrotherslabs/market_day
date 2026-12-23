"""MD2.G read-only identity and staff readiness evidence; never a release approval."""
from datetime import timedelta
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Q, F
from django.utils import timezone
from core_app.identity import identity_preflight
from core_app.models import Profile, RoleGrant, StaffMFA, StaffAuthorityChange
from core_app.staff_mfa import STAFF_ROLES, usable_factor


class Command(BaseCommand):
    help = "Report aggregate identity integrity and staff readiness; --require-production fails closed."

    def add_arguments(self, parser):
        parser.add_argument("--require-production", action="store_true")

    def handle(self, *args, **options):
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Unapplied migrations; run readiness on the migrated candidate.")
        conflicts, affected, blanks = identity_preflight()
        with connection.cursor() as cursor:
            cursor.execute("""
                WITH claims AS (
                    SELECT id AS user_id, LOWER(TRIM(username)) AS key FROM auth_user
                    UNION
                    SELECT id, LOWER(TRIM(email)) FROM auth_user WHERE TRIM(email) <> ''
                ), missing AS (
                    SELECT user_id,key FROM claims EXCEPT SELECT user_id,key FROM core_app_identitykey
                ), extra AS (
                    SELECT user_id,key FROM core_app_identitykey EXCEPT SELECT user_id,key FROM claims
                )
                SELECT (SELECT COUNT(*) FROM missing), (SELECT COUNT(*) FROM extra)
            """)
            missing, extra = cursor.fetchone()
            triggers_ok = False
            if connection.vendor == "postgresql":
                cursor.execute("""
                    SELECT COUNT(*) FROM pg_trigger WHERE tgrelid='auth_user'::regclass
                    AND tgname IN ('md2_identity_insert_update','md2_identity_delete')
                    AND tgenabled IN ('O','A') AND NOT tgisinternal
                """)
                triggers_ok = cursor.fetchone()[0] == 2
            elif connection.vendor == "sqlite":
                cursor.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND tbl_name='auth_user' AND name IN ('md2_identity_insert','md2_identity_update','md2_identity_delete')")
                triggers_ok = cursor.fetchone()[0] == 3

        from django.contrib.auth.models import User
        missing_profiles = User.objects.filter(profile__isnull=True).count()
        now = timezone.now()
        active = RoleGrant.objects.filter(status="ACTIVE", user__is_active=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        dev_or_legacy = active.filter(Q(source="DEVELOPMENT") | Q(scope__in=("LEGACY_OPS","LEGACY_REGION")) |
                                      Q(role__in=("DJANGO_ADMIN","STAFF_GOVERNOR","PERSONNEL_REVIEWER"),source="MIGRATED")).count()
        staff = active.filter(source="APPROVED", role__in=STAFF_ROLES)
        staff_ids = set(staff.values_list("user_id",flat=True).distinct())
        verified = set(Profile.objects.filter(user_id__in=staff_ids,email_verified_at__isnull=False,
                    verified_email=F("user__email")).exclude(verified_email="").values_list("user_id",flat=True))
        usable = {uid for uid, secret in StaffMFA.objects.filter(user_id__in=verified,enabled_at__isnull=False)
                  .values_list("user_id","secret").iterator() if usable_factor(secret)}
        governors = set(staff.filter(role="STAFF_GOVERNOR",scope="GLOBAL").values_list("user_id",flat=True))
        undecided = StaffAuthorityChange.objects.filter(decided_at__isnull=True)
        pending = undecided.filter(created_at__gte=now-timedelta(hours=24)).count()
        expired = undecided.count()-pending
        counts = {"identity conflicts": conflicts, "affected accounts": affected, "blank usernames": blanks,
                  "missing identity claims": missing, "unexpected identity claims": extra, "missing profiles": missing_profiles,
                  "identity triggers enabled": int(triggers_ok), "active development/legacy grants": dev_or_legacy,
                  "approved active staff accounts": len(staff_ids), "staff without usable verified MFA": len(staff_ids-usable),
                  "usable independent governors": len(governors & usable), "pending authority proposals": pending, "expired undecided proposals (retained)": expired}
        for label, value in counts.items():
            self.stdout.write(f"{label}: {value}")
        if conflicts or blanks or missing or extra or missing_profiles or not triggers_ok:
            raise CommandError("Identity integrity failed; investigate locally without rewriting identity claims.")
        if options["require_production"]:
            from core_app.checks import staff_authenticator_configuration
            if (settings.DJANGO_ENV != "production" or connection.vendor != "postgresql" or
                    staff_authenticator_configuration(None) or dev_or_legacy or staff_ids-usable or len(governors & usable)<3 or pending):
                raise CommandError("Production identity readiness prerequisites not met.")
            self.stdout.write("Production identity data prerequisites passed; separate release approval required.")
        else:
            self.stdout.write("Identity data integrity passed; production readiness not asserted.")
