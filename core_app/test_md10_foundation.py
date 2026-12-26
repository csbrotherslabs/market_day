import time
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from core_app.models import (
    Market,
    Category,
    CatalogProduct,
    RoleGrant,
    OperationalCapability,
    StaffMFA,
    SellerProfile,
    SellerStore,
    Product,
    OfferPriceEvent,
    PriceObservation,
    PriceReview,
    AuditEvent,
)
from core_app.staff_mfa import cipher
from core_app.intelligence.observations import field, offer, correct, standardize
from core_app.intelligence.verification import review
from core_app.intelligence.publication import publish
from core_app.intelligence.notifications import fanout
from core_app.intelligence.analytics import coverage
from core_app.intelligence.jobs import check_recent
from core_app.operations_policy import has


@override_settings(DJANGO_ENV="test", STAFF_MFA_KEY="")
class Foundation(TestCase):
    def staff(self, code):
        user = User.objects.create(username=code, email=code + "@example.invalid")
        profile = user.profile
        profile.email_verified_at = timezone.now()
        profile.verified_email = user.email
        profile.save()
        StaffMFA.objects.create(
            user=user,
            secret=cipher().encrypt(b"A" * 32).decode(),
            enabled_at=timezone.now(),
        )
        user._staff_mfa = (user.pk, profile.session_generation, int(time.time()))
        grant = RoleGrant.objects.create(
            user=user,
            role="ADMIN_STAFF",
            scope="MARKET",
            market=self.market,
            source="APPROVED",
        )
        OperationalCapability.objects.create(grant=grant, code=code)
        return user

    def setUp(self):
        self.market = Market.objects.create(name="Synthetic", country="GH")
        self.mid = self.market.pk
        self.catalog = CatalogProduct.objects.create(
            category=Category.objects.create(name="MD10"),
            name="Test",
            code="md10",
            unit="kg",
            active=True,
        )
        self.collector = self.staff("PRICE_COLLECT")
        self.verifier = self.staff("PRICE_VERIFY")
        self.seller = self.seller_for(0)

    def seller_for(self, n):
        return SellerProfile.objects.create(
            user=User.objects.create(username="shop" + str(n)), market=self.market
        )

    def capture(self, **options):
        data = dict(
            catalog_id=self.catalog.pk,
            seller_id=self.seller.pk,
            unit="kg",
            price="8.12",
            currency="GHS",
            observed_at=timezone.now(),
        )
        return field(self.collector, self.mid, **(data | options))

    def test_amount(self):
        for unit, value, currency in [
            ("kg", 1.2, "GHS"),
            ("kg", "0", "GHS"),
            ("kg", "1.001", "GHS"),
            ("bag", "5", "GHS"),
            ("kg", "9", "USD"),
        ]:
            with self.assertRaises(ValueError):
                standardize(self.catalog, unit, value, currency)

    def test_window(self):
        for hours in (-25, 1):
            with self.assertRaises(ValueError):
                self.capture(observed_at=timezone.now() + timedelta(hours=hours))

    def test_mfa_and_scope(self):
        self.assertFalse(has(self.collector, "PRICE_COLLECT"))
        self.mid = Market.objects.create(name="Other").pk
        with self.assertRaises(PermissionDenied):
            self.capture()
        self.mid = self.market.pk
        self.collector._staff_mfa = None
        with self.assertRaises(PermissionDenied):
            self.capture()

    def test_revoked(self):
        RoleGrant.objects.filter(user=self.collector, role="ADMIN_STAFF").update(
            status="SUSPENDED"
        )
        with self.assertRaises(PermissionDenied):
            self.capture()

    def documented(self, admin, seller):
        from core_app.intelligence.collection import assign, submit

        task = assign(admin, self.mid, self.collector.pk, seller.pk, self.catalog.pk)
        return submit(
            self.collector,
            self.mid,
            task.pk,
            count=1,
            unit="kg",
            total="8.12",
            observed_at=timezone.now(),
            attested=True,
        ).observation

    def test_correction(self):
        row = self.documented(self.staff("PRICE_ADMIN"), self.seller)
        with self.assertRaises(PermissionDenied):
            review(self.collector, self.mid, row.pk, "verified")
        with self.assertRaises(ValueError):
            correct(self.collector, self.mid, row.pk, price="9")
        review(self.verifier, self.mid, row.pk, "rejected", reason="wrong_price")
        new = correct(self.collector, self.mid, row.pk, price="9")
        self.assertEqual(new.observed_at, row.observed_at)
        self.assertEqual(new.corrects.price, Decimal("8.12"))
        with self.assertRaises(ValueError):
            review(self.verifier, self.mid, row.pk, "verified")
        review(self.verifier, self.mid, new.pk, "outlier")
        with self.assertRaises(ValueError):
            review(self.verifier, self.mid, new.pk, "verified")
        self.assertEqual(AuditEvent.objects.filter(correlation_id=new.pk).count(), 2)

    def test_immutable(self):
        row = self.documented(self.staff("PRICE_ADMIN"), self.seller)
        result = review(self.verifier, self.mid, row.pk, "verified")
        for obj in (row, result):
            with self.assertRaises(PermissionDenied):
                obj.save()
            rows = type(obj).objects.filter(pk=obj.pk)
            with self.assertRaises(DatabaseError), transaction.atomic():
                rows.update(recorded_at=timezone.now())
        with self.assertRaises(DatabaseError), transaction.atomic():
            PriceReview.objects.all().delete()

    def test_external_denied(self):
        row = self.capture()
        row.pk = uuid4()
        row.source = "external"
        with self.assertRaises(DatabaseError), transaction.atomic():
            PriceObservation.objects.bulk_create([row])

    def test_privacy(self):
        admin = self.staff("PRICE_ADMIN")
        for i in range(6):
            if i == 1:
                # An unreceipted duplicate cannot add a seller or gain approval.
                with self.assertRaises(ValueError):
                    review(self.verifier, self.mid, self.capture().pk, "verified")
            else:
                row = self.documented(
                    admin, self.seller if i == 0 else self.seller_for(i)
                )
                review(self.verifier, self.mid, row.pk, "verified")
            self.assertEqual(
                coverage(admin, self.mid, self.catalog.pk, "field"),
                "candidate" if i == 5 else "suppressed",
            )
        self.assertEqual(
            coverage(admin, self.mid, self.catalog.pk, "offer"), "suppressed"
        )

    def test_closed(self):
        actor = self.staff("PRICE_PUBLISH")
        for action in (publish, fanout):
            with self.assertRaises(PermissionDenied):
                action(actor, self.mid)

    def test_offer(self):
        store = SellerStore.objects.create(
            market=self.market, seller=self.seller, name="Test"
        )
        p = Product.objects.create(
            store=store,
            seller=self.seller,
            category=self.catalog.category,
            catalog=self.catalog,
            price=10,
            discount_price=9,
            unit="kg",
            price_revision=1,
            available_qty=2,
            name="Test",
        )
        event = OfferPriceEvent.objects.create(
            product=p,
            revision=1,
            before_price=11,
            actor_id_snapshot=self.seller.user_id,
            seller_id_snapshot=self.seller.pk,
            market_id_snapshot=self.mid,
            store_id_snapshot=store.pk,
            catalog_code=self.catalog.code,
            unit="kg",
            after_price=10,
            after_discount=9,
            correlation_id=uuid4(),
        )
        row = offer(self.collector, self.mid, event.pk)
        self.assertEqual(row.price, 9)
        self.assertEqual(row, offer(self.collector, self.mid, event.pk))
        Product.objects.filter(pk=p.pk).update(active=False)
        with self.assertRaises(Product.DoesNotExist):
            offer(self.collector, self.mid, event.pk)

    @override_settings(MD10_AUDIT_ENABLED=True)
    def test_job(self):
        self.capture()
        check_recent.run()
        check_recent.run()

    def test_conflicting_duties(self):
        grant = RoleGrant.objects.get(user=self.collector, role="ADMIN_STAFF")
        OperationalCapability.objects.create(grant=grant, code="PRICE_VERIFY")
        with self.assertRaises(PermissionDenied):
            self.capture()

    def test_reassigned_reviewer(self):
        row = self.capture()
        OperationalCapability.objects.filter(grant__user=self.collector).update(
            code="PRICE_VERIFY"
        )
        with self.assertRaises(PermissionDenied):
            review(self.collector, self.mid, row.pk, "verified")

    def test_missing_audit(self):
        row = self.capture()
        row.pk = uuid4()
        PriceObservation.objects.bulk_create([row])
        with self.settings(MD10_AUDIT_ENABLED="true"):
            check_recent.run()
        with self.settings(MD10_AUDIT_ENABLED=True), self.assertRaises(ValueError):
            check_recent.run()

    def test_no_self_capture(self):
        seller = SellerProfile.objects.create(user=self.collector, market=self.market)
        with self.assertRaises(PermissionDenied):
            self.capture(seller_id=seller.pk)
