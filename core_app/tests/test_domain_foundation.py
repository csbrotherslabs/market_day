from core_app.tests.role_fixtures import fixture_role
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.http import Http404
from django.test import TestCase
from core_app.models import Profile, SellerProfile, Product, AuditEvent, Country, Market, Order, QAProfile
from core_app.policies import has_role, seller_products, buyer_orders, qa_orders
from core_app.services import set_seller_price

class DomainFoundationTests(TestCase):
    def actor(self, name, role):
        user = User.objects.create_user(username=name)
        fixture_role(user, role)
        return User.objects.get(pk=user.pk)

    def test_roles_and_ownership(self):
        seller = self.actor("seller", "SELLER")
        other = self.actor("other", "SELLER")
        admin = self.actor("admin", "ADMIN_STAFF")
        product = Product.objects.create(seller=SellerProfile.objects.create(user=seller), name="Tomato", price=10)
        self.assertFalse(has_role(admin, {"SELLER"}))
        self.assertFalse(seller_products(other).exists())
        self.assertEqual(seller_products(seller).get(), product)
        self.assertFalse(buyer_orders(admin).exists())
        seller.is_active = False
        self.assertFalse(has_role(seller, {"SELLER"}))

    def test_price_and_audit(self):
        seller = self.actor("seller", "SELLER")
        other = self.actor("other", "SELLER")
        product = Product.objects.create(seller=SellerProfile.objects.create(user=seller), name="Tomato", price=10)
        with self.assertRaises(Http404):
            set_seller_price(other, product.pk, "12.50", expected_revision=0)
        with self.assertRaises(ValidationError):
            set_seller_price(seller, product.pk, "NaN", expected_revision=0)
        self.assertFalse(AuditEvent.objects.exists())
        set_seller_price(seller, product.pk, "12.50", expected_revision=0)
        product.refresh_from_db()
        self.assertEqual(str(product.price), "12.50")
        self.assertEqual(AuditEvent.objects.get().actor, seller)

    def test_ghana_and_qa_scope(self):
        self.assertEqual(Country.objects.get(pk="GH").currency_id, "GHS")
        buyer = self.actor("buyer", "BUYER")
        qa = self.actor("qa", "QA")
        profile = QAProfile.objects.create(user=qa, region="Greater Accra")
        market = Market.objects.create(name="Test market", city="Accra", region="Greater Accra")
        order = Order.objects.create(buyer=buyer, market=market, status="QA_PENDING")
        Order.objects.create(buyer=buyer, status="QA_PENDING")
        self.assertEqual(list(qa_orders(qa)), [order])
        profile.active = False
        profile.save()
        qa = User.objects.get(pk=qa.pk)
        self.assertFalse(qa_orders(qa).exists())

    def test_reference_api(self):
        from django.urls import reverse
        response = self.client.get(reverse("api_country_reference"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["meta"]["version"], "v1")
        self.assertIn("GH", [row["code"] for row in response.json()["data"]])
        self.assertEqual(self.client.post(reverse("api_country_reference")).status_code, 405)

    def test_seller_workspace_rejects_admin(self):
        from django.urls import reverse
        admin = self.actor("operations", "ADMIN_STAFF")
        self.client.force_login(admin)
        self.assertRedirects(self.client.get(reverse("seller_products")), reverse("home"), fetch_redirect_response=False)

