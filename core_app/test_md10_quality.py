from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import TestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone
from core_app import test_md10_collection as fixtures
from core_app.models import (
    PriceObservation,
    QualityDecision,
    QuoteCorrection,
    PriceReview,
    Product,
    OfferPriceEvent,
    OperationalCapability,
    AuditEvent,
)
from core_app.intelligence.collection import sample_offers
from core_app.intelligence.quality import screen, monitor
from core_app.intelligence.observations import correct
from core_app.intelligence.verification import review


@override_settings(DJANGO_ENV="test", STAFF_MFA_KEY="")
class QualityTests(TestCase):
    staff = fixtures.CollectionTests.staff
    seller_for = fixtures.CollectionTests.seller_for
    allocate = fixtures.CollectionTests.allocate
    send = fixtures.CollectionTests.send
    login = fixtures.CollectionTests.login

    def setUp(self):
        fixtures.CollectionTests.setUp(self)
        self.queue = reverse("price_verification", args=[self.mid])
        self.fix = reverse("price_corrections", args=[self.mid])
        self.summary = reverse("price_monitor", args=[self.mid])

    def decide(self, row, outcome="verified", reason=None):
        return review(self.verifier, self.mid, row.pk, outcome, reason=reason)

    def another(self, n, total="5.50"):
        self.seller = self.seller_for(n)
        self.task = self.allocate()
        return self.send(total=total).observation

    def test_low_sample(self):
        row = self.send().observation
        decision = self.decide(row).quality
        self.assertEqual((decision.finding, decision.peer_count), ("limited", 0))
        self.assertEqual(decision.reason, "confirmed")
        self.assertEqual(monitor(self.admin, self.mid).get()["confirmed"], 1)
        with self.assertRaises(ValueError):
            self.decide(row)

    def test_structural(self):
        row = self.send().observation
        self.catalog.active = False
        self.catalog.save()
        self.assertEqual(screen(row).code, "structure")
        with self.assertRaises(ValueError):
            self.decide(row)
        self.assertFalse(PriceReview.objects.exists())

    def test_age(self):
        row = self.send().observation
        with patch(
            "core_app.intelligence.quality.timezone.now",
            return_value=timezone.now() + timedelta(hours=25),
        ):
            self.assertEqual(screen(row).code, "stale")
            with self.assertRaises(ValueError):
                self.decide(row)

    def test_zero_deviation_anomaly(self):
        self.decide(self.send().observation)
        for n in range(1, 5):
            self.decide(self.another(n))
        row = self.another(5, "75")
        self.assertEqual(screen(row).code, "anomaly")
        with self.assertRaises(ValueError):
            self.decide(row)
        self.assertEqual(self.decide(row, "outlier").quality.peer_count, 5)
        self.assertEqual(monitor(self.admin, self.mid).get()["held"], 1)
        self.assertEqual(screen(self.another(6, "5.60")).code, "clear")

    def test_burst(self):
        row = self.send().observation
        for n in range(1, 6):
            self.another(n)
        self.assertEqual(screen(row).code, "burst")
        with self.assertRaises(ValueError):
            self.decide(row)

    def test_duplicate_offer(self):
        fixtures.CollectionTests.test_offers(self)
        self.decide(PriceObservation.objects.get())
        product = Product.objects.get()
        product.pk = None
        product.save()
        from uuid import uuid4

        event = OfferPriceEvent.objects.get()
        event.pk = None
        event.product = product
        event.correlation_id = uuid4()
        event.save()
        self.assertEqual(sample_offers(self.collector, self.mid), 1)
        row = PriceObservation.objects.get(event=event)
        self.assertEqual(screen(row).code, "duplicate")
        with self.assertRaises(ValueError):
            self.decide(row)

    def test_obsolete_offer(self):
        fixtures.CollectionTests.test_offers(self)
        Product.objects.update(active=False)
        row = PriceObservation.objects.get()
        self.assertEqual(screen(row).code, "inconsistent")
        with self.assertRaises(ValueError):
            self.decide(row)

    def test_assigner_conflict(self):
        row = self.send().observation
        OperationalCapability.objects.filter(grant__user=self.admin).update(
            code="PRICE_VERIFY"
        )
        with self.assertRaises(PermissionDenied):
            review(self.admin, self.mid, row.pk, "verified")

    def test_correction(self):
        row = self.send().observation
        self.decide(row, "rejected", "wrong_price")
        revision = correct(self.collector, self.mid, row.pk, price="6.50")
        self.assertEqual(revision.price, Decimal("13.00"))
        self.assertEqual(row.receipt.amount, Decimal("5.50"))
        self.assertFalse(hasattr(revision, "review"))
        self.assertEqual(monitor(self.admin, self.mid).get()["pending"], 1)
        with self.assertRaises(ValueError):
            correct(self.collector, self.mid, row.pk, price="7")
        self.decide(revision)
        for model in (QualityDecision, QuoteCorrection):
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.update(recorded_at=timezone.now())
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.all().delete()

    def test_atomic_audit(self):
        row = self.send().observation
        with patch(
            "core_app.intelligence.verification.record_audit", side_effect=RuntimeError
        ):
            with self.assertRaises(RuntimeError):
                self.decide(row)
        self.assertFalse(PriceReview.objects.exists())
        self.assertFalse(QualityDecision.objects.exists())
        self.assertEqual(AuditEvent.objects.filter(correlation_id=row.pk).count(), 1)

    def test_workflow(self):
        row = self.send().observation
        self.login(self.verifier)
        self.assertContains(
            self.client.get(self.queue, {"item": row.pk}), "Original quote"
        )
        self.assertEqual(
            self.client.post(
                self.queue, dict(item=row.pk, reason="wrong_price")
            ).status_code,
            302,
        )
        self.assertContains(
            self.client.get(self.queue, dict(queue="held", item=row.pk)), "wrong_price"
        )
        self.login(self.collector)
        self.assertContains(
            self.client.get(self.fix, {"item": row.pk}), "Correct total"
        )
        self.assertEqual(
            self.client.post(
                self.fix, dict(item=row.pk, amount="6", attest="yes")
            ).status_code,
            302,
        )
        self.assertEqual(PriceObservation.objects.count(), 2)
        self.login(self.admin)
        response = self.client.get(self.summary)
        self.assertContains(response, "Pending")
        self.assertNotContains(response, "GHS")
        self.assertIn("no-store", response["Cache-Control"])

    def test_permissions(self):
        self.login(self.collector)
        for url in (self.queue, self.summary):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.login(self.verifier)
        self.assertEqual(self.client.get(self.fix).status_code, 403)
        self.assertEqual(self.client.get(self.summary).status_code, 403)
        with self.assertRaises(PermissionDenied):
            monitor(self.verifier, self.mid)

    def test_csrf(self):
        self.client = Client(enforce_csrf_checks=True)
        self.login(self.verifier)
        self.assertEqual(
            self.client.post(
                self.queue, dict(item=self.send().observation.pk, reason="confirmed")
            ).status_code,
            403,
        )

    @override_settings(DJANGO_ENV="production")
    def test_production_closed(self):
        self.login(self.verifier)
        self.assertEqual(self.client.get(self.queue).status_code, 403)

    def test_late_burst_revokes_coverage(self):
        from core_app.intelligence.analytics import coverage

        self.decide(self.send().observation)
        for n in range(1, 5):
            self.decide(self.another(n))
        self.assertEqual(
            coverage(self.admin, self.mid, self.catalog.pk, "field"), "candidate"
        )
        self.another(5)
        self.assertEqual(
            coverage(self.admin, self.mid, self.catalog.pk, "field"), "suppressed"
        )
        self.assertEqual(PriceReview.objects.count(), 5)

    def test_untrusted_reason(self):
        row = self.send().observation
        with self.assertRaises(ValueError):
            self.decide(row, "verified", "unconfirmed")
        self.assertFalse(PriceReview.objects.exists())
        self.decide(row, "rejected", "suspected_abuse")
        self.assertEqual(screen(self.another(2, "3.00")).code, "burst")
