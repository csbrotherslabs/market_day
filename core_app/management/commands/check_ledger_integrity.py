"""Read-only, aggregate synthetic accounting audit; no provider calls or repair."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Count, Exists, OuterRef, Prefetch

from core_app.models import LedgerAccount, LedgerJournal, LedgerLine
from core_app.payments.ledger import journal_fingerprint


GUARDS = {
    "md9_ledger_account_guard": "core_app_ledgeraccount",
    "md9_ledger_line_guard": "core_app_ledgerline",
    "md9_ledger_journal_guard": "core_app_ledgerjournal",
    "md9_ledger_no_draft": "core_app_ledgerjournal",
}


class Command(BaseCommand):
    help = "Check retained synthetic ledger integrity (not payment or production readiness)."

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required to verify ledger guards")
        with transaction.atomic():
            # Stable snapshot across the SQL and digest scans.
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                cursor.execute("""
                    SELECT tgname, tgrelid::regclass::text FROM pg_trigger WHERE tgname IN (%s,%s,%s,%s)
                      AND tgenabled IN ('O','A') AND NOT tgisinternal
                      AND tgrelid IN ('core_app_ledgeraccount'::regclass,
                          'core_app_ledgerline'::regclass,'core_app_ledgerjournal'::regclass)
                """, tuple(GUARDS))
                enabled = dict(cursor.fetchall())
                if enabled != GUARDS:
                    raise CommandError("Required ledger database guard unavailable")
                cursor.execute("SELECT count(*) FROM core_app_ledgerjournal WHERE NOT posted OR NOT md9_ledger_shape_ok(id)")
                invalid = cursor.fetchone()[0]
            reversals = LedgerJournal.objects.filter(reversal_of_id=OuterRef("pk"), posted=True)
            active = LedgerJournal.objects.filter(kind="allocation", posted=True).annotate(
                undone=Exists(reversals)).filter(undone=False)
            duplicates = active.values("source_id").annotate(n=Count("id")).filter(n__gt=1).count()
            reversed_active = active.filter(source__reversal__posted=True).count()
            bad_digest = 0
            for journal in LedgerJournal.objects.prefetch_related(Prefetch("lines",
                    queryset=LedgerLine.objects.select_related("account"), to_attr="_audit_lines")).iterator(chunk_size=200):
                try:
                    if journal.fingerprint != journal_fingerprint(journal):
                        bad_digest += 1
                except (ValueError, TypeError):
                    bad_digest += 1
            self.stdout.write(f"Synthetic accounts: {LedgerAccount.objects.count()}")
            self.stdout.write(f"Synthetic journals: {LedgerJournal.objects.count()}")
            self.stdout.write(f"Synthetic lines: {LedgerLine.objects.count()}")
            self.stdout.write(f"Invalid journal shape/seal: {invalid}")
            self.stdout.write(f"Invalid journal digest: {bad_digest}")
            self.stdout.write(f"Duplicate active allocations: {duplicates}")
            self.stdout.write(f"Active allocations of reversed collections: {reversed_active}")
            if invalid or duplicates or reversed_active or bad_digest:
                raise CommandError("Ledger integrity check failed")
            self.stdout.write("Synthetic ledger invariants passed; not provider reconciliation or production readiness.")
