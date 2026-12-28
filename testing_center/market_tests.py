from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from core_app import models as m

from . import dashboard, field, market, market_seed
from .acceptance import HOST, login
from .access import operate
from .models import Campaign, Membership, Round
from .workspace import SEATS, build


class MarketTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        operate("open")
        cls.campaign = Campaign.objects.create(name="Real service rehearsal")
        cls.clients = {}
        roster = {}
        for seat in SEATS:
            c = Client(HTTP_HOST=HOST)
            key = operate("invite", "f-" + seat, seat.split("-")[0])
            assert login(c, key, "f-" + seat).status_code == 302
            cls.clients[seat] = c
            roster[seat] = Membership.objects.get(tester__alias="f-" + seat).pk
        roster["driver"] = roster["driver-first"]
        Round.objects.create(campaign=cls.campaign, roster=roster, build=build())
        cls.trial = market_seed.prepare(cls.campaign.pk)

    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(
            self.settings(
                SETTINGS_MODULE=settings.SETTINGS_MODULE, MEDIA_ROOT=tmp, MD14_EVIDENCE_ROOT=Path(tmp)
            )
        )
        self.url = f"/uat/market/{self.trial.pk}/"
        self.item = market.offers(self.trial).first()

    def step(self, action="advance", **post):
        t = self.trial
        t.refresh_from_db()
        client = self.clients[market.FLOW[t.phase][0]]
        self.assertContains(client.get(self.url), market.FLOW[t.phase][2])
        response = client.post(self.url, dict(action=action, revision=t.revision, **post))
        self.assertEqual(response.status_code, 302, t.phase)
        t.refresh_from_db()

    def purchase(self):
        self.step()
        self.step("price", item=self.item.pk, price="18.00", stock="6")
        self.step()
        self.step("update", item=self.item.pk, qty="0.75")
        self.step()
        self.step()
        self.step(network="MTN")
        for _ in range(3):
            self.step()
        self.assertEqual(self.trial.phase, "choice")

    def test_delivery(self):
        self.purchase()
        for _ in range(4):
            self.step()
        self.step(verified="yes")
        self.step()
        self.step(seal=self.trial.data["seal"])
        self.step(verified="yes")
        self.step("dispute")
        for _ in range(7):
            self.step()
        self.assertEqual(self.trial.phase, "closed")
        self.assertEqual(self.trial.order.status, "DELIVERED")
        self.assertEqual(m.LedgerJournal.objects.count(), 3)

    def test_cancel(self):
        self.purchase()
        self.step("cancel")
        for _ in range(5):
            self.step()
        self.assertEqual(self.trial.phase, "closed")
        self.assertEqual(self.trial.order.status, "CANCELLED")

    def test_short(self):
        self.purchase()
        for _ in range(3):
            self.step()
        self.step("short")
        self.step()
        self.step("decline")
        self.assertEqual(self.trial.phase, "held")

    def test_scope_and_revision(self):
        buyer = self.clients["buyer"]
        self.assertContains(buyer.get("/uat/session/"), self.url)
        data = {"action": "advance", "revision": 1}
        self.assertEqual(self.clients["seller"].post(self.url, data).status_code, 403)
        outsider = Client(HTTP_HOST=HOST)
        key = operate("invite", "outside", "buyer")
        login(outsider, key, "outside")
        self.assertEqual(outsider.get(self.url).status_code, 404)
        self.step()
        self.assertEqual(buyer.post(self.url, data).status_code, 409)
        self.step()
        self.assertEqual(
            buyer.post(self.url, {"action": "update", "revision": 3, "item": 0, "qty": "1"}).status_code,
            400,
        )
        self.step("update", item=self.item.pk, qty="1")
        self.step("remove", item=self.item.pk)
        self.assertFalse(market.basket(self.trial)[1].items)
        operate("suspend", "f-buyer")
        self.assertEqual(buyer.get(self.url).status_code, 404)

    def test_evidence_and_stop(self):
        buyer = self.clients["buyer"]
        upload = SimpleUploadedFile("review.rgb", bytes.fromhex("0000000100000001ffffff"))
        self.assertEqual(
            buyer.post(
                self.url,
                {
                    "action": "feedback",
                    "note": "Check label",
                    "revision": 1,
                    "reviewed": "yes",
                    "pixels": upload,
                },
            ).status_code,
            302,
        )
        path = f"/uat/evidence/{self.trial.events.get().image.pk}/"
        self.assertEqual(self.clients["seller"].get(path).status_code, 404)
        self.assertEqual(buyer.get(path).status_code, 200)
        founder = Client(HTTP_HOST=HOST)
        founder.post("/uat/founder/", {"action": "enter", "token": dashboard.issue()})
        self.assertContains(founder.get("/uat/review/", {"c": self.campaign.pk}), "Check label")
        self.assertEqual(founder.get(path).status_code, 200)
        self.assertEqual(
            founder.post(
                "/uat/review/",
                {
                    "campaign": self.campaign.pk,
                    "action": "purge",
                    "image": self.trial.events.get().image.pk,
                },
            ).status_code,
            302,
        )
        self.assertEqual(buyer.get(path).status_code, 404)
        self.assertEqual(
            buyer.post(
                self.url, {"action": "critical", "note": "Exercise stop", "revision": 2}
            ).status_code,
            302,
        )
        self.assertEqual(self.clients["seller"].get(self.url).status_code, 404)

    def test_backup_driver(self):
        self.purchase()
        for _ in range(4):
            self.step()
        self.step(verified="yes")
        self.step()
        self.step("unavailable")
        first = self.clients["driver-first"]
        self.assertEqual(
            first.post(
                self.url,
                {"action": "advance", "revision": self.trial.revision, "seal": self.trial.data["seal"]},
            ).status_code,
            403,
        )
        self.step(seal=self.trial.data["seal"])
        self.step(verified="yes")
        self.assertEqual(self.trial.order.status, "DELIVERED")
        self.assertEqual(
            self.trial.order.deliveryassignment.driver_id, self.trial.actors["driver-second"][0]
        )

    def test_field_scope(self):
        window = str(uuid4())
        host = "field.example.test"
        field.start(self.campaign.pk, host, window)
        token = field.invite("f-buyer", "buyer").split("#")[1]
        client = Client(HTTP_HOST=host, HTTP_ORIGIN="https://" + host)
        with self.settings(
            FIELD_WINDOW=window,
            FIELD_HOST=host,
            ALLOWED_HOSTS=[host],
            ROOT_URLCONF="marketflow_project.field_urls",
            MIDDLEWARE=["testing_center.field.boundary", *settings.MIDDLEWARE],
        ):
            self.assertEqual(
                client.post(
                    "/uat/join/", {"alias": "f-buyer", "ticket": token, "consent": "yes"}, secure=True
                ).status_code,
                302,
            )
            self.assertContains(client.get(self.url, secure=True), "Register")
            self.assertEqual(client.get("/uat/review/", secure=True).status_code, 404)
            field.stop()
            self.assertEqual(client.get(self.url, secure=True).status_code, 404)

    def test_mock_and_build_required(self):
        with self.settings(MD12_SYNTHETIC=False):
            self.assertEqual(self.clients["buyer"].get(self.url).status_code, 403)
        with self.assertRaises(PermissionDenied):
            market_seed.prepare(self.campaign.pk)
        Round.objects.filter(campaign=self.campaign).update(build="0" * 40)
        self.assertEqual(self.clients["buyer"].get(self.url).status_code, 403)

    def test_parallel_feedback_and_stale_report(self):
        comment = {"action": "feedback", "revision": 1, "note": "Waiting at stall"}
        seller = self.clients["seller"]
        self.assertEqual(seller.post(self.url, comment).status_code, 302)
        self.assertEqual(seller.post(self.url, comment).status_code, 409)
        self.assertEqual(
            self.clients["buyer"].post(self.url, {"action": "advance", "revision": 1}).status_code, 302
        )
        self.assertEqual(
            seller.post(self.url, {"action": "critical", "revision": 1, "note": "Stop now"}).status_code,
            302,
        )
        self.assertEqual(seller.get(self.url).status_code, 404)

    def test_refresh_and_suspended_approver(self):
        self.purchase()
        self.step("cancel")
        old = self.trial.actors["finance-maker"][0]
        market_seed.finance(self.campaign.pk)
        self.assertFalse(m.User.objects.get(pk=old).is_active)
        self.step()
        with self.assertRaises(PermissionDenied):
            market_seed.finance(self.campaign.pk)
        operate("suspend", "f-finance-maker")
        response = self.clients["finance-checker"].post(
            self.url, {"action": "advance", "revision": self.trial.revision}
        )
        self.assertEqual(response.status_code, 403)
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.phase, "refund_check")

    def test_readiness_is_private_and_cannot_authorize(self):
        import json
        from io import StringIO

        from django.core.management import CommandError, call_command

        from .models import Gate

        def inspect():
            output = StringIO()
            call_command("uat_readiness", str(self.campaign.pk), stdout=output)
            self.assertNotIn("f-buyer", output.getvalue())
            self.assertNotIn(self.trial.actors["qa"][1], output.getvalue())
            return json.loads(output.getvalue())

        gate = Gate.objects.values().get()
        status = inspect()
        self.assertEqual(status["active_seats"], 10)
        self.assertEqual(status["visible_catalog_count"], 6)
        self.assertEqual(len(status["guided_pending_on_candidate"]), 15)
        self.assertEqual(status["approved_valid_images"], 0)
        self.assertFalse(status["external_admission_authorized"])
        self.assertEqual(status["release"], "blocked")
        self.assertEqual(Gate.objects.values().get(), gate)
        operate("suspend", "f-seller")
        Round.objects.filter(campaign=self.campaign).update(build="0" * 40)
        status = inspect()
        self.assertEqual(status["active_seats"], 9)
        self.assertFalse(status["same_build"])
        with (
            self.settings(SETTINGS_MODULE=settings.SETTINGS_MODULE, MD12_SYNTHETIC=False),
            self.assertRaises(CommandError),
        ):
            inspect()
