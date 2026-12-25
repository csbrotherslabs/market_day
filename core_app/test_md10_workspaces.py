from datetime import timedelta
from decimal import Decimal
from django.urls import reverse
from core_app import test_md10_briefings as e
from core_app.models import (
    CatalogProduct,
    Market,
    MarketBriefingPreference,
    RoleGrant,
    OperationalCapability,
)


class Workspaces(e.EditionFixture):
    def setUp(self):
        super().setUp()
        self.session_for(self.buyer, "BUYER")
        self.url = reverse("price_center")

    def detail(self, **args):
        return self.client.get(self.url, {"product": self.catalog.pk, **args})

    def desk(self, name, market=None):
        return self.client.get(reverse("price_desk", args=[market or self.mid, name]))

    def test_closed(self):
        with self.settings(MD10_MOCK_BRIEFINGS=False):
            self.assertEqual(self.detail().status_code, 404)
        with self.settings(DJANGO_ENV="production"):
            self.assertEqual(self.detail().status_code, 404)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.client = self.client_class()
        self.assertEqual(self.detail().status_code, 302)

    def test_edition_required(self):
        self.assertNotContains(self.detail(), "11.40")
        e.fanout(self.publisher, self.mid, hour=9)
        self.assertNotContains(self.detail(), "11.40")

    def test_center(self):
        self.issue()
        response = self.client.get(self.url, {"only": "yes", "q": "MD10"})
        self.assertContains(response, "GHS 11.40")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotContains(response, self.seller.user.username)
        self.assertContains(self.detail(), "Previous seven days")
        self.assertNotContains(self.detail(source="offer"), "11.40")
        self.assertContains(
            self.client.get(self.url, {"q": "missing"}), "No matching products"
        )

    def test_images_and_paging(self):
        CatalogProduct.objects.filter(pk=self.catalog.pk).update(
            image="catalog/private.webp"
        )
        self.assertNotContains(self.client.get(self.url), "private.webp")
        CatalogProduct.objects.filter(pk=self.catalog.pk).update(
            image="catalog/approved.webp", image_approved=True
        )
        self.assertContains(self.client.get(self.url), "approved.webp")
        for i in range(10):
            CatalogProduct.objects.create(
                category=self.catalog.category,
                code=f"x{i}",
                name=f"Extra {i}",
                unit="kg",
                active=True,
            )
        self.assertContains(self.client.get(self.url, {"q": "Extra"}), "Next")
        self.assertContains(
            self.client.get(self.url, {"q": "Extra", "page": 2}), "Previous"
        )

    def test_late_withdrawal(self):
        self.issue()
        e.decide(self.publisher, self.mid, self.snap, "withdraw")
        self.assertNotContains(self.detail(), "11.40")
        self.now += timedelta(days=1)
        self.session_for(self.buyer, "BUYER")
        self.assertNotContains(self.detail(), "11.40")

    def test_history_gap(self):
        self.issue()
        self.now += timedelta(days=2)
        self.session_for(self.buyer, "BUYER")
        response = self.detail()
        self.assertContains(response, "<meter", count=1)
        self.assertContains(response, "Unavailable", count=7)
        RoleGrant.objects.filter(user=self.publisher, role="ADMIN_STAFF").update(
            status="SUSPENDED"
        )
        self.assertNotContains(self.detail(), "<meter")

    def test_invalid_selection(self):
        other = Market.objects.create(name="Inactive", active=False)
        for args in [
            dict(compare=self.mid),
            dict(market=other.pk),
            dict(product="9" * 60),
            dict(source="procurement"),
        ]:
            self.assertEqual(self.detail(**args).status_code, 404)

    def test_comparison(self):
        self.issue()
        first = self.mid
        self.market = Market.objects.create(name="Second", country="GH")
        self.mid = self.market.pk
        self.assertContains(self.detail(compare=self.mid), "Comparison unavailable")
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
        self.groups = {}
        self.clock = self.now
        for i in range(5):
            row = self.another(20 + i, str(Decimal("6.00") + Decimal("0.1") * i))
            self.decide(row)
            self.groups[row.seller_id] = i + 1
        self.approve(self.create())
        e.fanout(self.publisher, self.mid)
        self.assertContains(self.detail(compare=self.mid), "GHS 1.00 (8.77%)")
        self.assertEqual(
            MarketBriefingPreference.objects.get(user=self.buyer).market_id, first
        )

    def test_seller(self):
        user = self.seller.user
        RoleGrant.objects.create(
            user=user, role="SELLER", scope="OWNED", source="APPROVED"
        )
        self.session_for(user, "SELLER")
        self.issue()
        self.assertNotContains(self.detail(), "11.40")
        store = e.SellerStore.objects.create(
            seller=self.seller, market=self.market, name="Test"
        )
        offer = e.Product.objects.create(
            store=store,
            seller=self.seller,
            category=self.catalog.category,
            catalog=self.catalog,
            price=10,
            unit="kg",
            available_qty=2,
            name="Test",
        )
        self.assertContains(self.detail(), "GHS 11.40")
        offer.refresh_from_db()
        self.assertEqual(offer.price, 10)

    def test_roles(self):
        for actor, name, phrase in [
            (self.admin, "command", "5 confirmed"),
            (self.verifier, "review", "0 pending"),
            (self.collector, "collection", "5 of 5 collected"),
            (self.publisher, "release", "Approved previews"),
        ]:
            self.login(actor)
            self.assertContains(self.desk(name), phrase)
            self.assertEqual(self.detail().status_code, 403)
            self.assertEqual(
                self.desk("command" if name != "command" else "release").status_code,
                403,
            )
            self.assertContains(
                self.client.get(reverse("collection_markets")), f"/desk/{name}/"
            )

    def test_scope_and_mfa(self):
        self.assertEqual(self.desk("command").status_code, 403)
        self.login(self.admin)
        self.assertEqual(
            self.desk("command", Market.objects.create(name="Other").pk).status_code,
            403,
        )
        session = self.client.session
        del session["md2_staff_mfa"]
        session.save()
        self.assertEqual(self.desk("command").status_code, 403)

    def test_scan(self):
        self.issue()
        self.login(self.admin)
        self.assertContains(self.desk("command"), "Recipient scan closed")
        self.assertNotContains(self.desk("command"), self.buyer.username)

    def test_unissued_prior_day(self):
        self.now += timedelta(days=1)
        self.session_for(self.buyer, "BUYER")
        self.clock = self.now
        for pk in self.groups:
            self.seller = type(self.seller).objects.get(pk=pk)
            self.task = self.allocate()
            self.decide(self.send(total="6.27").observation)
        self.approve(self.create())
        e.fanout(self.publisher, self.mid)
        response = self.detail()
        self.assertContains(response, "GHS 12.54")
        self.assertNotContains(response, "since yesterday")
        self.assertNotContains(response, "<meter")

    def test_visit_scope(self):
        self.seller = self.seller_for(87)
        task = self.allocate()
        self.login(self.collector)
        self.assertContains(self.desk("collection"), str(task.pk))
        self.assertContains(
            self.client.get(
                reverse("price_collection", args=[self.mid]), {"task": task.pk}
            ),
            "Submit for review",
        )
        self.login(self.verifier)
        self.assertEqual(self.desk("collection").status_code, 403)
