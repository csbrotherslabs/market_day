from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User, AnonymousUser
from django.core.exceptions import PermissionDenied, ImproperlyConfigured
from django.core.management import call_command, CommandError
from django.db import connection, connections, DatabaseError, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from core_app import test_md10_foundation as md10
from core_app.models import (
    LumiRequest,
    LumiExecution,
    AuditEvent,
    RoleGrant,
    Market,
    Profile,
)
from core_app.lumi.config import load
from core_app.lumi.conversations import response
from core_app.lumi.jobs import execute, recover
from core_app.lumi.orchestration import submit
from core_app.lumi.tools import resolve

MOCK = dict(
    DJANGO_ENV="test", MD11_LUMI_MODE="mock", MD11_LUMI_STOP=False, STAFF_MFA_KEY=""
)


def envelope():
    return {"key": str(uuid4()), "topic": "guide", "channel": "pwa"}


@override_settings(**MOCK)
class Foundation(TestCase):
    def setUp(self):
        self.actor = User.objects.create_user(username="synthetic-lumi")
        self.data = envelope()

    def test_configuration(self):
        self.assertEqual(load("development", {}), ("disabled", True))
        self.assertEqual(
            load("test", {"MD11_LUMI_MODE": "mock", "MD11_LUMI_STOP": "0"}),
            ("mock", False),
        )
        for env, value in [
            ("production", "mock"),
            ("test", "live"),
            ("test", "invalid"),
        ]:
            with self.assertRaises(ImproperlyConfigured):
                load(env, {"MD11_LUMI_MODE": value})

    def test_off(self):
        for config in [
            dict(DJANGO_ENV="production"),
            dict(MD11_LUMI_MODE="disabled"),
            dict(MD11_LUMI_STOP=True),
            dict(MD11_LUMI_STOP="0"),
        ]:
            with self.settings(**config), self.assertRaises(PermissionDenied):
                submit(self.actor, self.data)
        self.assertFalse(LumiRequest.objects.exists())

    def test_closed_schema(self):
        for update in [
            dict(prompt="private"),
            dict(topic="order"),
            dict(channel="whatsapp"),
            dict(key=12),
            dict(role="ADMIN_STAFF"),
            dict(tool="refund"),
            dict(topic=[]),
        ]:
            with self.assertRaises(ValueError):
                submit(self.actor, self.data | update)
        self.assertFalse(LumiRequest.objects.exists())
        with self.assertRaises(PermissionDenied):
            resolve("refund")

    def test_owner(self):
        a = submit(self.actor, self.data)
        other = User.objects.create_user(username="other")
        with self.assertRaises(PermissionDenied):
            response(other, a.request_id)
        with self.assertRaises(PermissionDenied):
            submit(AnonymousUser(), self.data)
        self.assertNotEqual(a.request_id, submit(other, self.data).request_id)

    def test_replay_and_minimization(self):
        with patch(
            "core_app.lumi.providers.MockProvider.reply", return_value="guide"
        ) as reply:
            a = submit(self.actor, self.data)
            self.assertEqual(submit(self.actor, self.data), a)
            reply.assert_called_once_with("guide")
        with self.assertRaises(PermissionDenied):
            submit(self.actor, self.data | dict(topic="limits"))
        self.assertEqual(
            len(
                {
                    a.request_id,
                    a.conversation_id,
                    a.message_id,
                    a.response_id,
                    LumiExecution.objects.get().pk,
                }
            ),
            5,
        )
        events = AuditEvent.objects.filter(correlation_id=a.request_id)
        self.assertEqual(
            set(events.values_list("action", flat=True)), {"lumi.accept", "lumi.guide"}
        )
        self.assertFalse(events.exclude(reason="").exists())

    def test_commit_delivery(self):
        with patch.object(
            execute, "apply_async"
        ) as queue, self.captureOnCommitCallbacks(execute=True):
            a = submit(self.actor, self.data, background=True)
            self.assertEqual(a.status, "pending")
            self.assertEqual(submit(self.actor, self.data, background=True), a)
            queue.assert_not_called()
        queue.assert_called_once_with(
            args=[str(a.request_id)], retry=False, expires=300
        )
        for key in (None, {}, "invalid", str(a.request_id), str(a.request_id)):
            execute.run(key)
        self.assertEqual(response(self.actor, a.request_id).status, "guide")
        self.assertEqual(LumiExecution.objects.count(), 1)

    def test_interruption(self):
        with patch.object(
            execute, "apply_async", side_effect=OSError
        ), self.captureOnCommitCallbacks(execute=True):
            a = submit(self.actor, self.data, background=True)
        with self.settings(MD11_LUMI_STOP=True):
            recover.run()
            execute.run(str(a.request_id))
            self.assertFalse(LumiExecution.objects.exists())
        recover.run()
        self.assertEqual(response(self.actor, a.request_id).status, "guide")

    def test_expiry(self):
        a = submit(self.actor, self.data, background=True)
        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(minutes=6),
        ), patch("core_app.lumi.providers.MockProvider.reply") as provider:
            recover.run()
            provider.assert_not_called()
            self.assertEqual(response(self.actor, a.request_id).status, "expired")

    def test_revocation(self):
        a = submit(self.actor, self.data, background=True)
        RoleGrant.objects.filter(user=self.actor).update(status="SUSPENDED")
        recover.run()
        self.assertEqual(LumiExecution.objects.get().result, "denied")
        with self.assertRaises(PermissionDenied):
            response(self.actor, a.request_id)

    def test_generation(self):
        a = submit(self.actor, self.data, background=True)
        Profile.objects.filter(user=self.actor).update(session_generation=2)
        recover.run()
        self.assertEqual(LumiExecution.objects.get().result, "denied")
        with self.assertRaises(PermissionDenied):
            response(self.actor, a.request_id)

    def test_personnel(self):
        self.market = Market.objects.create(name="Synthetic", country="GH")
        actor = md10.Foundation.staff(self, "PRICE_ADMIN")
        data = self.data | dict(channel="personnel")
        with self.assertRaises(PermissionDenied):
            submit(actor, data, background=True)
        a = submit(actor, data)
        self.assertEqual(a.status, "guide")
        actor._staff_mfa = None
        with self.assertRaises(PermissionDenied):
            response(actor, a.request_id)

    def test_role_switch(self):
        a = submit(self.actor, self.data)
        RoleGrant.objects.create(
            user=self.actor, role="SELLER", source="APPROVED", scope="OWNED"
        )
        self.actor._workspace_context = "SELLER"
        with self.assertRaises(PermissionDenied):
            response(self.actor, a.request_id)
        self.assertEqual(submit(self.actor, envelope()).status, "guide")

    def test_provider_boundary(self):
        with patch(
            "core_app.lumi.providers.MockProvider.reply",
            side_effect=[TimeoutError(), "GHS 900.00", "limits"],
        ):
            for _ in range(3):
                a = submit(self.actor, envelope())
                self.assertEqual(a.status, "failed")
                self.assertNotIn("900", a.text)

    def test_transaction_rollback_no_publish(self):
        with patch.object(
            execute, "apply_async"
        ) as queue, self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError), transaction.atomic():
                submit(self.actor, self.data, background=True)
                raise RuntimeError
        queue.assert_not_called()
        self.assertFalse(LumiRequest.objects.exists())

    def test_no_implicit_workspace_override(self):
        self.actor._workspace_context = "ADMIN_STAFF"
        with self.assertRaises(PermissionDenied):
            submit(self.actor, self.data)

    def test_atomic(self):
        with patch(
            "core_app.lumi.orchestration.record_audit", side_effect=RuntimeError
        ), self.assertRaises(RuntimeError):
            submit(self.actor, self.data)
        self.assertFalse(LumiRequest.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action="lumi.accept").exists())

    def test_bounded(self):
        with patch("django.utils.timezone.now", return_value=timezone.now()):
            for _ in range(10):
                submit(self.actor, envelope(), background=True)
            with self.assertRaises(PermissionDenied):
                submit(self.actor, envelope())
            submit(
                User.objects.create_user(username="extra"), envelope(), background=True
            )
            recover.run()
            self.assertEqual(LumiExecution.objects.count(), 10)
            recover.run()
            self.assertEqual(LumiExecution.objects.count(), 11)

    def test_guards(self):
        submit(self.actor, self.data)
        for model, field in (
            (LumiRequest, "message_id"),
            (LumiExecution, "response_id"),
        ):
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.update(**{field: uuid4()})
        with self.assertRaises(DatabaseError), transaction.atomic():
            LumiExecution.objects.all().delete()


@override_settings(**MOCK)
class Retention(TransactionTestCase):
    def test_replay_race_and_downgrade(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL required")
        user = User.objects.create_user(username="race")
        data = envelope()
        barrier = Barrier(2)

        def send(_):
            try:
                actor = User.objects.get(pk=user.pk)
                barrier.wait(timeout=10)
                return submit(actor, data)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.map(send, range(2))
        self.assertEqual(a, b)
        self.assertEqual(LumiExecution.objects.count(), 1)
        with self.assertRaisesMessage(RuntimeError, "Preserve Lumi evidence"), transaction.atomic():
            MigrationExecutor(connection).migrate(
                [("core_app", "0055_morning_digests")]
            )
        stream = StringIO()
        call_command("check_lumi_foundation", stdout=stream)
        self.assertIn("2/2", stream.getvalue())
        self.assertNotIn("race", stream.getvalue())
        AuditEvent.objects.filter(action="lumi.accept").delete()
        with self.assertRaises(CommandError):
            call_command("check_lumi_foundation", stdout=StringIO())
