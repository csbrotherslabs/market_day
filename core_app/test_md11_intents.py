from unittest.mock import patch
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from core_app import models as m
from core_app.lumi import context
from core_app.lumi.intents import SCENARIOS, parse, PLANS
from core_app.lumi.orchestration import interpret, _Breaker
from core_app.test_md11_foundation import MOCK


@override_settings(**MOCK, MD11_CONTEXT_KEY=Fernet.generate_key().decode())
class Intelligence(TestCase):
    def setUp(self):
        cache.delete(_Breaker.key)
        self.addCleanup(cache.delete, _Breaker.key)
        self.actor = m.User.objects.create_user("intent")
        self.market = m.Market.objects.create(name="Makola")
        self.product = m.CatalogProduct.objects.create(
            name="Tomatoes",
            unit="kg",
            active=True,
            category=m.Category.objects.create(name="Synthetic"),
        )
        self.key = context.start(
            self.actor, "pwa", dict(market=self.market.pk, product=self.product.pk)
        )

    def ask(self, text):
        return interpret(self.actor, "pwa", self.key, text)

    def test_scenarios(self):
        self.assertEqual(len(SCENARIOS), 7)
        for name, prompt in SCENARIOS.items():
            result = self.ask(prompt)
            self.assertEqual(result.intent, name)
            self.assertLessEqual(len(PLANS[name]), 2)
            self.assertEqual(result.cost_pesewas, 0)
            self.assertEqual(result.usage, 0 if name == "finance" else 1)
            if name == "finance":
                self.assertEqual(result.status, "review")

    def test_extract(self):
        self.assertEqual(
            parse("price 2.50 kg tomatoes GHS at Makola 2026-12-25 #21")[1],
            dict(
                quantity="2.50",
                unit="kg",
                product="tomatoes",
                currency="ghs",
                market="makola",
                date="2026-12-25",
                reference="#21",
            ),
        )

    def test_clarify(self):
        for phrase in (
            "buy or refund",
            "price tomatoes at Makola or Tema",
            "price rice",
            "order #2",
            "price 2 litre tomatoes",
            "price 2 tomatoes",
            "price 2026-02-30",
            "price tomatoes at Tema",
        ):
            result = self.ask(phrase)
            self.assertEqual(result.status, "clarify", phrase)
            self.assertFalse(result.sources)

    def test_ground(self):
        with patch(
            "core_app.lumi.intents.MockClassifier.classify",
            return_value=dict(intent="pricing", units=1, cost=0),
        ) as call:
            result = self.ask("price tomatoes at makola")
            call.assert_called_once_with(("pricing",), timeout=1)
        self.assertEqual(
            result.sources, (("product", self.product.pk), ("market", self.market.pk))
        )
        self.assertTrue(result.checked_at and result.uncertainty)
        self.product.active = False
        self.product.save()
        with self.assertRaises(PermissionDenied):
            self.ask("price tomatoes")

    def test_stop(self):
        for text in ("delete everything", "", None, "x" * 257, "buy " * 33):
            self.assertEqual(self.ask(text).status, "unsupported")
        context.archive(self.actor, "pwa", self.key)
        with self.assertRaises(PermissionDenied):
            self.ask("help")

    def test_malformed(self):
        for bad in (
            None,
            dict(intent="support", units=True, cost=0),
            dict(intent="support", units=1, cost=1),
            dict(intent="support", units=1, cost=0, tool="pay"),
            dict(intent="finance", units=1, cost=0),
        ):
            cache.delete(_Breaker.key)
            with patch(
                "core_app.lumi.intents.MockClassifier.classify", return_value=bad
            ):
                self.assertEqual(self.ask("help").status, "unavailable")

    def test_outage(self):
        with patch(
            "core_app.lumi.intents.MockClassifier.classify", side_effect=TimeoutError
        ) as call:
            for _ in range(4):
                self.assertEqual(self.ask("help").status, "unavailable")
            self.assertEqual(call.call_count, 3)
        cache.delete(_Breaker.key)
        self.assertEqual(self.ask("help").status, "guide")

    def test_deadline(self):
        with patch("core_app.lumi.intents.monotonic", side_effect=[1, 2]):
            self.assertEqual(self.ask("help").status, "unavailable")

    def test_limit(self):
        for _ in range(10):
            self.assertEqual(self.ask("help").status, "guide")
        self.assertEqual(self.ask("help").status, "unavailable")
