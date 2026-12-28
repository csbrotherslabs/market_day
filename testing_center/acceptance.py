"""Targeted Django tests. Run on a disposable test database only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client, SimpleTestCase, TestCase
from django.utils.timezone import now

from .access import current, operate
from .models import Event, Gate, Membership, Ticket

HOST = "127.0.0.1:8014"
JOIN = "/uat/join/"
SESSION = "/uat/session/"


def login(client, key, alias="buyer-01"):
    return client.post(JOIN, {"alias": alias, "ticket": key, "consent": "yes"})


class AccessTests(TestCase):
    def setUp(self):
        self.start_id = Event.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
        self.client = Client(HTTP_HOST=HOST)
        operate("open")
        self.key = operate("invite", "buyer-01", "buyer")
        self.tickets = Ticket.objects.filter(member__tester__alias="buyer-01")

    def test_onboard_once(self):
        self.assertEqual(login(self.client, self.key).status_code, 302)
        page = self.client.get(SESSION)
        self.assertContains(page, "Buyer")
        self.assertIn("no-store", page["Cache-Control"])
        self.assertNotContains(page, self.key)
        self.assertEqual(login(self.client, self.key).status_code, 403)
        self.assertEqual(Membership.objects.filter(tester__alias="buyer-01", joined__isnull=False).count(), 1)
        self.assertFalse(get_user_model().objects.exists())
        self.assertNotIn(self.key, str(list(Event.objects.values())))
        self.assertNotEqual(self.tickets.latest("pk").digest, self.key)

    def test_expired(self):
        self.tickets.update(expires=now()-timedelta(seconds=1))
        self.assertEqual(login(self.client, self.key).status_code, 403)

    def test_reissue_revoke(self):
        new = operate("invite", "buyer-01", "buyer")
        self.assertEqual(login(self.client, self.key).status_code, 403)
        operate("revoke", "buyer-01")
        self.assertEqual(login(self.client, new).status_code, 403)

    def test_wrong_alias_and_consent(self):
        self.assertEqual(login(self.client, self.key, "seller-01").status_code, 403)
        self.assertEqual(self.client.post(JOIN, {"ticket": self.key, "alias": "buyer-01"}).status_code, 403)
        self.assertIsNone(self.tickets.latest("pk").used)

    def test_csrf_and_source(self):
        client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
        self.assertEqual(login(client, self.key).status_code, 403)
        self.assertEqual(client.get(JOIN, REMOTE_ADDR="192.0.2.1").status_code, 404)
        self.assertEqual(client.get(JOIN, HTTP_X_FORWARDED_FOR="127.0.0.1").status_code, 404)
        self.assertEqual(client.get(JOIN, HTTP_HOST="localhost").status_code, 404)
        self.assertEqual(client.get(JOIN).status_code, 200)

    def test_origin_and_csrf(self):
        client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
        response = client.get(JOIN)
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        fields = {"alias": "buyer-01", "ticket": self.key, "consent": "yes",
                  "csrfmiddlewaretoken": client.cookies["md14_csrf"].value}
        self.assertEqual(client.post(JOIN, fields, HTTP_ORIGIN="null").status_code, 403)
        self.assertEqual(client.post(JOIN, fields, HTTP_ORIGIN="http://" + HOST).status_code, 302)
        self.assertLessEqual(client.session.get_expiry_age(), 3600)

    def test_suspend_reactivate(self):
        login(self.client, self.key)
        operate("suspend", "buyer-01")
        with self.assertRaises(PermissionDenied):
            operate("invite", "buyer-01", "buyer")
        operate("reactivate", "buyer-01")
        self.assertEqual(self.client.get(SESSION).status_code, 404)
        key = operate("invite", "buyer-01", "buyer")
        self.assertEqual(login(self.client, key).status_code, 302)
        self.assertEqual(Event.objects.filter(action="login", pk__gt=self.start_id).count(), 1)

    def test_role_scope(self):
        login(self.client, self.key)
        request = self.client.get(SESSION).wsgi_request
        self.assertIsNone(current(request, "seller"))
        self.assertIsNotNone(current(request, "buyer"))
        with self.assertRaises(PermissionDenied):
            operate("assign", "buyer-01", "admin")
        operate("assign", "buyer-01", "qa")
        self.assertEqual(self.client.get(SESSION).status_code, 404)
        self.assertEqual(Membership.objects.get(tester__alias="buyer-01").role, "qa")

    def test_stop_and_reopen(self):
        login(self.client, self.key)
        key = operate("invite", "seller-01", "seller")
        operate("stop")
        self.assertEqual(self.client.get(JOIN).status_code, 404)
        self.assertEqual(self.client.get(SESSION).status_code, 404)
        operate("open")
        self.assertEqual(self.client.get(SESSION).status_code, 404)
        self.assertEqual(login(self.client, key, "seller-01").status_code, 403)

    def test_logout(self):
        login(self.client, self.key)
        self.assertEqual(self.client.get("/uat/leave/").status_code, 405)
        self.client.post("/uat/leave/")
        self.assertEqual(self.client.get(SESSION).status_code, 404)
        self.assertTrue(Event.objects.filter(action="logout").exists())

    def test_history(self):
        for sql in ("UPDATE testing_center_event SET action='change'",
                    "DELETE FROM testing_center_event", "TRUNCATE testing_center_event"):
            with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql)
        self.assertEqual(list(Event.objects.filter(pk__gt=self.start_id).order_by("pk").values_list("action", flat=True)), ["open", "invite"])


class ConcurrentTest(SimpleTestCase):
    # Committed rows for two independent connections. Never flush immutable history.
    databases = {"default"}

    def test_one_winner(self):
        self.assertTrue(connection.settings_dict["NAME"].startswith("test_"))
        self.assertFalse(Gate.objects.get().opened)
        operate("open")
        key = operate("invite", "race-01", "buyer")
        barrier = Barrier(2)

        def submit(_):
            try:
                barrier.wait(timeout=10)
                return login(Client(HTTP_HOST=HOST), key, "race-01").status_code
            finally:
                connections.close_all()

        try:
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(sorted(pool.map(submit, range(2))), [302, 403])
        finally:
            operate("stop")


class FounderTests(TestCase):
    url = "/uat/founder/"

    def setUp(self):
        from .dashboard import issue
        self.client = Client(HTTP_HOST=HOST)
        self.token = issue()

    def enter(self):
        self.assertEqual(self.client.post(self.url, {"action": "enter", "token": self.token}).status_code, 302)

    def test_private(self):
        self.assertNotContains(self.client.get(self.url), "Recent activity")
        self.enter()
        self.assertContains(self.client.get(self.url), "Recent activity")
        self.assertEqual(Client(HTTP_HOST=HOST).post(self.url, {"action": "enter", "token": self.token}).status_code, 404)
        self.client.post(self.url, {"action": "logout"})
        self.assertNotContains(self.client.get(self.url), "Recent activity")

    def test_control(self):
        self.enter()
        operate("open")
        operate("invite", "buyer-01", "buyer")
        self.assertContains(self.client.get(self.url), "buyer-01")
        data = {"alias": "buyer-01", "action": "suspend", "version": "2"}
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertEqual(self.client.post(self.url, data).status_code, 404)
        self.assertFalse(Membership.objects.get(tester__alias="buyer-01").tester.active)
        self.client.post(self.url, {"action": "stop"})
        self.assertFalse(Gate.objects.get().opened)
        self.assertNotContains(self.client.get(self.url), "Recent activity")

    def test_buyer_excluded(self):
        operate("open")
        login(self.client, operate("invite", "buyer-01", "buyer"))
        self.assertNotContains(self.client.get(self.url), "Recent activity")
        self.assertEqual(self.client.post(self.url, {"action": "stop"}).status_code, 404)
        self.assertTrue(Gate.objects.get().opened)
