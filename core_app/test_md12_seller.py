from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4
from django.core.exceptions import PermissionDenied
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from core_app.tests.test_seller_orders import multi_fixture, order_for
from core_app.test_md12_tasks import LOCAL
from core_app.lumi import seller as s
from core_app.models import Category, CatalogProduct, User, AuditEvent


class Fixture:
    def setUp(self):
        self.buyer, self.p, self.rival, self.other = multi_fixture()
        self.user = self.p.seller.user
        self.user._workspace_context = "SELLER"
        self.client.force_login(self.user)
        self.r = SimpleNamespace(user=self.user, session=self.client.session)
        self.c = s.select(self.r, self.p.store_id)
        self.price = dict(
            offer=self.p.pk,
            unit="kg",
            currency="GHS",
            before="10.02",
            after="17",
            effective="now",
        )
        self.qty = dict(offer=self.p.pk, unit="kg", quantity="1")

    def start(self, action="price", args=None):
        return s.prepare(self.r, self.c, action, args or self.price, uuid4())

    def finish(self, d):
        return s.confirm(self.r, self.c, d["task"], d["proposed"], d["approval"])


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**LOCAL)
class Seller(Fixture, TestCase):
    def test_selection(self):
        self.assertEqual(len(s.select(self.r)["choose_store"]), 2)
        with self.assertRaises(PermissionDenied):
            s.select(self.r, self.rival.store_id)
        for p in (self.rival, self.other):
            with self.assertRaises(PermissionDenied):
                self.start(args=self.price | dict(offer=p.pk))

    def test_ownership(self):
        d = self.start()
        seller = self.p.seller
        seller.user = User.objects.create_user("replacement")
        seller.save()
        with self.assertRaises(PermissionDenied):
            self.finish(d)

    def test_catalog(self):
        cat = Category.objects.create(name="Fixture category")
        item = CatalogProduct.objects.create(
            name="Fixture crop",
            code="fixture-crop",
            unit="kg",
            category=cat,
            active=True,
        )
        self.p.category = cat
        self.p.catalog = item
        self.p.save()
        self.assertTrue(s.catalog(self.r, self.c, "Fixture crop")[0]["duplicate"])

    def test_history(self):
        d = self.start()
        self.finish(d)
        with self.assertRaises(PermissionDenied):
            self.finish(d)
        view = s.detail(self.r, self.c, self.p.pk)
        self.assertEqual(view["price"], 17)
        self.assertEqual(view["history"][0]["before_price"], Decimal("10.02"))
        self.assertEqual(len(view["history"]), 1)

    def test_price_conflict(self):
        a = self.start()
        b = self.start(args=self.price | dict(after="19"))
        self.finish(a)
        with self.assertRaises(PermissionDenied):
            self.finish(b)

    def test_bypass(self):
        d = self.start()
        for changed in (
            dict(approval="yes"),
            dict(proposed=self.price | dict(after="21")),
        ):
            with self.assertRaises(PermissionDenied):
                self.finish(d | changed)
        self.assertFalse(self.p.price_events.exists())

    def test_bad_terms(self):
        for args in (
            dict(currency="USD"),
            dict(before="11"),
            dict(unit="piece"),
            dict(effective="later"),
        ):
            with self.assertRaises(PermissionDenied):
                self.start(args=self.price | args)

    def test_stock(self):
        for action in ("add", "damage", "correct", "reconcile"):
            qty = "2" if action == "reconcile" else "1"
            self.finish(self.start(action, self.qty | dict(quantity=qty)))
        d = s.detail(self.r, self.c, self.p.pk)
        self.assertEqual(len(d["movements"]), 4)
        self.assertEqual(d["stock"]["available"], 2)

    def test_reserved(self):
        order = order_for(self.buyer, [self.p])
        before = order.items.get().reserved_qty
        with self.assertRaises(ValueError):
            self.start("damage", self.qty | dict(quantity="4"))
        self.finish(self.start("correct", self.qty | dict(quantity="0")))
        self.assertEqual(order.items.get().reserved_qty, before)
        self.assertEqual(s.stock(self.r, self.c)[0]["reserved"], before)

    def test_inactive(self):
        self.finish(self.start("availability", dict(offer=self.p.pk, active=False)))
        self.assertFalse(s.stock(self.r, self.c)[0]["active"])

    def test_orders(self):
        order_for(self.buyer, [self.p, self.rival])
        group = s.orders(self.r, self.c)[0]
        self.assertNotIn("Rival", str(group))
        args = dict(group=group["group"])
        self.finish(
            self.start(
                "exception",
                args | dict(item=group["items"][0]["id"], reason="unavailable"),
            )
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="lumi.seller.exception").exists()
        )
        for action in ("accept", "ready"):
            self.finish(self.start(action, args))
        self.assertEqual(s.orders(self.r, self.c), [])

    def test_split(self):
        order_for(self.buyer, [self.p, self.other])
        self.assertFalse(s.orders(self.r, self.c))
        report = s.business(self.r, self.c, 1)
        self.assertEqual(report["sales"][0]["orders"], 1)
        self.assertEqual(report["sales"][0]["gmv"], Decimal("7.52"))
        self.assertFalse(report["statements"])

    def test_finance(self):
        order_for(self.buyer, [self.p, self.rival])
        report = s.business(self.r, self.c, 1)
        self.assertEqual(report["sales"][0]["gmv"], Decimal("7.52"))
        self.assertEqual(report["statements"], [])
        self.assertNotIn("Synthetic private", str(report))
        with self.assertRaises(PermissionDenied):
            self.start("payout")

    def test_suppression(self):
        with patch.object(s.intelligence, "enabled", return_value=False):
            self.assertEqual(s.detail(self.r, self.c, self.p.pk)["references"], [])
        with patch.object(
            s.intelligence, "seller_insights", side_effect=AssertionError
        ):
            self.assertFalse(s.briefing(self.r, self.c)["references"])

    def test_stop(self):
        d = self.start()
        with self.settings(MD12_SUSPEND=("seller.price",)), self.assertRaises(
            PermissionDenied
        ):
            self.finish(d)

    def test_discard(self):
        d = self.start()
        self.assertEqual(s.discard(self.r, self.c, d["task"]), "cancelled")
        with self.assertRaises(PermissionDenied):
            self.finish(d)

    def test_draft(self):
        cat = Category.objects.create(name="Fresh crop")
        item = CatalogProduct.objects.create(
            name="Market crop", code="market-crop", unit="kg", category=cat, active=True
        )
        draft = s.listing_draft(self.r, self.c, item.pk, "Fresh", "15", "1.5")
        self.assertEqual(draft["price"], 15)
        self.assertFalse(draft["active"])
        self.assertFalse(item.offers.exists())

    def test_scoped_exception(self):
        order_for(self.buyer, [self.p, self.rival])
        group = s.orders(self.r, self.c)[0]
        args = dict(
            group=group["group"], item=group["items"][0]["id"], reason="damaged"
        )
        self.finish(self.start("exception", args))
        self.assertEqual(s.briefing(self.r, self.c)["reported_items"], 1)

    def test_revoked_session(self):
        d = self.start()
        self.r.session.flush()
        with self.assertRaises(PermissionDenied):
            self.finish(d)

    def test_availability_stale(self):
        d = self.start()
        self.finish(self.start("availability", dict(offer=self.p.pk, active=False)))
        with self.assertRaises(PermissionDenied):
            self.finish(d)

    def test_market_isolation(self):
        cat = Category.objects.create(name="Approved category")
        self.p.catalog = CatalogProduct.objects.create(
            name="Crop", code="fresh-crop", category=cat, unit="kg", active=True
        )
        self.p.category = cat
        self.p.save()
        from django.utils import timezone
        from datetime import timedelta

        point = SimpleNamespace(
            market_id=self.p.store.market_id + 1,
            product="fresh-crop",
            unit="kg",
            ghs=Decimal("10"),
            expires=timezone.now() + timedelta(hours=1),
        )
        with patch.object(s.intelligence, "enabled", return_value=True), patch.object(
            s.intelligence,
            "seller_insights",
            return_value=[dict(point=point, change=None)],
        ):
            self.assertFalse(s.detail(self.r, self.c, self.p.pk)["references"])
            point.market_id = self.p.store.market_id
            self.assertEqual(
                s.detail(self.r, self.c, self.p.pk)["references"][0]["difference"],
                Decimal("0.02"),
            )
            point.expires = timezone.now()
            self.assertFalse(s.detail(self.r, self.c, self.p.pk)["references"])


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**LOCAL)
class Race(Fixture, TransactionTestCase):
    def test_concurrent(self):
        reviews = [self.start("add", self.qty) for _ in range(2)]

        def run(d):
            try:
                actor = User.objects.get(pk=self.user.pk)
                actor._workspace_context = "SELLER"
                r = SimpleNamespace(user=actor, session=self.r.session)
                return s.confirm(r, self.c, d["task"], d["proposed"], d["approval"])
            except PermissionDenied:
                return "stale"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(run, reviews)), ["completed", "stale"])
        self.assertEqual(self.p.stock_movements.count(), 1)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL settlement guards")
@override_settings(**LOCAL)
class Statement(TransactionTestCase):
    def test_posted_seller_only(self):
        from core_app.tests.test_md9_settlement import SettlementTests
        from core_app.payments.config import PaymentConfig
        from core_app.models import SettlementLine

        with self.settings(MD9_PAYMENT=PaymentConfig("test", "mock", 100)):
            fixture = SettlementTests()
            fixture.client = self.client
            order = fixture.direct_seller_obligations()
            item = order.items.get()
            user = item.seller.user
            user._workspace_context = "SELLER"
            self.client.force_login(user)
            request = SimpleNamespace(user=user, session=self.client.session)
            c = s.select(request, item.store_id_snapshot)
            count = SettlementLine.objects.count()
            statements = s.business(request, c, 1)["statements"]
            self.assertEqual(len(statements), 1)
            self.assertEqual(statements[0]["amount"], Decimal("7.33"))
            self.assertEqual(statements[0]["verified_deduction"], Decimal("0.19"))
            self.assertEqual(SettlementLine.objects.count(), count)
