"""MD8 evidence gate. Does not start services, send messages or mutate the DB."""
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connection
from core_app.management.commands.check_geospatial_integrity import preflight
from core_app.communications import qualification as q

CHECKS=("check_communication_foundation","check_phone_identity_integrity","check_phone_otp_integrity",
        "check_communication_delivery_integrity","check_business_notifications","check_communication_experience",
        "check_communication_usage")

class Command(BaseCommand):
    help="Read-only MD8 integrated integrity, synthetic budget and retained evidence checks."

    def add_arguments(self,parser):
        parser.add_argument("--require-postgresql",action="store_true")
        parser.add_argument("--require-mock-config",action="store_true")

    def handle(self,*args,**opts):
        preflight(opts["require_postgresql"])
        failed=[]
        for name in CHECKS:
            self.stdout.write(f"--- {name} ---")
            try:call_command(name,stdout=self.stdout,stderr=self.stderr)
            except CommandError:failed.append(name)
        guards=q.enabled_guards() & q.GUARDS
        if connection.vendor=="postgresql" and guards!=q.GUARDS:failed.append("MD8 PostgreSQL guard contract")
        self.stdout.write(f"Exact MD8 PostgreSQL guard contracts enabled: {len(guards)}/{len(q.GUARDS)}")
        for label,fn in (("phone revision chain",q.claim_errors),("OTP chain",q.otp_errors),
            ("consent chain",q.consent_errors),("delivery projection",q.delivery_errors),
            ("support chain/ciphertext",q.support_errors),("Lumi metadata",q.lumi_errors)):
            errors=fn()
            self.stdout.write(f"{label} inconsistencies: {errors}")
            if errors:failed.append(label)
        used,observed,cap,alert,invalid=q.budget_findings()
        self.stdout.write(f"Current UTC-day synthetic reservations: {used}; retained observed attempts: {observed}; configured cap: {cap}; alert: {'yes' if alert else 'no'}")
        if invalid:failed.append("current mock budget")
        mock=q.mock_configured()
        self.stdout.write(f"Complete mock configuration: {'enabled' if mock else 'not enabled'}; live providers unavailable.")
        if opts["require_mock_config"] and not mock:failed.append("explicit mock configuration")
        if failed:raise CommandError("MD8 integrity failed: "+", ".join(failed)+". No data changed.")
        self.stdout.write("MD8 structural integrity passed. Synthetic evidence only; no live/provider/security audit or production approval certified.")
