from datetime import timedelta
from decimal import Decimal
from uuid import uuid4
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import TestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone
from core_app import test_md10_foundation as foundation
from core_app.models import (
    CollectionAssignment,
    CollectionReceipt,
    PriceObservation,
    RoleGrant,
    Product,
    SellerStore,
    OfferPriceEvent,
)
from core_app.intelligence.collection import (
    ACCRA,
    assign,
    normalize,
    sample_offers,
    submit,
)


@override_settings(DJANGO_ENV="test", STAFF_MFA_KEY="")
class CollectionTests(TestCase):
    staff = foundation.Foundation.staff
    seller_for = foundation.Foundation.seller_for

    def setUp(self):
        foundation.Foundation.setUp(self)
        self.admin = self.staff("PRICE_ADMIN")
        self.task = self.allocate()
        self.clock = timezone.now().astimezone(ACCRA).replace(second=0, microsecond=0)
        self.url = reverse("price_collection", args=[self.mid])
        self.manage = reverse("price_assignments", args=[self.mid])

    def allocate(self):
        return assign(
            self.admin, self.mid, self.collector.pk, self.seller.pk, self.catalog.pk
        )

    def send(self, **kw):
        fields = dict(
            count=500,
            unit="g",
            total="5.50",
            observed_at=max(
                self.clock, self.task.recorded_at.replace(second=0, microsecond=0)
            ),
            attested=True,
        )
        return submit(self.collector, self.mid, self.task.pk, **(fields | kw))

    def login(self, user):
        self.client.force_login(user)
        session = self.client.session
        session["md2_staff_mfa"] = user._staff_mfa
        session["md2_auth_generation"] = user.profile.session_generation
        session["md2_workspace_role"] = "ADMIN_STAFF"
        session.save()

    def payload(self):
        return dict(
            task=str(self.task.pk),
            clock=self.clock.strftime("%H:%M"),
            count="500",
            unit="g",
            total="5.50",
            attested="on",
        )

    def test_retry(self):
        receipt = self.send()
        self.assertEqual(receipt.observation.price, Decimal("11.00"))
        self.assertEqual(self.send(), receipt)
        with self.assertRaises(ValueError):
            self.send(total="6")
        self.assertEqual(PriceObservation.objects.count(), 1)
        self.assertEqual(CollectionReceipt.objects.count(), 1)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            self.allocate()

    def test_time_and_origin(self):
        for kwargs in [
            dict(attested=False),
            dict(attested="yes"),
            dict(observed_at=self.clock - timedelta(days=1)),
            dict(observed_at=self.clock + timedelta(hours=1)),
        ]:
            with self.assertRaises(ValueError):
                self.send(**kwargs)
        self.assertFalse(PriceObservation.objects.exists())

    def test_conversion(self):
        for unit, count, total in [
            ("g", 100, "1"),
            ("piece", 1, "1"),
            ("kg", 3, "1"),
            ("bag", 1, "1"),
            ("kg", True, "1"),
            ("kg", 1, "0"),
        ]:
            with self.assertRaises(ValueError):
                normalize(self.catalog, count, unit, total)
        self.catalog.unit = "litre"
        self.assertEqual(normalize(self.catalog, 500, "ml", "3.25"), Decimal("6.50"))
        self.catalog.unit = "piece"
        self.assertEqual(normalize(self.catalog, 2, "piece", "3.50"), Decimal("1.75"))

    def test_revoked(self):
        RoleGrant.objects.filter(user=self.collector, role="ADMIN_STAFF").update(
            status="SUSPENDED"
        )
        with self.assertRaises(PermissionDenied):
            self.send()

    @override_settings(DJANGO_ENV="production")
    def test_closed(self):
        with self.assertRaises(PermissionDenied):
            self.send()

    def test_immutable(self):
        self.send()
        for model in (CollectionAssignment, CollectionReceipt):
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.update(recorded_at=timezone.now())
        with self.assertRaises(DatabaseError), transaction.atomic():
            CollectionReceipt.objects.all().delete()

    def test_private(self):
        self.login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.login(self.collector)
        self.assertEqual(self.client.get(self.manage).status_code, 403)
        self.assertEqual(self.client.get(self.url, {"task": uuid4()}).status_code, 404)
        self.assertEqual(
            self.client.get(self.url, {"task": "invalid"}).status_code, 404
        )

    def test_submit(self):
        self.login(self.collector)
        response = self.client.get(self.url, {"task": self.task.pk})
        self.assertContains(response, "Public retail quote")
        self.assertIn("no-store", response["Cache-Control"])
        data = self.payload()
        for _ in range(2):
            self.assertEqual(
                self.client.post(self.url, data, HTTP_X_QUOTE_REQUEST="1").status_code,
                204,
            )
        self.assertEqual(
            self.client.post(
                self.url, data | dict(total="12"), HTTP_X_QUOTE_REQUEST="1"
            ).status_code,
            422,
        )
        self.assertEqual(CollectionReceipt.objects.count(), 1)
        self.login(self.admin)
        response = self.client.get(self.manage)
        self.assertContains(response, "1 of 1 collected")
        self.assertNotContains(response, "5.50")

    def test_native(self):
        self.login(self.collector)
        self.assertEqual(self.client.post(self.url, self.payload()).status_code, 302)
        self.assertContains(self.client.get(self.url), "Collected")

    def test_csrf(self):
        self.client = Client(enforce_csrf_checks=True)
        self.login(self.collector)
        self.assertEqual(self.client.post(self.url, self.payload()).status_code, 403)

    def test_offers(self):
        store = SellerStore.objects.create(
            market=self.market, seller=self.seller, name="Synthetic"
        )
        product = Product.objects.create(
            store=store,
            seller=self.seller,
            category=self.catalog.category,
            catalog=self.catalog,
            price=10,
            unit="kg",
            price_revision=1,
            available_qty=2,
            name="Synthetic",
        )
        OfferPriceEvent.objects.create(
            product=product,
            revision=1,
            before_price=11,
            actor_id_snapshot=self.seller.user_id,
            seller_id_snapshot=self.seller.pk,
            market_id_snapshot=self.mid,
            store_id_snapshot=store.pk,
            catalog_code=self.catalog.code,
            unit="kg",
            after_price=10,
            correlation_id=uuid4(),
        )
        self.assertEqual(sample_offers(self.collector, self.mid), 1)
        self.assertEqual(sample_offers(self.collector, self.mid), 0)
        self.assertEqual(PriceObservation.objects.get().source, "offer")
        self.assertFalse(CollectionReceipt.objects.exists())

    def test_landmark_scope(self):
        from core_app.models import (
            Currency,
            Country,
            GeoLocation,
            OperationalCapability,
        )

        currency, _ = Currency.objects.get_or_create(code="GHS")
        country, _ = Country.objects.get_or_create(
            code="GH",
            defaults=dict(name="Ghana", currency=currency, timezone="Africa/Accra"),
        )
        self.market.country_ref = country
        self.market.save()
        GeoLocation.objects.create(
            market=self.market,
            country=country,
            kind="MARKET",
            latitude="5.123456",
            longitude="0.123456",
            label="Test",
            landmark="Blue gate",
            source="PIN",
            confirmed_at=timezone.now(),
        )
        self.login(self.collector)
        self.assertNotContains(self.client.get(self.url), "Blue gate")
        grant = RoleGrant.objects.get(user=self.collector, role="ADMIN_STAFF")
        OperationalCapability.objects.create(grant=grant, code="MARKET_READ")
        response = self.client.get(self.url)
        self.assertContains(response, "Blue gate")
        self.assertNotContains(response, "5.123456")

    def test_allocate_view(self):
        self.login(self.admin)
        data = {
            "collector": self.collector.pk,
            "seller": self.seller_for(2).pk,
            "catalog": self.catalog.pk,
        }
        self.assertEqual(self.client.post(self.manage, data).status_code, 302)
        self.assertContains(self.client.post(self.manage, data), "existing assignments")
        self.assertEqual(CollectionAssignment.objects.count(), 2)

    def test_market_selector(self):
        self.login(self.collector)
        response = self.client.get(reverse("collection_markets"))
        self.assertContains(response, "View visits")
        self.assertNotContains(response, "Manage assignments")
        self.login(self.verifier)
        response = self.client.get(reverse("collection_markets"))
        self.assertContains(response, "Review evidence")
        self.assertNotContains(response, "View visits")
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(self.manage).status_code, 403)
