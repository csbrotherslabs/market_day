"""Aggregate synthetic refund/financial exception checks; no PII or real-funds claim."""
from importlib import import_module
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction


class Command(BaseCommand):
    help = "Check synthetic adjustments, refunds, evidence links and retained holds."

    def handle(self,*args,**options):
        if connection.vendor!="postgresql":
            raise CommandError("PostgreSQL required for adjustment integrity")
        guards=import_module("core_app.migrations.0048_financial_adjustments").GUARDS
        queries={
            "Invalid confirmed refund evidence": """SELECT count(*) FROM core_app_financialadjustment a JOIN core_app_paymentintent p ON p.id=a.intent_id
                LEFT JOIN core_app_mockrefund r ON r.adjustment_id=a.id LEFT JOIN core_app_ledgerjournal j ON j.id=a.journal_id
                WHERE a.state='confirmed' AND (r.adjustment_id IS NULL OR r.status<>'succeeded' OR r.amount_minor<>a.amount_minor
                OR j.id IS NULL OR NOT j.posted OR j.kind<>'refund' OR j.source_id<>p.journal_id OR j.total_minor<>a.amount_minor OR j.evidence_ref<>a.id OR j.idempotency_key<>a.id)""",
            "Collection refund cap violations": """SELECT count(*) FROM (SELECT p.id FROM core_app_paymentintent p
                JOIN core_app_financialadjustment a ON a.intent_id=p.id WHERE a.state NOT IN ('rejected','closed')
                GROUP BY p.id,p.amount_minor HAVING sum(a.amount_minor)>p.amount_minor) bad""",
            "Refund journals without confirmation": """SELECT count(*) FROM core_app_ledgerjournal j WHERE j.kind='refund'
                AND NOT EXISTS(SELECT 1 FROM core_app_financialadjustment a WHERE a.journal_id=j.id AND a.state='confirmed')""",
            "Invalid provider refund binding": """SELECT count(*) FROM core_app_mockrefund r JOIN core_app_financialadjustment a ON a.id=r.adjustment_id
                JOIN core_app_mockcollection c ON c.intent_id=a.intent_id WHERE r.amount_minor<>a.amount_minor OR r.currency<>'GHS'
                OR r.collection_reference<>c.reference OR r.reference<>'mock-refund-'||replace(a.id::text,'-','')
                OR a.state NOT IN ('submitted','uncertain','confirmed','failed','closed') OR (a.state IN ('failed','closed') AND r.status<>'failed')""",
            "Submitted adjustments missing provider evidence": """SELECT count(*) FROM core_app_financialadjustment a
                WHERE a.state IN ('submitted','uncertain','confirmed','failed') AND NOT EXISTS(SELECT 1 FROM core_app_mockrefund r WHERE r.adjustment_id=a.id)""",
            "Invalid financial approval separation": """SELECT count(*) FROM core_app_financialadjustment a JOIN core_app_paymentintent p ON p.id=a.intent_id
                JOIN core_app_order o ON o.id=p.order_id WHERE a.prepared_by_id=a.reviewed_by_id OR a.prepared_by_id=a.authorized_by_id OR a.reviewed_by_id=a.authorized_by_id
                OR o.buyer_id IN (a.prepared_by_id,a.reviewed_by_id,a.authorized_by_id) OR EXISTS(SELECT 1 FROM core_app_orderitem i
                JOIN core_app_sellerprofile s ON s.id=i.seller_id WHERE i.order_id=o.id AND s.user_id IN (a.prepared_by_id,a.reviewed_by_id,a.authorized_by_id))""",
            "Cancelled funded orders without full refund": """SELECT count(*) FROM core_app_order o WHERE o.status='CANCELLED' AND o.financial_version=1
                AND md9_payment_funded(o.id) AND NOT md9_d_cancel_resolved(o.id)""",
        }
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            missing=0
            for name,table in guards:
                cursor.execute("""SELECT count(*) FROM pg_trigger t WHERE t.tgname=%s AND t.tgrelid=to_regclass(%s)
                    AND t.tgenabled IN ('O','A') AND NOT t.tgisinternal""",[name,table])
                missing+=cursor.fetchone()[0]!=1
            self.stdout.write(f"Missing adjustment guards: {missing}")
            if missing:
                raise CommandError("Adjustment guards unavailable")
            errors=0
            for label,sql in queries.items():
                cursor.execute(sql)
                count=cursor.fetchone()[0]
                errors+=count
                self.stdout.write(f"{label}: {count}")
            cursor.execute("SELECT state,count(*) FROM core_app_financialadjustment GROUP BY state ORDER BY state")
            for state,count in cursor.fetchall():
                self.stdout.write(f"Retained {state} cases: {count}")
        if errors:
            raise CommandError("Adjustment integrity failed")
        self.stdout.write("Synthetic adjustment structural integrity passed; no real funds or production readiness asserted.")
