from datetime import timedelta
from io import StringIO
import json
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.test import Client, TestCase

from . import field, operations as ops
from .acceptance import HOST, SESSION, login
from .access import operate
from .dashboard import issue
from .models import Campaign, Custody, Gate, IncidentEntry, Membership
from .workspace import assign


class OperationsTests(TestCase):
    def setUp(self):
        ops.duty("primary-one", "backup-two")

    def test_auto_containment(self):
        operate("open")
        c = Campaign.objects.create(name="Synthetic")
        key = operate("invite", "buyer-01", "buyer")
        tester = Client(HTTP_HOST=HOST)
        self.assertEqual(login(tester, key).status_code, 302)
        field.start(c.pk, "field.example.test", str(uuid4()))
        pending = operate("invite", "buyer-02", "buyer")
        run = assign(dict(code="T01", buyer=str(Membership.objects.get(tester__alias="buyer-01").pk)), c)
        r = tester.post(f"/uat/work/{run.pk}/", dict(action="failed", note="stop",
                                                    severity="P0", version=1))
        self.assertContains(r, "Testing stopped")
        gate = Gate.objects.get()
        self.assertFalse(gate.opened)
        self.assertIsNone(gate.field_id)
        self.assertEqual(tester.get(SESSION).status_code, 404)
        self.assertEqual(run.results.count(), 1)
        self.assertTrue(ops.summary(gate)["escalate"])
        self.assertEqual(ops.active().reference, f"defect-{run.defects.get().pk}")
        with self.assertRaises(PermissionDenied):
            operate("open")
        self.close()
        self.assertFalse(Gate.objects.get().opened)
        operate("open")
        self.assertEqual(login(tester, pending, "buyer-02").status_code, 403)

    def close(self):
        for action, actor in [("ack", "primary-one"), ("handoff", "backup-two"),
                              ("recovered", "backup-two"), ("closed", "primary-one")]:
            ops.transition(action, ops.active().pk, actor, "case-123")

    def test_review_and_versions(self):
        event = ops.contain("P1", "case-1")
        with self.assertRaises(PermissionDenied):
            ops.transition("recovered", event.pk, "primary-one", "case-1")
        next_event = ops.transition("ack", event.pk, "primary-one", "case-1")
        with self.assertRaises(PermissionDenied):
            ops.transition("handoff", event.pk, "backup-two", "case-1")
        done = ops.transition("recovered", next_event.pk, "primary-one", "case-1")
        with self.assertRaises(PermissionDenied):
            ops.transition("closed", done.pk, "primary-one", "case-1")
        with self.assertRaises(PermissionDenied):
            ops.duty("primary-one", "new-backup")
        self.assertEqual(ops.active(), done)

    def test_clock_and_cli(self):
        event = ops.contain("P1", "case-2")
        for minutes, expected in [(14, False), (15, True), (30, True)]:
            output = StringIO()
            with patch("testing_center.operations.now", return_value=event.at+timedelta(minutes=minutes)):
                call_command("uat_ops", "status", stdout=output)
            status = json.loads(output.getvalue())
            self.assertEqual(status["escalate"], expected)
            self.assertEqual(status["release"], "blocked")
            self.assertFalse(status["local"])

    def test_evidence_hold(self):
        campaign = Campaign.objects.create(name="Retained")
        ops.contain("P0", "case-3")
        founder = Client(HTTP_HOST=HOST)
        founder.post("/uat/founder/", {"action": "enter", "token": issue()})
        self.assertContains(founder.get("/uat/founder/"), "case-3")
        for action in ("purge", "archive", "launch", "decision", "create"):
            response = founder.post("/uat/review/", dict(action=action, campaign=campaign.pk))
            self.assertEqual(response.status_code, 403)

    def test_history_protection(self):
        ops.contain("P0", "test-only")
        self.close()
        Custody.objects.create(archive=uuid4(), actor="custodian", digest="0"*64,
                               images=1, elapsed_ms=3, action="backup")
        for model in (IncidentEntry, Custody):
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.update(actor="replacement")
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.all().delete()

    def test_bad_duty_and_invalid_ref(self):
        with self.assertRaises(PermissionDenied):
            ops.duty("same", "same")
        operate("open")
        with self.assertRaises(PermissionDenied):
            ops.contain("P1", "https://example.test/")
        self.assertTrue(Gate.objects.get().opened)

    def test_alerts(self):
        sample = dict(database=True, migrated=True, paused=False, broker=True,
                      worker=False, backlog=100)
        ops.contain("P0", "incident-17")
        with patch("core_app.md13_ops.metrics", return_value=sample):
            result = ops.monitor()
        self.assertEqual({a["code"] for a in result["alerts"]}, {"worker", "backlog", "incident"})
        self.assertTrue(all(a["transport"] == "mock" for a in result["alerts"]))
        self.assertFalse(result["operations"]["field"])
        self.assertEqual(result["operations"]["owner"], "backup-two")

    def test_archive_integrity_and_key_separation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cryptography.fernet import Fernet, InvalidToken
        from . import recovery

        with TemporaryDirectory() as tmp, self.settings(MD14_EVIDENCE_ROOT=Path(tmp)/"images"):
            root = Path(tmp)/"images"
            root.mkdir()
            key = Fernet.generate_key()
            with patch.object(recovery, "check_source", return_value={}), \
                    patch.object(recovery, "snapshot", return_value={}), \
                    patch.object(recovery, "postgres", return_value=b"test-dump"):
                package = recovery.backup("primary-one", key)
                uid, digest = package["archive"], package["digest"]
                with self.assertRaises(PermissionDenied):
                    recovery.drill("primary-one", uid, digest, key)
                with self.assertRaises(InvalidToken):
                    recovery.drill("backup-two", uid, digest, Fernet.generate_key())
                with self.assertRaises(PermissionDenied):
                    recovery.drill("backup-two", uid, "0"*64, key)
                (recovery.directory(uid)/"database").write_bytes(b"changed")
                with self.assertRaises(InvalidToken):
                    recovery.drill("backup-two", uid, digest, key)
                (root/"orphan.png").write_bytes(b"orphan")
                with self.assertRaises(PermissionDenied):
                    recovery.backup("primary-one", key)
                self.assertFalse(Custody.objects.filter(action="verified").exists())

    def test_backup_refuses_active_gate_and_test_db(self):
        from .recovery import check_source

        with self.assertRaises(PermissionDenied):
            check_source()
        operate("open")
        with self.assertRaises(PermissionDenied):
            check_source()
