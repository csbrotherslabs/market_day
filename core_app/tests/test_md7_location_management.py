"""Deferred Batch B acceptance tests; run with consolidated MD7.G suite."""
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from core_app.geo import Coordinate
from core_app.location_service import address_action, confirm_location, scoped_locations
from core_app.models import Country, GeoLocation, Market, SellerProfile, SellerStore
from core_app.tests.role_fixtures import fixture_role
from core_app.tests.test_procurement_spending import staff


class AddressManagementTests(TestCase):
    def setUp(self):
        self.country = Country.objects.get(pk="GH")
        self.buyer = User.objects.create_user("md7b-buyer")
        self.other = User.objects.create_user("md7b-other")
        self.market = Market.objects.create(name="Adenta reference", city="Adenta", region="Greater Accra",
            country_ref=self.country, latitude="5.7", longitude="-0.1")
        self.foreign = Market.objects.create(name="Other reference", city="Other", country_ref=self.country)
        self.seller = User.objects.create_user("md7b-seller")
        fixture_role(self.seller, "SELLER")
        seller = SellerProfile.objects.create(user=self.seller, market=self.market)
        self.store = SellerStore.objects.create(seller=seller, market=self.market, name="Test store")

    def save(self, actor, **options):
        return confirm_location(actor, **(dict(coordinate=Coordinate("5.7", "-0.1"), country_code="GH",
            label="Private test address", source="PIN", confirmed=True) | options))

    def test_default_change_stale_update_and_delete(self):
        first = self.save(self.buyer, make_default=True)
        second = self.save(self.buyer, label="Work", make_default=True)
        first.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertEqual(first.revision, 2)
        with self.assertRaises(ValidationError):
            self.save(self.buyer, location_id=first.pk, revision=1)
        address_action(self.buyer, first.pk, 2, "default")
        second.refresh_from_db()
        self.assertFalse(second.is_default)
        first.refresh_from_db()
        self.assertTrue(first.is_default)
        with self.assertRaises(PermissionDenied):
            address_action(self.other, first.pk, first.revision, "delete")
        address_action(self.buyer, first.pk, first.revision, "delete")
        self.assertFalse(GeoLocation.objects.filter(owner=self.buyer, is_default=True).exists())

    def test_database_prevents_two_defaults(self):
        first = self.save(self.buyer, make_default=True)
        second = self.save(self.buyer)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GeoLocation.objects.filter(pk=second.pk).update(is_default=True)
        first.refresh_from_db()
        self.assertTrue(first.is_default)

    def test_scoped_revision_and_operational_facility_registration(self):
        loc = self.save(self.seller, store_id=self.store.pk)
        changed = self.save(self.seller, store_id=self.store.pk, location_id=loc.pk, revision=1, label="Updated store")
        self.assertEqual(changed.revision, 2)
        self.assertEqual(changed.pk, loc.pk)
        reader = staff("md7b-reader", self.market, "MARKET_READ")
        manager = staff("md7b-manager", self.market, "MARKET_READ", "LOCATION_MANAGE")
        with self.assertRaises(PermissionDenied):
            self.save(reader, market_id=self.market.pk, kind="QA")
        with self.assertRaises(PermissionDenied):
            self.save(manager, market_id=self.foreign.pk, kind="QA")
        for kind in ("MARKET", "COLLECTION", "QA", "HUB"):
            loc = self.save(manager, market_id=self.market.pk, kind=kind)
            self.assertIn(loc, scoped_locations(reader))
        self.assertFalse(scoped_locations(self.buyer).exists())
        del manager._staff_mfa
        with self.assertRaises(PermissionDenied):
            self.save(manager, market_id=self.market.pk, kind="QA")

    def test_private_pages_and_reference_lookup(self):
        self.save(self.other, label="Other private secret")
        own = self.save(self.buyer)
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("geo_locations"))
        self.assertContains(page, own.label)
        self.assertNotContains(page, "Other private secret")
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertEqual(page.headers["Referrer-Policy"], "same-origin")
        response = self.client.post(reverse("geo_location_lookup"), {"query":"Adenta", "country":"GH"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["results"]), 1)
        self.assertNotContains(response, "Other private secret")
        reverse_lookup = self.client.post(reverse("geo_location_lookup"), {"mode":"reverse", "country":"GH",
            "latitude":"5.7", "longitude":"-0.1"})
        self.assertEqual(len(reverse_lookup.json()["results"]), 1)
        self.assertEqual(self.client.get(reverse("geo_location_lookup")).status_code, 405)
        self.assertEqual(self.client.get(reverse("geo_location_action", args=[own.pk])).status_code, 405)

    def test_form_csrf_and_confirmation(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.buyer)
        url = reverse("geo_location_new")
        response = client.get(url)
        self.assertContains(response, "Use current location")
        self.assertEqual(client.post(url, {}).status_code, 403)
        token = client.cookies["csrftoken"].value
        values = {"kind":"BUYER", "country_code":"GH", "label":"Home", "latitude":"5.7",
                  "longitude":"-0.1", "source":"PIN", "csrfmiddlewaretoken":token}
        self.assertEqual(client.post(url, values).status_code, 200)
        self.assertFalse(GeoLocation.objects.filter(owner=self.buyer).exists())
        self.assertEqual(client.post(url, values | {"confirmed":"on","make_default":"on"},HTTP_ORIGIN="null").status_code,403)
        self.assertFalse(GeoLocation.objects.filter(owner=self.buyer).exists())
        self.assertEqual(client.post(url, values | {"confirmed":"on","make_default":"on"}).status_code, 302)
        self.assertTrue(GeoLocation.objects.get(owner=self.buyer).is_default)

    @override_settings(DJANGO_ENV="production")
    def test_production_gate(self):
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse("geo_locations")).status_code, 403)
