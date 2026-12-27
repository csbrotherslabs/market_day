"""Integrated MD7 qualification; run on a quiescent, migrated database."""
from django.core.management import BaseCommand, CommandError, call_command
from core_app.management.commands.check_geospatial_integrity import preflight


class Command(BaseCommand):
    help = "Run integrated MD1–MD7 evidence checks. Does not authorize production."
    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql",action="store_true")
        parser.add_argument("--require-complete-images",action="store_true")
        parser.add_argument("--require-postgis",action="store_true")

    def handle(self,*args,**opts):
        preflight(opts["require_postgresql"])
        failed=[]
        for name,kwargs in (
            ("check_fulfillment_readiness",{k:opts[k] for k in ("require_postgresql","require_complete_images")}),
            ("check_geospatial_integrity",{k:opts[k] for k in ("require_postgresql","require_postgis")}),
            ("check_delivery_integrity",{"require_postgresql":opts["require_postgresql"]}),
            ("check_mapping_usage",{}),
        ):
            self.stdout.write(f"--- {name} ---")
            try:
                call_command(name,stdout=self.stdout,stderr=self.stderr,**kwargs)
            except CommandError:
                failed.append(name)
        if failed:
            raise CommandError("Integrated logistics integrity failed: "+", ".join(failed)+". No data changed.")
        self.stdout.write("Integrated logistics integrity passed; review historical and operational findings separately.")
        self.stdout.write("Production readiness not asserted. Ghana mapping accuracy, live provider billing, physical delivery, real GPS/Redis/WebSocket infrastructure, staffing and payment are not certified.")
