"""Operator terminal only. Never accept recovery keys as command arguments."""
import getpass
import json
import subprocess
import sys
import warnings

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from testing_center import operations as ops, recovery
from testing_center.access import locked
from testing_center.field import live
from testing_center.models import IncidentEntry

ARITY = {"monitor": 0, "status": 0, "history": 0, "duty": 2, "report": 2, "ack": 3,
         "handoff": 3, "recovered": 3, "closed": 3, "backup": 1, "drill": 3}


def custody_key():
    if not sys.stdin.isatty():
        raise CommandError("Use a private interactive terminal")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass("Separate recovery key (hidden): ").strip().encode("ascii")


class Command(BaseCommand):
    help = "MD14 local incident and recovery console. Use aliases and case references only."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=ARITY)
        parser.add_argument("values", nargs="*")

    def handle(self, action, values, **options):
        if settings.SETTINGS_MODULE != "marketflow_project.settings_uat" or len(values) != ARITY[action]:
            raise CommandError("Check the UAT launcher and operator arguments")
        try:
            if action == "monitor":
                return json.dumps(ops.monitor())
            if action in ("backup", "drill"):
                task = recovery.backup if action == "backup" else recovery.drill
                return json.dumps(task(*values, custody_key()))
            with transaction.atomic():
                gate = locked()
                if action == "history":
                    entries = IncidentEntry.objects.order_by("-pk")[:50].values()
                    return json.dumps(list(entries), default=str)
                if action == "duty":
                    ops.duty(*values)
                elif action == "report":
                    ops.contain(*values)
                elif action != "status":
                    ops.transition(action, *values)
                gate.refresh_from_db()
                return json.dumps(dict(ops.summary(gate), field=live(gate)))
        except (PermissionDenied, InvalidToken, ValueError, OSError, subprocess.SubprocessError,
                getpass.GetPassWarning):
            raise CommandError("Operation refused. Check state, references, custody and drill target.") from None
