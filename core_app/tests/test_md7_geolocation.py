from decimal import Decimal
from unittest.mock import Mock
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from core_app.geo import Coordinate, distance_m
from core_app.geocoding import Candidate, Geocoder, GeocodingUnavailable
from core_app.location_service import confirm_location, scoped_locations
from core_app.models import AuditEvent, Country, Currency, GeoLocation, Market, SellerProfile, SellerStore
from core_app.tests.role_fixtures import fixture_role
from core_app.tests.test_procurement_spending import staff


class CoordinateTests(SimpleTestCase):
    def test_coordinate_bounds_and_precision(self):
        for raw in ("NaN", "Infinity", "91", "90.0000001", "1e9999999", True, None, "x"):
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                Coordinate(raw, 0)
        self.assertEqual(Coordinate("5.1234567", "-0.1234567").latitude, Decimal("5.123457"))
        self.assertEqual(Coordinate(90, -180).longitude, Decimal("-180.000000"))
        with self.assertRaises(ValidationError):
            Coordinate(0, "180.0000001")

    def test_distance(self):
        a, b = Coordinate(0, 0), Coordinate(0, 1)
        self.assertEqual(distance_m(a, a), 0)
        self.assertAlmostEqual(distance_m(a, b), 111195, delta=2)
        self.assertEqual(distance_m(a, b), distance_m(b, a))
        self.assertAlmostEqual(distance_m(Coordinate(0, 179.9), Coordinate(0, -179.9)), 22239, delta=2)

    def test_provider_disabled_and_bounded(self):
        with self.assertRaises(GeocodingUnavailable):
            Geocoder().forward("Adenta")
        candidate = Candidate(Coordinate(5.7, -0.1), "Synthetic Adenta", "gh")
        adapter = Mock()
        adapter.forward.return_value = [candidate]
        adapter.reverse.return_value = candidate
        geocoder = Geocoder(adapter, calls_per_minute=2)
        self.assertEqual(geocoder.forward(" Adenta "), (candidate,))
        adapter.forward.assert_called_once_with("Adenta", timeout=3.0, limit=5)
        self.assertEqual(geocoder.reverse(Coordinate(5.7, -0.1)), candidate)
        with self.assertRaises(GeocodingUnavailable):
            geocoder.forward("Accra")

    def test_provider_errors_and_malformed_result_are_private(self):
        adapter = Mock()
        adapter.forward.side_effect = RuntimeError("private provider payload")
        with self.assertRaises(GeocodingUnavailable) as caught:
            Geocoder(adapter).forward("private query")
        self.assertNotIn("private", str(caught.exception))
        adapter.forward.side_effect = None
        adapter.forward.return_value = ["invalid"]
        with self.assertRaises(GeocodingUnavailable):
            Geocoder(adapter).forward("Adenta")

    @override_settings(DJANGO_ENV="production")
    def test_provider_production_disabled(self):
        adapter = Mock()
        with self.assertRaises(PermissionDenied):
            Geocoder(adapter).forward("Adenta")
        adapter.forward.assert_not_called()


class LocationTests(TestCase):
    def setUp(self):
        currency, _ = Currency.objects.get_or_create(code="GHS")
        self.country, _ = Country.objects.get_or_create(code="GH", defaults={"name": "Ghana", "currency": currency, "timezone": "Africa/Accra"})
        self.buyer = User.objects.create_user("geo-buyer")
        self.other = User.objects.create_user("geo-other")
        self.seller = User.objects.create_user("geo-seller")
        fixture_role(self.seller, "SELLER")
        self.market = Market.objects.create(name="Synthetic market", city="Adenta", region="Greater Accra", country_ref=self.country)
        seller = SellerProfile.objects.create(user=self.seller, market=self.market)
        self.store = SellerStore.objects.create(seller=seller, market=self.market, name="Synthetic store")

    def confirm(self, actor, **kwargs):
        return confirm_location(actor, **({"coordinate": Coordinate("5.7", "-0.1"), "country_code": "GH",
            "label": "Home", "source": "PIN", "confirmed": True} | kwargs))

    def test_buyer_scope_does_not_change_legacy_location(self):
        loc = self.confirm(self.buyer, city=" Adenta ", landmark="Synthetic landmark")
        self.assertEqual(loc.city, "Adenta")
        self.assertEqual(list(scoped_locations(self.buyer)), [loc])
        self.assertFalse(scoped_locations(self.other).exists())
        self.assertIsNone(self.buyer.profile.current_latitude)
        event = AuditEvent.objects.get(action="geo.location.confirmed", target_id=str(loc.pk))
        self.assertEqual(event.actor_id, self.buyer.pk)
        self.assertEqual(event.reason, "")
        self.assertFalse(scoped_locations(self.seller).exists())

    def test_confirmation_and_accuracy(self):
        for kwargs in ({"confirmed": False}, {"accuracy_m": 2}, {"country_code": "XX"}, {"source": "UNKNOWN"}, {"label": " "}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                self.confirm(self.buyer, **kwargs)
        loc = self.confirm(self.buyer, source="GPS", accuracy_m="12.34")
        self.assertEqual(loc.accuracy_m, Decimal("12.34"))

    def test_store_scope_and_duplicate(self):
        with self.assertRaises(PermissionDenied):
            self.confirm(self.other, store_id=self.store.pk)
        loc = self.confirm(self.seller, store_id=self.store.pk)
        self.assertEqual(list(scoped_locations(self.seller)), [loc])
        with self.assertRaises(ValidationError):
            self.confirm(self.seller, store_id=self.store.pk)
        self.assertFalse(scoped_locations(self.buyer).exists())

    def test_staff_scope_and_no_private_address_or_write(self):
        buyer_location = self.confirm(self.buyer)
        store_location = self.confirm(self.seller, store_id=self.store.pk)
        ops = staff("geo-ops", self.market, "MARKET_READ")
        self.assertEqual(list(scoped_locations(ops)), [store_location])
        with self.assertRaises(PermissionDenied):
            self.confirm(ops)
        foreign = Market.objects.create(name="Other market", city="Other", region="Other", country_ref=self.country)
        other_ops = staff("geo-other-ops", foreign, "MARKET_READ")
        self.assertFalse(scoped_locations(other_ops).exists())
        self.assertNotIn(buyer_location, scoped_locations(ops))
        del ops._staff_mfa
        self.assertFalse(scoped_locations(ops).exists())

    def test_database_constraints(self):
        fields = dict(kind="BUYER", owner=self.buyer, country=self.country, label="Synthetic",
                      latitude=0, longitude=0, source="PIN", confirmed_at=timezone.now())
        for overrides in ({"latitude": 91}, {"market": self.market}, {"source": "BAD"},
                          {"accuracy_m": 1}, {"owner": None}, {"label": ""}):
            with self.subTest(overrides=overrides), self.assertRaises(IntegrityError), transaction.atomic():
                GeoLocation.objects.create(**(fields | overrides))

    @override_settings(DJANGO_ENV="production")
    def test_production_disabled(self):
        with self.assertRaises(PermissionDenied):
            self.confirm(self.buyer)
        with self.assertRaises(PermissionDenied):
            scoped_locations(self.buyer)

    def test_bounds_stay_scoped_and_handle_antimeridian(self):
        from core_app.location_service import locations_in_bounds
        own = self.confirm(self.buyer, coordinate=Coordinate(0, 179.5))
        self.confirm(self.other, coordinate=Coordinate(0, -179.5))
        self.confirm(self.buyer, coordinate=Coordinate(0, 0))
        result = locations_in_bounds(self.buyer, country_code="GH", kind="BUYER",
                                    southwest=Coordinate(-1, 179), northeast=Coordinate(1, -179))
        self.assertEqual(list(result), [own])


class LocationMigrationTests(TransactionTestCase):
    def test_upgrade_preserves_legacy_location_and_refuses_erasure(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL migration qualification")
        prior = ("core_app", "0034_driver_custody")
        executor = MigrationExecutor(connection)
        executor.migrate([prior])
        try:
            old = MigrationExecutor(connection).loader.project_state([prior]).apps
            user = old.get_model("auth", "User").objects.create(username="legacy-location")
            old.get_model("core_app", "Profile").objects.create(user_id=user.pk, current_city="Adenta",
                current_latitude=Decimal("5.7"), current_longitude=Decimal("-0.1"))
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            self.assertFalse(GeoLocation.objects.exists())
            migrated = User.objects.get(pk=user.pk)
            self.assertEqual(migrated.profile.current_city, "Adenta")
            self.assertEqual(migrated.profile.current_latitude, Decimal("5.700000"))
            currency, _ = Currency.objects.get_or_create(code="GHS")
            country, _ = Country.objects.get_or_create(code="GH", defaults={"name":"Ghana","currency":currency,"timezone":"Africa/Accra"})
            GeoLocation.objects.create(kind="BUYER", owner=migrated, country=country, label="Synthetic",
                latitude=0, longitude=0, source="PIN", confirmed_at=timezone.now())
            with self.assertRaisesMessage(RuntimeError, "Retained geolocation records prevent downgrade"):
                MigrationExecutor(connection).migrate([prior])
            self.assertEqual(GeoLocation.objects.count(), 1)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
