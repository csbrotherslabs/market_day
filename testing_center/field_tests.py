"""Exercise field boundaries on a disposable UAT PostgreSQL database."""
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.test import Client, TestCase
from django.utils.timezone import now

from . import field
from .acceptance import HOST, JOIN, SESSION, login
from .access import operate
from .models import Campaign, Gate, Membership, Evidence, Round
from .workspace import assign

DNS = "field.example.test"
ORIGIN = "https://" + DNS


class FieldTests(TestCase):
    def setUp(self):
        operate("open")
        self.campaign = Campaign.objects.create(name="Current")
        self.window = str(uuid4())
        field.start(self.campaign.pk, DNS, self.window)
        self.key = field.invite("buyer-01", "buyer").split("#")[1]
        self.local = Client(HTTP_HOST=HOST)
        self.options = dict(
            FIELD_WINDOW=self.window, FIELD_HOST=DNS,
            ALLOWED_HOSTS=[DNS], ROOT_URLCONF="marketflow_project.field_urls",
            MIDDLEWARE=["testing_center.field.boundary", *settings.MIDDLEWARE],
            SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
            SESSION_COOKIE_NAME="__Host-md14field", CSRF_COOKIE_NAME="__Host-md14csrf",
        )
        self.remote = Client(HTTP_HOST=DNS, HTTP_ORIGIN=ORIGIN)

    def join(self):
        self.assertEqual(self.remote.post(JOIN, dict(
            ticket=self.key, alias="buyer-01", consent="yes"
        ), secure=True).status_code, 302)

    def test_listener(self):
        with self.settings(**self.options):
            c = self.remote
            self.assertEqual(c.get(JOIN).status_code, 404)
            self.assertEqual(c.get(JOIN, secure=True, HTTP_HOST="localhost").status_code, 404)
            self.assertEqual(c.post(JOIN, secure=True, HTTP_ORIGIN="null").status_code, 404)
            self.assertEqual(c.get(JOIN, secure=True, REMOTE_ADDR="192.0.2.1").status_code, 404)
            self.join()
            for path in ("/", "/admin/", "/uat/review/", "/uat/founder/",
                         "/uat/health/", "/media/test.png", "/accounts/register/"):
                self.assertEqual(c.get(path, secure=True).status_code, 404)
            self.assertIn("no-store", c.get(SESSION, secure=True)["Cache-Control"])
            self.assertTrue(c.cookies["__Host-md14field"]["secure"])

    def test_csrf(self):
        with self.settings(**self.options):
            c = Client(HTTP_HOST=DNS, HTTP_ORIGIN=ORIGIN, enforce_csrf_checks=True)
            self.assertEqual(c.get(JOIN, secure=True).status_code, 200)
            data = dict(ticket=self.key, alias="buyer-01", consent="yes")
            self.assertEqual(c.post(JOIN, data, secure=True).status_code, 403)
            data["csrfmiddlewaretoken"] = c.cookies["__Host-md14csrf"].value
            self.assertEqual(c.post(JOIN, data, secure=True).status_code, 302)

    def test_separate_audiences(self):
        self.assertEqual(login(self.local, self.key).status_code, 403)
        local_key = operate("invite", "buyer-02", "buyer")
        with self.settings(**self.options):
            data = dict(ticket=local_key, alias="buyer-02", consent="yes")
            self.assertEqual(self.remote.post(JOIN, data, secure=True).status_code, 403)
            self.join()
            cookie = self.remote.cookies["__Host-md14field"].value
        self.local.cookies[settings.SESSION_COOKIE_NAME] = cookie
        self.assertEqual(self.local.get(SESSION).status_code, 404)

    def test_window_expiry(self):
        with self.settings(**self.options):
            self.join()
            Gate.objects.update(field_until=now()-timedelta(seconds=1))
            self.assertEqual(self.remote.get(SESSION, secure=True).status_code, 404)
            with self.assertRaises(PermissionDenied):
                field.invite("buyer-02", "buyer")

    def test_stop_and_restart(self):
        unused = field.invite("buyer-02", "buyer").split("#")[1]
        with self.settings(**self.options):
            self.join()
            field.stop()
            self.assertTrue(Gate.objects.get().opened)
            self.assertEqual(self.remote.get(SESSION, secure=True).status_code, 404)
            new = str(uuid4())
            field.start(self.campaign.pk, DNS, new)
            with self.settings(FIELD_WINDOW=new):
                self.assertEqual(self.remote.get(SESSION, secure=True).status_code, 404)
                data = dict(ticket=unused, alias="buyer-02", consent="yes")
                self.assertEqual(Client(HTTP_HOST=DNS, HTTP_ORIGIN=ORIGIN).post(
                    JOIN, data, secure=True).status_code, 403)
            operate("stop")
            self.assertIsNone(Gate.objects.get().field_id)

    def test_scope_and_withdrawal(self):
        with self.settings(**self.options):
            self.join()
            member = Membership.objects.get(tester__alias="buyer-01")
            other = Campaign.objects.create(name="Private")
            runs = [assign(dict(code="T01", buyer=str(member.pk)), item)
                    for item in (self.campaign, other)]
            hidden = runs[1].results.create(assignment=runs[1].team.get(),
                position=0, revision=1, result="failed", note="private-note")
            image = Evidence.objects.create(observation=hidden, filename="hidden", size=1)
            c = self.remote
            self.assertNotContains(c.get(SESSION, secure=True), "private-note")
            self.assertEqual(c.get("/uat/work/?pulse=1", secure=True).json()["version"],
                             [[runs[0].pk, 1]])
            self.assertEqual(c.get(f"/uat/work/{runs[1].pk}/", secure=True).status_code, 404)
            self.assertEqual(c.get(f"/uat/evidence/{image.pk}/", secure=True).status_code, 404)
            url = f"/uat/work/{runs[0].pk}/"
            draft = dict(action="draft", note="synthetic", version=1)
            self.assertEqual(c.post(url, draft, secure=True).status_code, 200)
            self.assertEqual(c.post(url, draft, secure=True).status_code, 409)
            self.assertEqual(c.post("/uat/withdraw/", secure=True).status_code, 302)
            self.assertEqual(c.get(url, secure=True).status_code, 404)
            self.assertFalse(Membership.objects.get(pk=member.pk).tester.active)

    def test_roster_and_host(self):
        for value in ("*", "localhost", "127.0.0.1", "https://foo.test", "foo.test/path", "a.test:443"):
            self.assertFalse(field.valid_host(value))
        Round.objects.create(campaign=self.campaign, roster={}, build="a"*40)
        with self.assertRaises(PermissionDenied):
            field.invite("buyer-02", "buyer")
        self.assertFalse(Membership.objects.filter(tester__alias="buyer-02").exists())

    def test_founder_stop(self):
        from .dashboard import issue
        path = "/uat/founder/"
        self.local.post(path, {"action": "enter", "token": issue()})
        self.assertContains(self.local.get(path), "Stop field access")
        data = {"action": "field-stop", "window": "old"}
        self.assertEqual(self.local.post(path, data).status_code, 404)
        data["window"] = self.window
        self.assertEqual(self.local.post(path, data).status_code, 302)
        self.assertContains(self.local.get(path), "Field access closed")
        self.assertTrue(Gate.objects.get().opened)

    def test_field_denial_limit(self):
        with self.settings(**self.options):
            for _ in range(20):
                self.assertEqual(self.remote.post(JOIN, {}, secure=True).status_code, 403)
            data = dict(ticket=self.key, alias="buyer-01", consent="yes")
            self.assertEqual(self.remote.post(JOIN, data, secure=True).status_code, 403)

    def test_revocation_covers_evidence(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import struct
        from django.core.files.uploadedfile import SimpleUploadedFile
        with TemporaryDirectory() as folder, self.settings(
                MD14_EVIDENCE_ROOT=Path(folder), **self.options):
            self.join()
            member = Membership.objects.get(tester__alias="buyer-01")
            run = assign(dict(code="T01", buyer=str(member.pk)), self.campaign)
            response = self.remote.post(f"/uat/work/{run.pk}/", dict(
                version=1, action="failed", note="simulated", severity="P1",
                pixels=SimpleUploadedFile("test.rgb", struct.pack(">II", 1, 1)+b"abc"),
                reviewed="yes"), secure=True)
            self.assertEqual(response.status_code, 302)
            url = f"/uat/evidence/{Evidence.objects.get().pk}/"
            image = self.remote.get(url, secure=True)
            self.assertEqual(image.status_code, 200)
            self.assertTrue(b"".join(image.streaming_content).startswith(b"\x89PNG"))
            operate("revoke", "buyer-01")
            self.assertEqual(self.remote.get(url, secure=True).status_code, 404)
