"""Fail closed on missing synthetic guards. Never grants admission."""
from io import StringIO
import json

from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connection, transaction

from core_app.management.commands.check_geospatial_integrity import preflight
from core_app.md13_founder import SCENARIOS
from core_app.models import RehearsalEvent


def check_history(events):
    """Check ordering independently of the operator's command and projection."""
    first = next(events, None)
    if not first or first.kind != "opened" or not first.expires_at:
        raise CommandError("Missing rehearsal opening")
    member = None
    scenario = 0
    state = "pending"
    simulated = closed = False
    seen = set()
    for row in events:
        if closed or row.market_id != first.market_id or row.created_at < first.created_at:
            raise CommandError("Invalid rehearsal boundary")
        if row.kind != "joined" and row.actor_id != first.actor_id:
            raise CommandError("Unexpected operator")
        if row.kind == "closed":
            closed = True
        elif row.kind == "simulated":
            if member != "removed" or simulated:
                raise CommandError("Invalid simulation completion")
            simulated = True
        elif row.scenario:
            allowed = {"pending": ("defect", "passed"), "defect": ("fixed",),
                       "fixed": ("retested", "defect"), "retested": ("passed", "defect")}
            if (not simulated or scenario >= len(SCENARIOS) or row.scenario != SCENARIOS[scenario]
                    or row.kind not in allowed[state] or not row.digest or row.digest in seen
                    or (row.kind == "defect") != bool(row.severity)):
                raise CommandError("Invalid decision sequence")
            seen.add(row.digest)
            state = row.kind
            if state == "passed":
                scenario += 1
                state = "pending"
        else:
            transitions = {None: ("issued", "revoked"), "issued": ("issued", "bound", "revoked"),
                           "bound": ("issued", "joined", "revoked"), "revoked": ("issued", "revoked"),
                           "joined": ("removed", "suspended"), "suspended": ("removed",)}
            if row.kind not in transitions.get(member, ()):
                raise CommandError("Invalid admission sequence")
            member = row.kind
    return scenario


def check_guard():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT COUNT(*) FROM pg_trigger t JOIN pg_proc p ON t.tgfoid = p.oid
            WHERE t.tgrelid='core_app_rehearsalevent'::regclass
              AND t.tgname='md13_event_guard' AND t.tgenabled IN ('O','A')
              AND t.tgtype=27 AND NOT t.tgisinternal AND t.tgqual IS NULL
              AND p.oid='md13_keep_event()'::regprocedure
        """)
        if cursor.fetchone()[0] != 1:
            raise CommandError("Missing MD13 history protection")


class Command(BaseCommand):
    help = "Integrated MD1–MD13 structural audit on a quiescent mock PostgreSQL database."

    def add_arguments(self, parser):
        parser.add_argument("--require-complete-images", action="store_true")
        parser.add_argument("--require-postgis", action="store_true")

    def handle(self, *args, **opts):
        if (settings.DJANGO_ENV != "test" or settings.DEBUG or settings.MD7_MAPBOX_LIVE
                or settings.MD8_COMMUNICATION.mode != "mock" or settings.MD9_PAYMENT.mode != "mock"):
            raise CommandError("Explicit mock test configuration required")
        preflight(True)
        call_command("check_market_intelligence", integrated=True, require_mock_config=True,
                     require_postgis=opts["require_postgis"],
                     require_complete_images=opts["require_complete_images"], stdout=self.stdout)
        for name in ("check_lumi_foundation", "check_lumi_tasks"):
            call_command(name, stdout=self.stdout)
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            check_guard()
            events = RehearsalEvent.objects.order_by("pk")
            scenarios = check_history(events.iterator()) if events.exists() else 0
        drill = StringIO()
        call_command("md13_status", simulate=True, stdout=drill)
        self.stdout.write(json.dumps(dict(structural="passed", founder_passes=scenarios,
            incident_simulation=json.loads(drill.getvalue())["simulated"], admission=False,
            mandatory_gates=["Pillow", "PostGIS"], release="NO-GO"), sort_keys=True))
