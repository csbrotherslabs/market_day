import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import Client, SimpleTestCase, TestCase

from .acceptance import HOST, login
from .access import operate
from .commercial import compare
from .dashboard import issue


class CommercialTests(SimpleTestCase):
    def test_comparison(self):
        self.assertEqual(compare(100, "100", 20), dict(
            orders=100, basket="100.00", gross="10000.00", transfers=20,
            collection="195.00", wallet="215.00", bank="355.00"))
        self.assertEqual(compare(100, "100", 100)["bank"], "995.00")
        self.assertEqual(compare(100, "100", 100)["wallet"], "295.00")

    def test_round_each_transaction(self):
        self.assertEqual(compare(3, "10", 1)["collection"], "0.60")

    def test_invalid_inputs(self):
        for args in [(True, "10", 1), (0, "10", 1), (1, "10", -1),
                     (1, 1.0, 1), (1, "1.001", 1), (1, "0", 1), (10001, "1", 1)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                compare(*args)

    def test_no_io_or_approval(self):
        out = StringIO()
        with patch("socket.socket.connect", side_effect=AssertionError):
            call_command("uat_review", stdout=out)
        data = json.loads(out.getvalue())
        self.assertTrue(data["mock_configuration"])
        self.assertEqual(data["release"], "blocked")
        self.assertFalse(data["live_authorized"] or data["spend_authorized"])
        self.assertIsNone(data["contribution_margin"])
        self.assertIsNone(data["all_in_cost"])
        self.assertEqual(len(data["reviews"]), 9)
        self.assertTrue(all(item["status"] == "pending" for item in data["reviews"]))
        self.assertEqual(data["release_gates"], ["Pillow", "target PostGIS"])

    def test_unsafe_profiles(self):
        for name, value in [
            ("MD14_UAT", False), ("MD12_SYNTHETIC", False),
            ("MD8_COMMUNICATION", SimpleNamespace(mode="mock", daily_attempt_limit=101)),
            ("MD9_PAYMENT", SimpleNamespace(mode="live")),
            ("MD7_MAPBOX_LIVE", True), ("MD7_MAPBOX_SERVER_TOKEN", "private-example"),
            ("MD11_LUMI_MODE", "live"), ("EMAIL_BACKEND", "smtp"),
        ]:
            with self.subTest(name=name), self.settings(**{name: value}):
                with self.assertRaises(CommandError) as error:
                    call_command("uat_review", stdout=StringIO())
                self.assertNotIn("private-example", str(error.exception))


class ReviewVisibility(TestCase):
    def test_operator_only(self):
        operate("open")
        buyer = Client(HTTP_HOST=HOST)
        login(buyer, operate("invite", "buyer-01", "buyer"))
        path = "/uat/founder/"
        self.assertNotContains(buyer.get(path), "Paystack")
        self.assertNotContains(buyer.get("/uat/session/"), "Paystack")
        founder = Client(HTTP_HOST=HOST)
        founder.post(path, {"action": "enter", "token": issue()})
        response = founder.get(path)
        self.assertContains(response, "Ghana provider review")
        self.assertContains(response, "GHS 215.00")
        self.assertContains(response, "Live use and spending blocked")
