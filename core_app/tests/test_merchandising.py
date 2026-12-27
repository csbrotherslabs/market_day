from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from core_app.models import Market, Product, SellerProfile, SellerStore

class MerchandisingTests(TestCase):
    def setUp(self):
        for city, region in [('Accra','Greater Accra'),('Kumasi','Ashanti')]:
            market = Market.objects.create(name=city, city=city, region=region, country='Ghana')
            seller = SellerProfile.objects.create(user=User.objects.create_user(username=city), market=market)
            store = SellerStore.objects.create(seller=seller, market=market, name=city+' store')
            Product.objects.create(seller=seller, store=store, name=city+' tomatoes', price=18, unit='kg', available_qty=5)
            Product.objects.create(seller=seller, store=store, name=city+' unavailable', price=18, available_qty=0)

    def test_discovery_and_daily(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(len(response.context['daily_products']), 2)
        self.assertContains(response, 'Market Day picks')
        self.assertNotContains(response, 'Accra unavailable')
        self.assertEqual(self.client.get(reverse('product_collection', args=['daily'])).status_code, 200)

    def test_location_isolation_and_search(self):
        session = self.client.session
        session['current_city'] = 'Accra'
        session['current_region'] = 'Greater Accra'
        session['current_country'] = 'Ghana'
        session.save()
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'Accra tomatoes')
        self.assertNotContains(response, 'Kumasi tomatoes')
        response = self.client.get(reverse('product_collection', args=['all']), {'q':'Kumasi'})
        self.assertEqual(len(response.context['products']), 0)
        session['current_city'] = 'Unknown'
        session.save()
        self.assertEqual(len(self.client.get(reverse('home')).context['daily_products']), 0)



class SeededMarketplaceBudgetTests(TestCase):
    def test_full_demo_inventory_stays_within_existing_budgets(self):
        from io import StringIO
        from unittest.mock import patch
        from django.core.management import call_command
        from django.test import override_settings

        # Transactional tests may have flushed the migration-seeded country in a reused test DB.
        from core_app.models import Country, Currency
        currency, _ = Currency.objects.get_or_create(code="GHS", defaults={"minor_units": 2})
        Country.objects.get_or_create(code="GH", defaults={
            "name": "Ghana", "currency": currency, "timezone": "Africa/Accra",
        })
        output = StringIO()
        with patch.dict("os.environ", {"DJANGO_ENV": "development"}), override_settings(DJANGO_ENV="development", DEBUG=True):
            call_command("seed_marketplace_demo", confirm_demo_database=True, stdout=output)
            self.assertEqual(Product.objects.count(), 48)
            call_command("marketplace_acceptance", enforce_demo_budget=True, stdout=output)
        self.assertIn("Marketplace demo budgets passed", output.getvalue())
