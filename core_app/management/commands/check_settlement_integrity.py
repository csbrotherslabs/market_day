"""Read-only observed settlement evidence audit; not a statement reconciliation."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

GUARDS = ("md9_e_policy","md9_e_destination","md9_e_batch","md9_e_line","md9_e_complete",
          "md9_e_transfer","md9_e_journal","md9_e_link","md9_e_refund")


class Command(BaseCommand):
    help = "Audit retained synthetic obligations, transfers and evidence links."

    def handle(self,*args,**options):
        if connection.vendor!="postgresql":
            raise CommandError("PostgreSQL settlement guards required")
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cursor.execute("SELECT count(*) FROM pg_trigger WHERE tgname=ANY(%s) AND tgenabled IN ('O','A') AND NOT tgisinternal",[list(GUARDS)])
            guards=cursor.fetchone()[0]
            cursor.execute("""
              SELECT count(*) FROM core_app_settlementbatch b WHERE
              b.line_count<>(SELECT count(*) FROM core_app_settlementline WHERE batch_id=b.id)
              OR b.total_minor<>(SELECT coalesce(sum(amount_minor),0) FROM core_app_settlementline WHERE batch_id=b.id)
              OR (b.state='posted' AND NOT EXISTS(SELECT 1 FROM core_app_ledgerjournal j WHERE j.id=b.journal_id AND j.posted AND j.kind='settlement'
                  AND j.evidence_ref=b.id AND md9_ledger_shape_ok(j.id)))
            """)
            invalid_batches=cursor.fetchone()[0]
            cursor.execute("""
              SELECT count(*) FROM core_app_mockdisbursement t JOIN core_app_settlementline l ON l.id=t.line_id
              WHERE t.amount_minor<>l.amount_minor OR t.destination_ref<>l.destination_id OR
              (t.journal_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM core_app_ledgerjournal j WHERE j.id=t.journal_id AND j.posted AND j.evidence_ref=l.id
                 AND md9_ledger_shape_ok(j.id)))
            """)
            invalid_transfers=cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM core_app_settlementbatch")
            batches=cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM core_app_mockdisbursement WHERE journal_id IS NOT NULL")
            confirmed=cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM core_app_mockdisbursement WHERE journal_id IS NULL")
            held=cursor.fetchone()[0]
        self.stdout.write(f"Settlement batches: {batches}; posted transfers: {confirmed}; unresolved transfers: {held}")
        self.stdout.write(f"Settlement guards: {guards}/{len(GUARDS)}; invalid batches: {invalid_batches}; invalid transfers: {invalid_transfers}")
        if guards!=len(GUARDS) or invalid_batches or invalid_transfers:
            raise CommandError("Synthetic settlement integrity failed")
        self.stdout.write("Observed settlement structure passed; unresolved obligations and actual provider funds are not certified.")
