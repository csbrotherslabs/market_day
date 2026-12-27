"""Read-only synthetic order payment qualification; not live reconciliation."""
from importlib import import_module
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

class Command(BaseCommand):
    help = "Check retained payment intent, independent mock and funding evidence without exposing references."

    def handle(self,*args,**options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required for payment integrity")
        guards=import_module("core_app.migrations.0047_payment_checkout").GUARDS
        queries={
            "Versioned orders without intent": """SELECT count(*) FROM core_app_order o WHERE financial_version=1 AND NOT EXISTS
                (SELECT 1 FROM core_app_paymentintent p WHERE p.order_id=o.id)""",
            "Invalid intent bindings": """SELECT count(*) FROM core_app_paymentintent p JOIN core_app_order o ON o.id=p.order_id
                WHERE o.financial_version<>1 OR p.amount_minor<>o.total*100 OR p.currency<>'GHS'""",
            "Inconsistent provider evidence": """SELECT count(*) FROM core_app_paymentintent p LEFT JOIN core_app_mockcollection m ON m.intent_id=p.id
                WHERE (p.state IN ('pending','uncertain','verified','failed') AND m.intent_id IS NULL)
                OR (p.state IN ('initiated','cancelled','expired') AND m.intent_id IS NOT NULL)
                OR (m.intent_id IS NOT NULL AND (p.amount_minor<>m.amount_minor OR p.currency<>m.currency
                OR m.reference<>'mock-'||replace(p.id::text,'-','')))
                OR (p.state='verified' AND m.status<>'succeeded') OR (p.state='failed' AND m.status<>'failed')""",
            "Invalid funding journals": """SELECT count(*) FROM core_app_paymentintent p JOIN core_app_order o ON o.id=p.order_id
                JOIN core_app_ledgerjournal j ON j.id=p.journal_id WHERE p.state<>'verified' OR NOT j.posted
                OR j.kind<>'collection' OR j.subject_ref<>o.checkout_quote_id OR j.market_id<>o.market_id
                OR j.evidence_ref<>p.id OR j.idempotency_key<>p.id OR j.total_minor<>p.amount_minor
                OR j.currency<>p.currency OR j.collection_channel<>'mobile_money'
                OR EXISTS(SELECT 1 FROM core_app_ledgerjournal r WHERE r.reversal_of_id=j.id)""",
            "Unfunded progressed orders": """SELECT count(*) FROM core_app_order o WHERE o.financial_version=1 AND
              (o.status NOT IN ('CREATED','CANCELLED','DISPUTED') OR EXISTS(SELECT 1 FROM core_app_sellerorder s
              WHERE s.order_id=o.id AND s.stage IN ('CONFIRMED','READY'))) AND NOT md9_payment_funded(o.id)""",
            "Cancelled orders retaining active attempts": """SELECT count(*) FROM core_app_order o JOIN core_app_paymentintent p
             ON p.order_id=o.id WHERE o.status='CANCELLED' AND p.state IN ('initiated','pending','uncertain','verified') AND NOT md9_d_cancel_resolved(o.id)""",
        }
        with connection.cursor() as cursor:
            absent=0
            for name,table,fn in guards:
                cursor.execute("""SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
                  JOIN pg_proc p ON p.oid=t.tgfoid WHERE c.relname=%s AND t.tgname=%s AND p.proname=%s
                  AND t.tgenabled IN ('O','A') AND NOT t.tgisinternal""",[table,name,fn])
                absent+=cursor.fetchone()[0]!=1
            self.stdout.write(f"Missing payment guards: {absent}")
            if absent:
                raise CommandError("Payment guards unavailable")
            errors=0
            for label,sql in queries.items():
                cursor.execute(sql)
                count=cursor.fetchone()[0]
                errors+=count
                self.stdout.write(f"{label}: {count}")
            cursor.execute("SELECT count(*) FROM core_app_paymentintent")
            self.stdout.write(f"Retained payment intents: {cursor.fetchone()[0]}")
            cursor.execute("SELECT count(*) FROM core_app_paymentintent WHERE state='verified' AND journal_id IS NULL")
            self.stdout.write(f"Verified awaiting finance posting (review only): {cursor.fetchone()[0]}")
        if errors:
            raise CommandError("Payment integrity findings require review")
        self.stdout.write("Synthetic payment structural integrity passed; real funds and production readiness not asserted.")
