from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app import test_md10_quality as fixtures
from core_app.models import (
    Market,
    PriceObservation,
    ReferenceSnapshot,
    ReferenceMember,
    ReferenceDisposition,
    RoleGrant,
    OperationalCapability,
)
from core_app.intelligence.references import capture, Suppressed, _balanced
from core_app.intelligence.publication import decide, publish
from core_app.intelligence.reports import (
    current,
    history,
    compare,
    availability,
    category_change,
)


@override_settings(DJANGO_ENV="test", STAFF_MFA_KEY="")
class ReferenceTests(TestCase):
    staff = fixtures.QualityTests.staff
    seller_for = fixtures.QualityTests.seller_for
    allocate = fixtures.QualityTests.allocate
    send = fixtures.QualityTests.send
    login = fixtures.QualityTests.login
    another = fixtures.QualityTests.another
    decide = fixtures.QualityTests.decide

    def setUp(self):
        fixtures.QualityTests.setUp(self)
        self.publisher = self.staff("PRICE_PUBLISH")
        self.groups = {}
        self.source = "field"

    def seed(self, n=5):
        for i in range(n):
            row = (
                self.send().observation
                if i == 0
                else self.another(i, str(Decimal("5.50") + Decimal("0.1") * i))
            )
            self.decide(row)
            self.groups[row.seller_id] = i + 1

    def create(self, **kw):
        return capture(
            self.admin,
            self.mid,
            self.catalog.pk,
            self.source,
            **(dict(groups=self.groups, standard_retail=True) | kw)
        )

    def approve(self, pk):
        decide(self.publisher, self.mid, pk, "preview", checked=True)

    def read(self):
        return current(self.admin, self.mid, self.catalog.pk, self.source)

    def test_votes_and_rounding(self):
        prices = [(1, Decimal("10"))] * 20 + [
            (2, Decimal("10.50")),
            (3, Decimal("11")),
            (4, Decimal("11.01")),
            (5, Decimal("11.50")),
            (6, Decimal("12")),
        ]
        self.assertEqual(_balanced(prices), (Decimal("11.01"), 6))
        self.assertEqual(
            _balanced([(1, Decimal("10")), (1, Decimal("12"))] + prices[-5:])[0],
            Decimal("11.01"),
        )
        with self.assertRaises(Suppressed):
            _balanced(prices[:20])
        with self.assertRaises(Suppressed):
            _balanced([(i, Decimal(p)) for i, p in enumerate([10, 10, 10, 10, 500])])

    def test_preview_and_withdraw(self):
        self.seed()
        pk = self.create()
        self.assertIsNone(self.read())
        with self.assertRaises(Suppressed):
            self.create()
        with self.assertRaises(Suppressed):
            decide(self.publisher, self.mid, pk, "preview")
        self.approve(pk)
        point = self.read()
        self.assertEqual(point.ghs, Decimal("11.40"))
        self.assertEqual(point.coverage, "limited")
        self.assertFalse(hasattr(point, "members"))
        self.assertFalse(hasattr(point, "groups"))
        self.assertEqual(
            availability(self.admin, self.mid, self.catalog.category_id, "field")[
                self.catalog.code
            ],
            point,
        )
        self.assertIsNone(current(self.admin, self.mid, self.catalog.pk, "offer"))
        with self.assertRaises(PermissionDenied):
            publish(self.publisher, self.mid)
        decide(self.publisher, self.mid, pk, "withdraw")
        self.assertIsNone(self.read())
        with self.assertRaises(Suppressed):
            self.approve(pk)
        self.assertEqual(PriceObservation.objects.count(), 5)

    def test_independence_and_grade(self):
        self.seed()
        with self.assertRaises(Suppressed):
            self.create(standard_retail=False)
        with self.assertRaises(Suppressed):
            self.create(groups={})
        with self.assertRaises(Suppressed):
            self.create(groups=dict.fromkeys(self.groups, 1))
        self.assertFalse(ReferenceSnapshot.objects.exists())

    def test_grouping(self):
        self.seed(6)
        self.groups[self.seller.pk] = 1
        self.approve(self.create())
        self.assertEqual(ReferenceSnapshot.objects.get().groups, 5)
        self.assertEqual(self.read().ghs, Decimal("11.50"))

    def test_minimum(self):
        self.seed(4)
        with self.assertRaises(Suppressed):
            self.create()
        self.assertIsNone(self.read())

    def test_current_recheck(self):
        self.seed()
        self.approve(self.create())
        self.seller.active = False
        self.seller.save()
        self.assertIsNone(self.read())
        self.assertEqual(ReferenceMember.objects.count(), 5)

    def test_peer_change(self):
        self.seed()
        pk = self.create()
        self.decide(self.another(9, "5.85"))
        with self.assertRaises(Suppressed):
            self.approve(pk)

    def test_history(self):
        self.seed()
        self.approve(self.create())
        self.assertEqual(history(self.admin, self.mid, self.catalog.pk, "field"), [])
        future = timezone.now() + timedelta(days=2)
        with patch("django.utils.timezone.now", return_value=future):
            self.assertIsNone(self.read())
            points = history(self.admin, self.mid, self.catalog.pk, "field")
            self.assertEqual(len(points), 1)
            self.assertIsNone(points[0][1])
            self.assertIsNone(
                category_change(self.admin, self.mid, self.catalog.category_id, "field")
            )

    def test_scope(self):
        self.seed()
        pk = self.create()
        with self.assertRaises(PermissionDenied):
            decide(self.admin, self.mid, pk, "preview", checked=True)
        with self.assertRaises(PermissionDenied):
            current(self.collector, self.mid, self.catalog.pk, "field")
        with self.assertRaises(PermissionDenied):
            compare(self.admin, [self.mid, self.mid + 1000], self.catalog.pk, "field")
        with self.assertRaises(ValueError):
            compare(self.admin, [self.mid, self.mid], self.catalog.pk, "field")

    def test_immutable(self):
        self.seed()
        self.approve(self.create())
        for model in (ReferenceSnapshot, ReferenceMember, ReferenceDisposition):
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.update(recorded_at=timezone.now())
        with self.assertRaises(DatabaseError), transaction.atomic():
            ReferenceDisposition.objects.all().delete()

    def test_atomic(self):
        self.seed()
        with patch(
            "core_app.intelligence.references.record_audit", side_effect=RuntimeError
        ):
            with self.assertRaises(RuntimeError):
                self.create()
        self.assertFalse(ReferenceSnapshot.objects.exists())
        self.assertFalse(ReferenceMember.objects.exists())

    @override_settings(DJANGO_ENV="production")
    def test_closed(self):
        with self.assertRaises(PermissionDenied):
            self.read()

    def test_cross_market_scope_and_difference(self):
        self.seed()
        self.approve(self.create())
        first = self.mid
        self.market = Market.objects.create(name="Second", country="GH")
        self.mid = self.market.pk
        for user, code in [
            (self.admin, "PRICE_ADMIN"),
            (self.publisher, "PRICE_PUBLISH"),
            (self.verifier, "PRICE_VERIFY"),
            (self.collector, "PRICE_COLLECT"),
        ]:
            grant = RoleGrant.objects.create(
                user=user,
                market=self.market,
                role="ADMIN_STAFF",
                scope="MARKET",
                source="APPROVED",
            )
            OperationalCapability.objects.create(grant=grant, code=code)
        self.assertIsNone(
            compare(self.admin, [first, self.mid], self.catalog.pk, "field")
        )
        self.groups = {}
        for i in range(5):
            row = self.another(20 + i, str(Decimal("6.00") + Decimal("0.1") * i))
            self.decide(row)
            self.groups[row.seller_id] = i + 1
        self.approve(self.create())
        result = compare(self.admin, [first, self.mid], self.catalog.pk, "field")
        self.assertEqual(result[1][1:], (Decimal("1.00"), Decimal("8.77")))
        self.login(self.admin)
        response = self.client.get(
            reverse("price_references", args=[first]),
            {"product": self.catalog.pk, "other": self.mid, "details": "category"},
        )
        self.assertContains(response, "8.77%")
        self.assertContains(response, "1 of 1 products available")

    def test_real_dated_history_and_category(self):
        from core_app.models import CatalogProduct
        from core_app.intelligence.collection import ACCRA

        self.seed()
        sellers = list(self.groups)
        self.approve(self.create())
        items = [self.catalog] + [
            CatalogProduct.objects.create(
                category=self.catalog.category,
                code="item" + str(i),
                unit="kg",
                active=True,
                name="Item",
            )
            for i in range(2)
        ]
        now = timezone.now()
        for day in (0, 1):
            with patch(
                "django.utils.timezone.now", return_value=now + timedelta(days=day)
            ):
                self.clock = timezone.now().astimezone(ACCRA)
                for product in items:
                    if day == 0 and product == items[0]:
                        continue
                    self.catalog = product
                    for i, seller in enumerate(sellers):
                        self.seller = type(self.seller).objects.get(pk=seller)
                        self.task = self.allocate()
                        self.decide(
                            self.send(
                                total=str(
                                    (Decimal("5.50") + Decimal("0.10") * i) * (day + 1)
                                )
                            ).observation
                        )
                    self.approve(self.create())
        with patch("django.utils.timezone.now", return_value=now + timedelta(days=2)):
            points = history(self.admin, self.mid, items[0].pk, "field")
            self.assertEqual(points[1][1], Decimal("100.00"))
            self.assertEqual(
                category_change(
                    self.admin, self.mid, self.catalog.category_id, "field"
                )[2:],
                (3, Decimal("100.00")),
            )

    def test_offers_current_and_separate(self):
        from core_app.models import Product, SellerStore, OfferPriceEvent
        from core_app.intelligence.collection import sample_offers
        from uuid import uuid4

        for i in range(5):
            seller = self.seller if not i else self.seller_for(i)
            self.groups[seller.pk] = i + 1
            store = SellerStore.objects.create(
                seller=seller, market=self.market, name="Test"
            )
            product = Product.objects.create(
                store=store,
                seller=seller,
                category=self.catalog.category,
                catalog=self.catalog,
                unit="kg",
                price=10,
                available_qty=3,
                price_revision=1,
            )
            OfferPriceEvent.objects.create(
                product=product,
                revision=1,
                before_price=12,
                after_price=10,
                actor_id_snapshot=seller.user_id,
                seller_id_snapshot=seller.pk,
                store_id_snapshot=store.pk,
                market_id_snapshot=self.mid,
                catalog_code=self.catalog.code,
                unit="kg",
                correlation_id=uuid4(),
            )
        self.assertEqual(sample_offers(self.collector, self.mid), 5)
        for row in PriceObservation.objects.all():
            self.decide(row)
        self.source = "offer"
        self.approve(self.create())
        self.assertEqual(self.read().ghs, Decimal("10.00"))
        self.assertIsNone(current(self.admin, self.mid, self.catalog.pk, "field"))
        Product.objects.filter(pk=product.pk).update(active=False)
        self.assertIsNone(self.read())

    def test_private_workflow(self):
        self.seed()
        url = (
            reverse("price_references", args=[self.mid])
            + "?product="
            + str(self.catalog.pk)
            + "&source=field"
        )
        preview = reverse("price_preview", args=[self.mid])
        self.login(self.admin)
        self.assertContains(self.client.get(url), "Ownership check")
        payload = {"group_" + str(k): v for k, v in self.groups.items()}
        payload["attested"] = "yes"
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        self.assertEqual(self.client.get(preview).status_code, 403)
        pk = ReferenceSnapshot.objects.get().pk
        self.login(self.publisher)
        self.assertContains(
            self.client.get(preview, dict(item=pk)), "Approve private preview"
        )
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.post(
                preview, dict(item=pk, checked="yes", action="preview")
            ).status_code,
            302,
        )
        self.login(self.admin)
        response = self.client.get(url)
        self.assertContains(response, "GHS 11.40")
        self.assertNotContains(response, "Stall #")
        self.assertIn("no-store", response["Cache-Control"])

    def test_late_hold_survives_midnight(self):
        self.seed()
        self.approve(self.create())
        row = self.another(9, "25")
        self.decide(row, "outlier")
        self.assertIsNone(self.read())
        with patch(
            "django.utils.timezone.now", return_value=timezone.now() + timedelta(days=1)
        ):
            self.assertEqual(
                history(self.admin, self.mid, self.catalog.pk, "field"), []
            )

    def test_publisher_role_change(self):
        self.seed()
        pk = self.create()
        OperationalCapability.objects.filter(grant__user=self.verifier).update(
            code="PRICE_PUBLISH"
        )
        with self.assertRaises(PermissionDenied):
            decide(self.verifier, self.mid, pk, "preview", checked=True)
        self.assertFalse(ReferenceDisposition.objects.exists())
