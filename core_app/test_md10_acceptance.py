from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from django.core.management import call_command
from django.db import connections, connection
from django.test import override_settings, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from core_app import test_md10_briefings as e
from core_app.intelligence.integrity import inspect
from core_app.models import MorningDigest, PriceObservation, ReferenceSnapshot


class EvidenceAcceptance(e.EditionFixture):
    def test_provenance(self):
        self.issue()
        self.assertFalse(any(inspect().values()))
        e.decide(self.publisher, self.mid, self.snap, "withdraw")
        self.assertFalse(any(inspect().values()))

    def test_unlinked_sample(self):
        snap = ReferenceSnapshot.objects.get(pk=self.snap)
        from uuid import uuid4

        snap.pk = uuid4()
        snap.source = "offer"
        ReferenceSnapshot.objects.bulk_create([snap])
        self.assertEqual(inspect()["samples"], 1)

    def test_missing_audit(self):
        original = PriceObservation.objects.first()
        from uuid import uuid4

        original.pk = uuid4()
        PriceObservation.objects.bulk_create([original])
        self.assertEqual(inspect()["observations"], 1)

    def test_catalog_budget(self):
        self.issue()
        self.session_for(self.buyer, "BUYER")
        for i in range(100):
            type(self.catalog).objects.create(
                name=f"Z{i}",
                category=self.catalog.category,
                code=f"z{i}",
                unit="kg",
                active=True,
            )
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("price_center"))
        self.assertContains(response, "GHS 11.40")
        self.assertEqual(len(response.context["cards"]), 8)
        self.assertLessEqual(len(response.content), 32768)
        self.assertLessEqual(len(queries), 80)


@override_settings(**e.MOCK_SETTINGS)
class ConcurrentDigests(e.EditionMixin, TransactionTestCase):
    def test_simultaneous_replay(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row locks required")
        edition = e.fanout(self.publisher, self.mid)
        barrier = Barrier(2)

        def page(_):
            try:
                barrier.wait(timeout=10)
                return e.run_page(edition)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(page, range(2))), [False, False])
        self.assertEqual(MorningDigest.objects.count(), 1)
        self.assertEqual(
            e.BusinessNotification.objects.filter(kind="price_digest").count(), 1
        )
        stream = StringIO()
        call_command("check_market_intelligence", stdout=stream)
        self.assertIn("14/14", stream.getvalue())
        self.assertNotIn(self.buyer.username, stream.getvalue())

    def test_retained_digest_refuses_downgrade(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL evidence guards required")
        from django.db.migrations.executor import MigrationExecutor

        notice = self.issue()
        try:
            with self.assertRaisesMessage(
                RuntimeError, "Preserve watch and digest evidence"
            ):
                MigrationExecutor(connection).migrate(
                    [("core_app", "0054_reference_snapshots")]
                )
            self.assertTrue(MorningDigest.objects.filter(pk=notice.source_id).exists())
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
        call_command("check_market_intelligence", stdout=StringIO())
