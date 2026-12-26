from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.core.management import CommandError
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connection, connections, transaction
from django.test import TransactionTestCase, override_settings

from core_app import md13_founder as f
from core_app.management.commands.check_md13_integrity import check_history, check_guard
from core_app.communications.phone_crypto import normalize_phone
from core_app.communications.phone_identity import _key
from core_app.test_md12_operations import MOCK
from core_app.tests.test_cart_governance import fixtures
from core_app.tests.test_md8_gateway import make_claim, P1


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL")
@override_settings(**MOCK, MD13_REHEARSAL=True)
class FounderTests(TransactionTestCase):
    session = "mock-gateway-fixture"

    def setUp(self):
        self.market = fixtures()[1].store.market
        self.actor = f.User.objects.create_user("md13-operator", is_active=False)
        self.run_id = f.start(self.actor, self.market, "a" * 40)
        self.key = _key(normalize_phone(P1))
        self.token = f.issue(self.run_id, self.actor, self.key)

    def bind(self):
        f.bind(self.run_id, self.token, self.session)

    def test_reissue_revoke(self):
        token = f.issue(self.run_id, self.actor, self.key)
        with self.assertRaises(PermissionDenied):
            self.bind()
        f.contain(self.run_id, self.actor, "revoked")
        with self.assertRaises(PermissionDenied):
            f.bind(self.run_id, token, self.session)
        self.assertNotIn(token, str(list(f.Event.objects.values())))

    def test_expiry(self):
        with patch.object(f, "now", return_value=f.now() + timedelta(days=2)):
            with self.assertRaises(PermissionDenied):
                self.bind()

    def test_wrong_identity(self):
        self.token = f.issue(self.run_id, self.actor, "b" * 64)
        self.bind()
        with self.assertRaises(PermissionDenied):
            f.redeem(self.run_id, self.session, make_claim().user)

    def test_revoke_between_steps(self):
        self.bind()
        user = make_claim().user
        with self.assertRaises(PermissionDenied):
            f.redeem(self.run_id, "other", user)
        generation = f.redeem(self.run_id, self.session, user)
        args = (self.run_id, user, self.session, generation, self.market.pk)
        self.assertTrue(f.authorize(*args, "checkout"))
        with self.assertRaises(PermissionDenied):
            f.authorize(*args[:-1], -1, "route")
        f.contain(self.run_id, self.actor, "suspended")
        for action in f.ROUTES:
            with self.assertRaises(PermissionDenied):
                f.authorize(*args, action)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        f.contain(self.run_id, self.actor, "removed")

    def test_race(self):
        self.bind()
        user = make_claim().user
        barrier = Barrier(2)

        def attempt(_):
            try:
                barrier.wait(timeout=10)
                f.redeem(self.run_id, self.session, user)
                return True
            except PermissionDenied:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(attempt, range(2)), [True, False])
        self.assertEqual(f.Event.objects.filter(kind="joined").count(), 1)

    def test_review(self):
        args = (self.run_id, self.actor)
        with self.assertRaises(PermissionDenied):
            f.record(*args, "T01", "passed", "0" * 64)
        self.bind()
        f.redeem(self.run_id, self.session, make_claim().user)
        f.contain(*args, "removed")
        f.append(f.Event.objects.get(kind="opened"), "simulated")
        with self.assertRaises(PermissionDenied):
            f.record(*args, "T02", "passed", "1" * 64)
        f.record(*args, "T01", "defect", "1" * 64, "P0")
        with self.assertRaises(PermissionDenied):
            f.record(*args, "T01", "passed", "2" * 64)
        f.record(*args, "T01", "fixed", "2" * 64)
        f.record(*args, "T01", "retested", "3" * 64)
        for scenario in f.SCENARIOS:
            f.record(*args, scenario, "passed", f.digest(scenario))
        self.assertEqual(check_history(f.Event.objects.order_by("pk").iterator()), 15)
        self.assertIsNone(f.score(self.run_id)["next"])
        self.assertFalse(f.score(self.run_id)["admission"])
        with self.assertRaises(DatabaseError), transaction.atomic():
            f.Event.objects.all().delete()

    def test_closed(self):
        with override_settings(DJANGO_ENV="alpha"):
            with self.assertRaises(PermissionDenied):
                self.bind()
        with override_settings(MD13_EMERGENCY_STOP=True):
            with self.assertRaises(PermissionDenied):
                self.bind()
            f.contain(self.run_id, self.actor, "closed")
        with self.assertRaises(PermissionDenied):
            self.bind()

    def test_session_timeout(self):
        self.bind()
        buyer = make_claim().user
        with patch.object(f, "now", return_value=f.now() + timedelta(minutes=11)):
            with self.assertRaises(PermissionDenied):
                f.redeem(self.run_id, self.session, buyer)

    def test_downgrade_refusal(self):
        from io import StringIO
        from django.core.management import call_command
        with self.assertRaisesRegex(RuntimeError, "Retain rehearsal evidence"):
            call_command("migrate", "core_app", "0058", interactive=False, stdout=StringIO())
        self.assertEqual(f.Event.objects.count(), 2)

    def test_disabled_by_default(self):
        with override_settings(MD13_REHEARSAL=False):
            with self.assertRaises(PermissionDenied):
                self.bind()

    def test_independent_history_audit(self):
        check_guard()
        f.append(f.Event.objects.get(kind="opened"), "passed", scenario="T01", digest="f" * 64)
        with self.assertRaises(CommandError):
            check_history(f.Event.objects.order_by("pk").iterator())
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_rehearsalevent DISABLE TRIGGER md13_event_guard")
            with self.assertRaises(CommandError):
                check_guard()
            transaction.set_rollback(True)
