"""Read-only synthetic reconciliation evidence audit."""
import json
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from core_app.models import ReconciliationRun
from core_app.payments.reconciliation import fingerprint, MATCHED


class Command(BaseCommand):
    help="Inspect retained synthetic reconciliation runs and decisions; never repairs data."

    def handle(self,*args,**options):
        if connection.vendor!="postgresql":
            raise CommandError("PostgreSQL reconciliation guards required")
        invalid=0
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cursor.execute("SELECT count(*) FROM pg_trigger WHERE tgname IN ('md9_f_capture','md9_f_review') AND tgenabled IN ('O','A') AND NOT tgisinternal")
            guards=cursor.fetchone()[0]
            rows=ReconciliationRun.objects.select_related("decision","predecessor").order_by("pk").iterator(chunk_size=50)
            total=closed=escalated=0
            for r in rows:
                total+=1
                cursor.execute("SELECT md9_f_match(%s::jsonb,%s::jsonb,%s::jsonb)::text",
                    [json.dumps(r.internal),json.dumps(r.statement),json.dumps(r.ledger)])
                bad=fingerprint(r)!=r.digest or json.loads(cursor.fetchone()[0])!=r.results
                d=getattr(r,"decision",None)
                if d:
                    closed+=d.decision=="closed"; escalated+=d.decision=="investigate"
                    bad=bad or d.reviewer_id==r.captured_by_id or (d.decision=="closed" and (
                        not r.results or any(x["result"] not in MATCHED for x in r.results)))
                if d and d.decision=="closed" and r.predecessor:
                    bad=bad or not {x["key"] for x in r.predecessor.results if x["result"] not in MATCHED}.issubset({x["key"] for x in r.results})
                invalid+=bool(bad)
        self.stdout.write(f"Reconciliation snapshots: {total}; accepted: {closed}; escalated: {escalated}; awaiting review: {total-closed-escalated}")
        self.stdout.write(f"Reconciliation guards: {guards}/2; invalid evidence: {invalid}")
        if guards!=2 or invalid:
            raise CommandError("Synthetic reconciliation integrity failed")
        self.stdout.write("Observed snapshots passed; not bank settlement, actual funds or production readiness.")
