import struct
import tempfile
from io import BytesIO
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from openpyxl import load_workbook

from .acceptance import HOST, login
from .access import operate
from .dashboard import issue
from .models import Campaign, Defect, Evidence, Membership, Observation, Run
from .scenarios import SCRIPTS

REVIEW = "/uat/review/"
WORK = "/uat/work/"


class BatchTests(TestCase):
    def setUp(self):
        operate("open")
        self.founder = Client(HTTP_HOST=HOST)
        self.founder.post("/uat/founder/", {"action": "enter", "token": issue()})
        self.assertEqual(
            self.founder.post(
                REVIEW, {"action": "create", "name": "December rehearsal"}
            ).status_code,
            302,
        )
        self.campaign = Campaign.objects.get(name="December rehearsal")
        self.clients = {}
        self.members = {}
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(self.settings(MD14_EVIDENCE_ROOT=Path(self.temp.name)))

    def actor(self, seat):
        if seat not in self.clients:
            self.clients[seat] = Client(HTTP_HOST=HOST)
            alias = "uat-" + seat
            key = operate("invite", alias, seat.split("-")[0])
            self.assertEqual(login(self.clients[seat], key, alias).status_code, 302)
            self.members[seat] = Membership.objects.get(tester__alias=alias).pk
        return self.clients[seat]

    def assign(self, code):
        for seat in SCRIPTS[code].seats:
            self.actor(seat)
        self.assertEqual(
            self.founder.post(
                REVIEW,
                dict(
                    self.members, action="assign", code=code, campaign=self.campaign.pk
                ),
            ).status_code,
            302,
        )
        self.run = Run.objects.latest("pk")
        self.url = f"{WORK}{self.run.pk}/"

    def submit(self, action, **values):
        c = self.actor(self.run.step.seat)
        result = c.post(
            self.url, dict({"action": action, "version": self.run.version}, **values)
        )
        self.run.refresh_from_db()
        return result

    def decide(self, action, **values):
        issue = Defect.objects.get(run=self.run)
        response = self.founder.post(
            REVIEW,
            dict(
                action=action,
                campaign=self.campaign.pk,
                version=self.run.version,
                issue=issue.pk,
                comment="Checked",
                **values,
            ),
        )
        self.run.refresh_from_db()
        return response

    def test_journeys(self):
        self.assertEqual(len(SCRIPTS), 15)
        for code, script in SCRIPTS.items():
            with self.subTest(code=code):
                self.assign(code)
                for position, step in enumerate(script.steps):
                    self.assertEqual(self.run.position, position)
                    self.assertContains(
                        self.clients[step.seat].get(self.url),
                        step.instruction,
                        html=False,
                    )
                    self.assertEqual(
                        self.submit(
                            "exercise",
                            pin=self.run.simulation.get("pin", ""),
                            choice="Decline",
                        ).status_code,
                        302,
                    )
                    self.assertTrue(self.run.simulation.get("response"))
                    self.assertEqual(self.submit("passed", rating="4").status_code, 302)
                self.assertEqual(self.run.state, "completed")
                self.assertEqual(self.run.results.count(), 7)
        self.assertEqual(
            Observation.objects.filter(run__campaign=self.campaign).count(), 105
        )
        self.assertContains(self.founder.get(REVIEW), "December rehearsal")
        self.assertEqual(
            self.founder.post(
                REVIEW, dict(action="archive", campaign=self.campaign.pk)
            ).status_code,
            302,
        )
        self.assertEqual(self.clients["buyer"].get(self.url).status_code, 404)

    def test_permissions_and_queue(self):
        self.assign("T08")
        buyer = self.actor("buyer")
        self.assertEqual(buyer.get(REVIEW).status_code, 404)
        self.assertEqual(
            buyer.post(self.url, {"action": "exercise", "version": 1}).status_code, 403
        )
        self.assertEqual(self.actor("support").get(self.url).status_code, 404)
        self.assertContains(self.actor("seller").get("/uat/session/"), "Resume test")
        self.assertEqual(self.submit("passed").status_code, 403)
        self.assertEqual(self.submit("draft", note="Saved").status_code, 200)
        self.assertContains(self.actor("seller").get(self.url), "Saved")
        self.assertEqual(self.submit("exercise", version=1).status_code, 409)
        self.submit("exercise")
        self.submit("passed")
        self.assertContains(self.actor("errand").get("/uat/session/"), "Resume test")
        self.assertNotContains(self.actor("errand").get(self.url), "Saved")
        operate("suspend", "uat-errand")
        self.assertEqual(self.actor("errand").get(self.url).status_code, 404)
        operate("stop")
        self.assertEqual(buyer.get(WORK).status_code, 404)
        self.assertEqual(self.founder.get(REVIEW).status_code, 404)

    def test_private_inbox(self):
        self.assign("T01")
        for i in range(3):
            self.submit("exercise")
            self.submit("passed")
        pin = self.run.simulation["pin"]
        self.assertContains(self.actor("buyer").get(self.url), pin)
        self.assertEqual(self.actor("seller").get(self.url).status_code, 404)
        self.submit("exercise", pin="wrong")
        self.assertEqual(self.submit("passed").status_code, 403)
        self.submit("exercise", pin=pin)
        self.assertNotIn("pin", self.run.simulation)

    def test_issue_review_and_retest(self):
        self.assign("T04")
        self.assertEqual(self.submit("failed", note="").status_code, 403)
        self.assertEqual(
            self.submit("blocked", severity="P1", note="=1+2").status_code, 302
        )
        self.assertEqual(self.run.state, "held")
        self.assertEqual(self.decide("close").status_code, 403)
        self.assertEqual(
            self.decide("triage", owner="developer", severity="P1").status_code, 302
        )
        self.decide("retest")
        self.submit("failed", note="Still not fixed")
        self.assertEqual(self.run.defects.get().state, "reopened")
        self.decide("triage", owner="developer", severity="P2")
        self.decide("retest")
        self.submit("exercise")
        self.submit("passed")
        self.assertEqual(self.run.state, "held")
        self.assertContains(self.founder.get(REVIEW), "Accept retest")
        self.decide("close")
        self.assertEqual(self.run.position, 1)
        self.assertEqual(self.run.results.count(), 3)
        response = self.founder.get(REVIEW + "?xlsx=1")
        book = load_workbook(BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(book["Results"]["J2"].data_type, "s")

    def test_evidence(self):
        self.assign("T08")
        payload = struct.pack(">II", 1, 1) + bytes([120, 30, 60])

        def upload(data):
            return SimpleUploadedFile("plane.rgb", data)

        self.assertEqual(
            self.submit(
                "failed", note="invalid", severity="P0", pixels=upload(b"x")
            ).status_code,
            403,
        )
        self.assertEqual(
            self.submit(
                "failed",
                note="invalid",
                severity="P0",
                pixels=upload(payload),
                reviewed="no",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.submit(
                "failed",
                note="test",
                severity="P1",
                reviewed="yes",
                pixels=upload(payload),
            ).status_code,
            302,
        )
        item = Evidence.objects.get(observation__run=self.run)
        url = f"/uat/evidence/{item.pk}/"
        self.assertEqual(self.actor("buyer").get(url).status_code, 404)
        self.assertEqual(self.actor("seller").get(url).status_code, 200)
        self.assertTrue(
            b"".join(self.founder.get(url).streaming_content).startswith(b"\x89PNG")
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.founder.post(
                REVIEW, dict(action="purge", image=item.pk, campaign=self.campaign.pk)
            )
        self.assertEqual(self.founder.get(url).status_code, 404)
        self.assertFalse(list(Path(self.temp.name).iterdir()))

    def test_distinct_finance_reviewers(self):
        self.actor("finance-maker")
        pk = self.members["finance-maker"]
        response = self.founder.post(
            REVIEW,
            {
                "action": "assign",
                "campaign": self.campaign.pk,
                "code": "T13",
                "finance-maker": pk,
                "finance-checker": pk,
                "finance-reviewer": pk,
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.campaign.runs.exists())

    def test_stale_submission_and_role_revocation(self):
        self.assign("T04")
        self.submit("exercise")
        revision = self.run.version
        self.submit("passed")
        self.assertEqual(self.submit("passed", version=revision).status_code, 409)
        self.assertEqual(self.run.results.count(), 1)
        operate("assign", "uat-buyer", "qa")
        self.assertEqual(self.actor("buyer").get(self.url).status_code, 404)

    def test_challenge_retest(self):
        self.assign("T01")
        for i in range(3):
            self.submit("exercise")
            self.submit("passed")
        self.submit("exercise", pin=self.run.simulation["pin"])
        self.submit("failed", note="Wrong profile", severity="P1")
        self.decide("triage", owner="operator", severity="P1")
        self.decide("retest")
        self.assertIn("pin", self.run.simulation)
        self.submit("exercise", pin=self.run.simulation["pin"])
        self.submit("passed")
        self.decide("close")
        self.assertEqual(self.run.position, 4)

    def roster(self):
        from .workspace import SEATS

        for seat in SEATS:
            self.actor(seat)
        return dict(self.members, action="launch", campaign=self.campaign.pk)

    def review_round(self, verdict="accept", reason="Reviewed steps"):
        return self.founder.post(REVIEW, dict(
            action="decision", campaign=self.campaign.pk, run=self.run.pk,
            version=self.run.version, verdict=verdict, reason=reason,
        ))

    def finish_current(self):
        self.run = self.campaign.runs.latest("pk")
        self.url = f"{WORK}{self.run.pk}/"
        for step in self.run.script.steps:
            self.assertEqual(self.submit(
                "exercise", pin=self.run.simulation.get("pin", ""), choice="Decline"
            ).status_code, 302)
            self.assertEqual(self.submit("passed", rating="4").status_code, 302)

    def test_controlled_round(self):
        roster = self.roster()
        self.clients["driver"] = self.clients["driver-first"]
        self.assertContains(self.founder.get(REVIEW), "Start T01")
        self.assertEqual(self.founder.post(REVIEW, roster).status_code, 302)
        self.assertEqual(self.founder.post(REVIEW, roster).status_code, 403)
        for index, code in enumerate(SCRIPTS, 1):
            self.assertEqual(self.campaign.runs.count(), index)
            self.finish_current()
            self.assertEqual(self.run.code, code)
            self.assertContains(self.founder.get(REVIEW), f"Accept {code}")
            self.assertEqual(self.review_round(reason="").status_code, 403)
            self.assertEqual(self.review_round().status_code, 302)
            self.assertEqual(self.review_round().status_code, 403)
        self.assertContains(self.founder.get(REVIEW), "15 of 15 accepted")
        export = self.founder.get(REVIEW + "?xlsx=1")
        book = load_workbook(BytesIO(b"".join(export.streaming_content)))
        self.assertEqual(book["Founder decisions"].max_row, 16)

    def test_round_guards(self):
        from unittest.mock import patch

        roster = self.roster()
        self.assertEqual(self.clients["buyer"].post(REVIEW, roster).status_code, 404)
        for role in ("finance-checker", "driver-second", "buyer"):
            bad = dict(roster)
            bad[role] = roster.get(role.split("-")[0] + "-first", roster["finance-maker"])
            self.assertIn(self.founder.post(REVIEW, bad).status_code, (403, 404))
        self.assertFalse(Run.objects.exists())
        self.assertEqual(self.founder.post(REVIEW, roster).status_code, 302)
        self.run = Run.objects.get()
        self.assertEqual(self.review_round().status_code, 403)
        self.assertEqual(self.founder.post(REVIEW, dict(roster, action="assign", code="T01")).status_code, 403)
        self.finish_current()
        with patch("testing_center.workspace.build", return_value="a" * 40):
            self.assertEqual(self.review_round().status_code, 403)
        operate("suspend", "uat-buyer")
        self.assertEqual(self.review_round().status_code, 404)
        self.assertEqual(self.review_round("hold").status_code, 302)
        self.assertEqual(self.review_round().status_code, 403)
        self.assertEqual(Run.objects.count(), 1)
        self.assertEqual(self.founder.post(REVIEW, dict(roster, action="archive")).status_code, 403)

    def test_decision_integrity(self):
        from django.db import DatabaseError, transaction
        from .models import FounderDecision

        self.assertEqual(self.founder.post(REVIEW, self.roster()).status_code, 302)
        self.finish_current()
        self.run.version -= 1
        self.assertEqual(self.review_round().status_code, 403)
        self.run.refresh_from_db()
        self.assertEqual(self.review_round("hold").status_code, 302)
        with self.assertRaises(DatabaseError), transaction.atomic():
            FounderDecision.objects.update(verdict="accept")
        with self.assertRaises(DatabaseError), transaction.atomic():
            FounderDecision.objects.all().delete()
        self.assertEqual(FounderDecision.objects.get().verdict, "hold")
