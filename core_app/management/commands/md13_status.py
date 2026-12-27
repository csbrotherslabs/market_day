import json

from django.core.management.base import BaseCommand, CommandError

from core_app.md13_ops import metrics, report


class Command(BaseCommand):
    help = "Private operator status or synthetic escalation drill. No real notifications."

    def add_arguments(self, parser):
        parser.add_argument("--simulate", action="store_true")
        parser.add_argument("--strict", action="store_true")

    def handle(self, *args, **options):
        if options["simulate"]:
            baseline = dict(database=True, configuration=True, migrated=True, broker=True,
                            worker=True, paused=False, backlog=0, stalled=0, uncertain=0, escalated=0)
            failure = dict(baseline, worker=False, backlog=100, stalled=1, uncertain=1, escalated=1)
            steps = [(0, "detect", failure), (15, "backup_ack", failure),
                     (30, "contain", dict(failure, paused=True)), (45, "recover", baseline)]
            timeline = [dict(minute=t, phase=phase, **report(values, t)) for t, phase, values in steps]
            if not (len(timeline[0]["alerts"]) == 5 and all(a["escalate"] for a in timeline[1]["alerts"])
                    and all(a["action"] == "contain" for a in timeline[2]["alerts"])
                    and not timeline[-1]["alerts"]):
                raise CommandError("Escalation drill failed")
            result = dict(simulated=True, timeline=timeline)
        else:
            result = report(metrics())
        self.stdout.write(json.dumps(result, sort_keys=True))
        if options["strict"] and result.get("alerts"):
            raise CommandError("Operator attention required")
