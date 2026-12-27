"""Integrated MD1–MD8 structural readiness; never a production release approval."""
from django.core.management import BaseCommand, CommandError, call_command
from core_app.management.commands.check_geospatial_integrity import preflight

class Command(BaseCommand):
    help="Run integrated MD1–MD8 structural checks on a quiescent, migrated database."

    def add_arguments(self,parser):
        parser.add_argument("--require-postgresql",action="store_true")
        parser.add_argument("--require-postgis",action="store_true")
        parser.add_argument("--require-complete-images",action="store_true")
        parser.add_argument("--require-mock-config",action="store_true")

    def handle(self,*args,**opts):
        pg=opts["require_postgresql"] or opts["require_postgis"]
        preflight(pg)
        failed=[]
        for name,kwargs in (
            ("check_logistics_readiness",dict(require_postgresql=pg,require_postgis=opts["require_postgis"],
                require_complete_images=opts["require_complete_images"])),
            ("check_communication_integrity",dict(require_postgresql=pg,require_mock_config=opts["require_mock_config"])),
        ):
            self.stdout.write(f"--- {name} ---")
            try:call_command(name,stdout=self.stdout,stderr=self.stderr,**kwargs)
            except CommandError:failed.append(name)
        if failed:raise CommandError("Integrated MD1–MD8 integrity failed: "+", ".join(failed)+". No data changed.")
        self.stdout.write("Integrated MD1–MD8 structural integrity passed. Review historical/operational findings separately.")
        self.stdout.write("Production readiness NOT asserted. Ghana live mapping, WhatsApp/SMS, consent, privacy/retention, translations, real devices, AI, payment, audit and staffing require separate evidence.")
