"""MD9 integrated synthetic financial evidence audit; never moves money."""
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connection, transaction
from core_app.management.commands.check_geospatial_integrity import preflight
from core_app.payments.checkout import enabled

CHECKS = ("check_payment_foundation", "check_ledger_integrity", "check_payment_integrity",
          "check_adjustment_integrity", "check_settlement_integrity", "check_reconciliation_integrity")

# Exact table, function, event and timing contract for E/F triggers. Earlier
# batches independently check their own required trigger identities.
LATE_GUARDS = {
    ("core_app_settlementpolicy", "md9_e_policy", "md9_e_policy_guard", 31, False),
    ("core_app_payoutdestination", "md9_e_destination", "md9_e_destination_guard", 31, False),
    ("core_app_settlementbatch", "md9_e_batch", "md9_e_batch_guard", 31, False),
    ("core_app_settlementline", "md9_e_line", "md9_e_line_guard", 31, False),
    ("core_app_settlementbatch", "md9_e_complete", "md9_e_batch_complete", 5, True),
    ("core_app_mockdisbursement", "md9_e_transfer", "md9_e_transfer_guard", 31, False),
    ("core_app_ledgerjournal", "md9_e_journal", "md9_e_journal_guard", 23, False),
    ("core_app_ledgerjournal", "md9_e_link", "md9_e_journal_link", 5, True),
    ("core_app_mockrefund", "md9_e_refund", "md9_e_refund_guard", 7, False),
    ("core_app_reconciliationrun", "md9_f_capture", "md9_f_capture_guard", 31, False),
    ("core_app_reconciliationdecision", "md9_f_review", "md9_f_review_guard", 31, False),
}

# Component guards verify each journal's shape; these checks verify the reverse
# links as well, including journals that might otherwise escape the forward scans.
CROSS_CHECKS = {
    "Order collection journals without matching intent": """
        SELECT count(*) FROM core_app_ledgerjournal j JOIN core_app_order o
          ON o.checkout_quote_id=j.subject_ref
        WHERE j.kind='collection' AND NOT EXISTS (
          SELECT 1 FROM core_app_paymentintent p WHERE p.journal_id=j.id AND p.order_id=o.id)
    """,
    "Settlement journals without matching batch": """
        SELECT count(*) FROM core_app_ledgerjournal j WHERE j.kind='settlement'
        AND NOT EXISTS (SELECT 1 FROM core_app_settlementbatch b WHERE b.journal_id=j.id AND b.state='posted')
    """,
    "Transfer journals without matching successful transfer": """
        SELECT count(*) FROM core_app_ledgerjournal j WHERE j.kind IN ('payout','advance','return')
        AND NOT EXISTS (SELECT 1 FROM core_app_mockdisbursement t WHERE t.journal_id=j.id AND t.status='succeeded')
    """,
    "Order-bound buyer liability with debit balance": """
        SELECT count(*) FROM (
          SELECT a.id FROM core_app_ledgeraccount a JOIN core_app_ledgerline l ON l.account_id=a.id
          JOIN core_app_ledgerjournal j ON j.id=l.journal_id
          JOIN core_app_order o ON o.checkout_quote_id=a.subject_ref AND o.market_id=a.market_id
          WHERE a.code='buyer_liability' AND j.posted
          GROUP BY a.id HAVING sum(CASE WHEN l.side='C' THEN l.amount_minor ELSE -l.amount_minor END)<0
        ) bad
    """,
}
REVIEW_CHECKS = {
    "Standalone synthetic collections (not order funding)": """
        SELECT count(*) FROM core_app_ledgerjournal j WHERE j.kind='collection'
        AND NOT EXISTS (SELECT 1 FROM core_app_paymentintent p WHERE p.journal_id=j.id)
    """,
    "Collection attempts awaiting resolution or posting": """
        SELECT count(*) FROM core_app_paymentintent WHERE state IN ('pending','uncertain','verified') AND journal_id IS NULL
    """,
    "Active financial exception cases": """
        SELECT count(*) FROM core_app_financialadjustment
        WHERE state IN ('requested','prepared','reviewed','approved','submitted','uncertain','failed')
    """,
    "Unresolved disbursement attempts": """
        SELECT count(*) FROM core_app_mockdisbursement WHERE journal_id IS NULL
    """,
    "Posted payables without a transfer attempt": """
        SELECT count(*) FROM core_app_settlementline l JOIN core_app_settlementbatch b ON b.id=l.batch_id
        WHERE b.state='posted' AND l.kind IN ('seller','driver','errand','reimbursement')
        AND NOT EXISTS (SELECT 1 FROM core_app_mockdisbursement t WHERE t.line_id=l.id)
    """,
    "Order-bound buyer liability with residual credit": """
        SELECT count(*) FROM (
          SELECT a.id FROM core_app_ledgeraccount a JOIN core_app_ledgerline l ON l.account_id=a.id
          JOIN core_app_ledgerjournal j ON j.id=l.journal_id
          JOIN core_app_order o ON o.checkout_quote_id=a.subject_ref AND o.market_id=a.market_id
          WHERE a.code='buyer_liability' AND j.posted
          GROUP BY a.id HAVING sum(CASE WHEN l.side='C' THEN l.amount_minor ELSE -l.amount_minor END)>0
        ) residual
    """,
    "Reconciliation snapshots without independent decision": """
        SELECT count(*) FROM core_app_reconciliationrun r WHERE NOT EXISTS
          (SELECT 1 FROM core_app_reconciliationdecision d WHERE d.run_id=r.id)
    """,
    "Escalated reconciliation snapshots without successor": """
        SELECT count(*) FROM core_app_reconciliationdecision d WHERE d.decision='investigate'
        AND NOT EXISTS (SELECT 1 FROM core_app_reconciliationrun r WHERE r.predecessor_id=d.run_id)
    """,
}


class Command(BaseCommand):
    help = "Audit MD9 synthetic financial structures on a quiescent migrated PostgreSQL database."

    def add_arguments(self, parser):
        parser.add_argument("--require-mock-config", action="store_true")

    def handle(self, *args, **opts):
        preflight(True)
        if opts["require_mock_config"] and not enabled():
            raise CommandError("Explicit development/test MD9 mock configuration required.")
        failed = []
        # Component audits own their read-only transactions. Run against a
        # quiescent candidate; no cross-command historical/as-of certification.
        for name in CHECKS:
            self.stdout.write(f"--- {name} ---")
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr)
            except CommandError:
                failed.append(name)
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cursor.execute("""
                SELECT c.relname,t.tgname,p.proname,t.tgtype,t.tgdeferrable AND t.tginitdeferred
                FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
                JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace n ON c.relnamespace=n.oid
                WHERE NOT t.tgisinternal AND t.tgenabled IN ('O','A')
                AND n.nspname=ANY(current_schemas(false)) AND t.tgname=ANY(%s)
            """, [[g[1] for g in LATE_GUARDS]])
            observed = set(cursor.fetchall()) & LATE_GUARDS
            self.stdout.write(f"Exact E/F database guards enabled: {len(observed)}/{len(LATE_GUARDS)}")
            if observed != LATE_GUARDS:
                failed.append("E/F database guard contract")
            for label, sql in CROSS_CHECKS.items():
                cursor.execute(sql)
                count = cursor.fetchone()[0]
                self.stdout.write(f"{label}: {count}")
                if count:
                    failed.append(label)
            self.stdout.write("Review-only findings (not certified as resolved):")
            for label, sql in REVIEW_CHECKS.items():
                cursor.execute(sql)
                self.stdout.write(f"{label}: {cursor.fetchone()[0]}")
        if failed:
            raise CommandError("MD9 financial integrity failed: " + ", ".join(failed))
        self.stdout.write("MD9 synthetic financial structural integrity passed; no actual funds, bank reconciliation, or production readiness certified.")
