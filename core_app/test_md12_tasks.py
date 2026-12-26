from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
from unittest import skipUnless
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, transaction, DatabaseError
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from core_app.lumi import execution as engine, tools
from core_app.test_md11_tools import Fixture, CONFIG, m

DATA = dict(quantity="2", unit="kg", currency="GHS", amount="15.00")
LOCAL = dict(CONFIG, MD12_SYNTHETIC=True, MD12_SUSPEND=())


class Plan(Fixture):
    def start(self, data=DATA, action="order.attest", key=None):
        return engine.propose(
            self.user, "pwa", self.id, action, data, key=key or uuid4()
        )

    def step(self, e, command="run", data=DATA, approval=None):
        return engine.advance(
            self.user,
            "pwa",
            e.task,
            command,
            revision=e.sequence,
            data=data,
            approval=approval,
        )

    def token(self, event):
        return engine.review(self.user, "pwa", event.task, DATA)["approval"]

    def pending(self):
        event = self.start()
        for _ in range(3):
            event = self.step(event)
        return event


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL")
@override_settings(**LOCAL)
class Tasks(Plan, TestCase):
    def test_confirmation(self):
        before = m.Order.objects.values().get(pk=self.order.pk)
        event = self.pending()
        self.assertEqual(event.state, "awaiting_confirmation")
        for token in (None, event.seal, str(self.preview(self.read()).key)):
            with self.assertRaises(PermissionDenied):
                self.step(event, "confirm", approval=token)
        token = self.token(event)
        last = self.step(event, "confirm", approval=token)
        for e in (event, last):
            with self.assertRaises(PermissionDenied):
                self.step(e, "confirm", approval=token)
        done = self.step(last, "confirm", approval=self.token(last))
        self.assertEqual((done.state, done.completed), ("completed", 5))
        self.assertEqual(before, m.Order.objects.values().get(pk=self.order.pk))
        self.assertEqual(engine.health()["states"], {"completed": 1})
        self.assertFalse(
            engine.Event.objects.filter(payload_hash__contains="15.00").exists()
        )

    def test_policy(self):
        for overrides in [
            dict(MD12_SYNTHETIC=False),
            dict(DJANGO_ENV="production"),
            dict(MD11_LUMI_STOP=True),
            dict(MD12_SUSPEND=("order.inspect",)),
        ]:
            with self.settings(**overrides), self.assertRaises(PermissionDenied):
                self.start()
        for name in ("refund", "order.preview", "store.mark", "order.payout"):
            with self.assertRaises(PermissionDenied):
                self.start(action=name)

    def test_payload(self):
        for change in [
            dict(quantity=True),
            dict(amount="2.001"),
            dict(unit="box"),
            dict(currency="USD"),
            dict(actor=1),
            dict(quantity="0"),
        ]:
            with self.assertRaises(PermissionDenied):
                self.start(DATA | change)
        e = self.pending()
        with self.assertRaises(PermissionDenied):
            self.step(e, "confirm", DATA | dict(amount="16"), self.token(e))

    def test_stale(self):
        e = self.pending()
        token = self.token(e)
        self.order.save(update_fields=["updated_at"])
        with self.assertRaises(PermissionDenied):
            self.step(e, "confirm", approval=token)

    def test_scope(self):
        e = self.start()
        with self.assertRaises(PermissionDenied):
            engine.advance(
                self.other, "pwa", e.task, "run", revision=e.sequence, data=DATA
            )
        self.market.active = False
        self.market.save()
        with self.assertRaises(PermissionDenied):
            self.step(e)

    def test_revocation(self):
        e = self.start()
        from core_app.grants import change_grant

        change_grant(
            m.RoleGrant.objects.get(user=self.user).pk, "REVOKED", development=True
        )
        with self.assertRaises(PermissionDenied):
            self.step(e)

    def test_clarify_cancel_replan(self):
        e = self.start(None)
        with self.assertRaises(PermissionDenied):
            self.step(e)
        e = self.step(e, "clarify")
        self.assertEqual(self.step(e, "cancel").state, "cancelled")
        with self.assertRaises(PermissionDenied):
            self.step(e)
        self.assertEqual(self.step(self.start(), "escalate").state, "escalated")

    def test_duplicate(self):
        e = self.start()
        self.assertEqual(e.pk, self.start(key=e.task).pk)
        with self.assertRaises(PermissionDenied):
            self.start(DATA | dict(quantity="3"), key=e.task)

    def test_recovery(self):
        e = self.start()
        with patch.object(
            engine, "_perform", side_effect=RuntimeError
        ), self.assertRaises(RuntimeError):
            self.step(e)
        self.assertEqual(self.step(e).completed, 1)

    def test_failure(self):
        a = self.start()
        b = self.step(self.start())
        with patch.object(engine, "_perform", side_effect=ValidationError("private")):
            self.assertEqual(self.step(a).state, "failed")
            self.assertEqual(self.step(b).state, "partial")

    def test_expire(self):
        self.start()
        with patch.object(
            timezone, "now", return_value=timezone.now() + timedelta(minutes=6)
        ):
            engine.expire_tasks.run()
            engine.expire_tasks.run()
        self.assertEqual(engine.health()["states"], {"expired": 1})

    def test_session_generation(self):
        e = self.start()
        m.Profile.objects.filter(user=self.user).update(session_generation=1)
        with self.assertRaises(PermissionDenied):
            self.step(e)

    def test_approval_expiry(self):
        e = self.pending()
        token = self.token(e)
        with patch.object(
            timezone, "now", return_value=timezone.now() + timedelta(minutes=6)
        ):
            self.assertEqual(self.step(e, "confirm", approval=token).state, "expired")

    def test_downgrade_guard(self):
        from importlib import import_module
        from django.apps import apps

        migration = import_module("core_app.migrations.0058_lumi_tasks")
        self.start()
        with self.assertRaises(RuntimeError):
            migration.reverse(apps, connection.schema_editor())

    def test_guard(self):
        self.start()
        for change in (
            lambda: engine.Event.objects.update(state="completed"),
            lambda: engine.Event.objects.all().delete(),
        ):
            with self.assertRaises(DatabaseError), transaction.atomic():
                change()


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL")
@override_settings(**LOCAL)
class Race(Plan, TransactionTestCase):
    def test_once(self):
        event = self.pending()

        token = self.token(event)

        def submit(_):
            try:
                actor = m.User.objects.get(pk=self.user.pk)
                return engine.advance(
                    actor,
                    "pwa",
                    event.task,
                    "confirm",
                    revision=event.sequence,
                    approval=token,
                    data=DATA,
                ).completed
            except PermissionDenied:
                return 0
            finally:
                connections.close_all()

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit, range(2))), [0, 4])
