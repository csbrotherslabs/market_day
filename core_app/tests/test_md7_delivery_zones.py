"""Batch C targeted coverage; integrated PostgreSQL/browser qualification remains G."""
from decimal import Decimal
from unittest.mock import Mock
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from core_app.delivery_zones import save_zone, valid_destination
from core_app.geo import Coordinate
from core_app.geo_discovery import nearby_market_ids
from core_app.geocoding import GeocodingUnavailable
from core_app.location_service import confirm_location, address_action
from core_app.mapbox_adapter import MapboxAdapter, reserve_usage
from core_app.models import DeliveryZone, GeoLocation, MapUsageDay, Market, Order
from core_app.ordering import cart_lines, prepare_quote, place_order
from core_app.quotations import quote_token, quote_matches_order
from core_app.tests.test_cart_governance import fixtures
from core_app.tests.test_procurement_spending import staff


class GeographicCheckoutTests(TestCase):
    def setUp(self):
        self.buyer,self.product = fixtures()
        self.market = self.product.store.market
        self.other = User.objects.create_user("geo-c-other")
        self.staff = staff("geo-c-manager",self.market,"MARKET_READ","LOCATION_MANAGE")
        self.reader = staff("geo-c-reader",self.market,"MARKET_READ")
        self.center = Coordinate("5.7","-0.1")
        self.cart = {str(self.product.pk):"0.75"}
        self.zone = self.zone_save()
        self.location = self.address(self.buyer)

    def zone_save(self, actor=None, **kwargs):
        return save_zone(actor or self.staff, **(dict(market_id=self.market.pk,label="Local test zone",
            coordinate=self.center,radius_m=5000,max_accuracy_m=100,active=True) | kwargs))

    def address(self, actor, **kwargs):
        return confirm_location(actor, **(dict(coordinate=self.center,country_code="GH",label="Home",
            source="PIN",confirmed=True,address="Synthetic street") | kwargs))

    def quote(self, location_id=None):
        items, _, _, total = cart_lines(self.cart)
        return prepare_quote(self.buyer,items,total,destination_id=location_id)

    def place(self, record, location_id):
        return place_order(self.buyer,self.cart,quote_token(record),"Synthetic street","","123",
                           destination_id=location_id)

    def test_coverage_required_and_foreign_address_denied(self):
        with self.assertRaises(ValueError):
            self.quote()
        other = self.address(self.other)
        with self.assertRaises(ValueError):
            self.quote(other.pk)
        outside = self.address(self.buyer,coordinate=Coordinate("6","-0.1"))
        with self.assertRaises(ValueError):
            self.quote(outside.pk)
        poor = self.address(self.buyer,source="GPS",accuracy_m=500)
        with self.assertRaises(ValueError):
            self.quote(poor.pk)

    def test_snapshot_immutable_and_financial_terms_unchanged(self):
        record = self.quote(self.location.pk)
        order,created = self.place(record,self.location.pk)
        self.assertTrue(created)
        self.assertTrue(valid_destination(order.destination_snapshot,self.market.pk))
        self.assertTrue(quote_matches_order(record,order))
        self.assertEqual(order.delivery_fee,Decimal("15.00"))
        address_action(self.buyer,self.location.pk,self.location.revision,"delete")
        order.refresh_from_db()
        self.assertEqual(order.destination_snapshot["address"],"Synthetic street")
        self.assertTrue(quote_matches_order(record,order))
        if connection.vendor == "postgresql":
            with self.assertRaises(IntegrityError),transaction.atomic():
                Order.objects.filter(pk=order.pk).update(destination_snapshot=None)

    def test_stale_address_and_zone_revision(self):
        record = self.quote(self.location.pk)
        self.address(self.buyer,location_id=self.location.pk,revision=1,address="Changed street")
        with self.assertRaises(ValueError):
            self.place(record,self.location.pk)
        record = self.quote(self.location.pk)
        self.zone_save(zone_id=self.zone.pk,revision=1,radius_m=5500)
        with self.assertRaises(ValueError):
            self.place(record,self.location.pk)
        self.assertFalse(Order.objects.exists())
        with self.assertRaises(ValidationError):
            self.zone_save(zone_id=self.zone.pk,revision=1)

    def test_scope_and_disabled_zone_no_legacy_bypass(self):
        with self.assertRaises(PermissionDenied):
            self.zone_save(actor=self.reader)
        self.zone_save(zone_id=self.zone.pk,revision=1,active=False)
        with self.assertRaises(ValueError):
            self.quote(self.location.pk)
        with self.assertRaises(ValueError):
            self.quote()

    def test_market_discovery_only_confirmed_public_market_refs(self):
        confirm_location(self.staff,coordinate=self.center,country_code="GH",label="Market point",
                         source="PIN",confirmed=True,market_id=self.market.pk,kind="MARKET")
        self.assertEqual(nearby_market_ids(self.center),[self.market.pk])
        self.assertEqual(nearby_market_ids(Coordinate("8","-0.1")),[])
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.post(reverse("location_update"),{"latitude":"5.7","longitude":"-0.1"}).status_code,200)
        self.assertIsNone(self.client.session["current_latitude"])
        self.assertIn("md7_shopping_point",self.client.session)
        self.client.post(reverse("manual_location_update"),{"city":"Accra"})
        self.assertNotIn("md7_shopping_point",self.client.session)

    def test_checkout_requires_explicit_preview(self):
        self.client.force_login(self.buyer)
        session = self.client.session
        session["cart"] = self.cart
        session.save()
        response = self.client.get(reverse("buyer_checkout"))
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.context["quote"])
        response = self.client.post(reverse("buyer_checkout"),{"action":"preview","destination_id":self.location.pk,"delivery_phone":"123"})
        self.assertTrue(response.context["quote"])
        response = self.client.post(reverse("buyer_checkout"),{"destination_id":self.location.pk,"quote":response.context["quote"],
                                                               "delivery_phone":"123"})
        self.assertEqual(response.status_code,302)
        self.assertEqual(Order.objects.get().destination_snapshot["location_id"],self.location.pk)


class MapboxContractTests(TestCase):
    def test_mocked_direction_and_geocoding_no_network(self):
        transport = Mock(return_value={"code":"Ok","routes":[{"distance":1234.5,"duration":300.2}]})
        provider = MapboxAdapter(transport)
        estimate = provider.estimate(Coordinate("5.7","-0.1"),Coordinate("5.8","-0.2"))
        self.assertEqual(estimate.distance_m,1235)
        self.assertEqual(estimate.duration_s,300)
        self.assertIn("-0.100000,5.700000",transport.call_args.args[0])
        transport.return_value = {"features":[{"geometry":{"coordinates":[-0.1,5.7]},
            "properties":{"full_address":"Adenta, Ghana","context":{"country":{"country_code":"GH"}}}}]}
        self.assertEqual(provider.forward("Adenta",timeout=3,limit=5)[0].country_code,"GH")
        transport.return_value = {"code":"NoRoute","routes":[]}
        with self.assertRaises(GeocodingUnavailable):
            provider.estimate(Coordinate(0,0),Coordinate(1,1))

    def test_daily_shared_budget_denies_overage(self):
        reserve_usage("directions",2)
        reserve_usage("geocoding",2)
        with self.assertRaises(GeocodingUnavailable):
            reserve_usage("directions",2)
        self.assertEqual(MapUsageDay.objects.get(endpoint="all").attempts,2)
