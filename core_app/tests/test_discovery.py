from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core_app.models import CatalogProduct, Category, Market, Product, SellerProfile, SellerStore, Profile


class DiscoveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seller = SellerProfile.objects.create(user=User.objects.create_user("discovery-seller"), rating_avg=4)
        Profile.objects.filter(user=cls.seller.user).update(is_verified=True)
        cls.market = Market.objects.create(name="Central market", city="Accra", region="Greater Accra", country="GH")
        cls.other_market = Market.objects.create(name="Kejetia", city="Kumasi", region="Ashanti", country="GH")
        cls.store = SellerStore.objects.create(seller=cls.seller, market=cls.market, name="Produce shop")
        cls.other_store = SellerStore.objects.create(seller=cls.seller, market=cls.other_market, name="Ashanti shop")
        cls.category = Category.objects.create(name="Discovery produce")
        cls.catalog = CatalogProduct.objects.create(name="Tomato", code="discovery-tomato", aliases="Garden tomato; Ntoma",
            category=cls.category, unit="kg", active=True)
        cls.other_catalog = CatalogProduct.objects.create(name="Onion", code="discovery-onion", category=cls.category, unit="kg", active=True)
        cls.tomato = cls.offer("Tomatoes", catalog=cls.catalog, price="15", discount_price="8", made_in_ghana=True)
        cls.onion = cls.offer("Onions", catalog=cls.other_catalog, price="5", description="For tomato soup")
        cls.remote = cls.offer("Red tomatoes", catalog=cls.catalog, store=cls.other_store, price="6")
        cls.legacy = cls.offer("Tomato", price="2")
        cls.unavailable = cls.offer("Unavailable tomato", catalog=cls.catalog, available_qty="0.1")
        cls.inactive = cls.offer("Inactive tomato", catalog=cls.catalog, active=False)

    @classmethod
    def offer(cls, name, **kwargs):
        return Product.objects.create(seller=cls.seller, store=kwargs.pop("store", cls.store),
            category=cls.category, unit="kg", name=name, price=kwargs.pop("price", "10"),
            available_qty=kwargs.pop("available_qty", "3"), **kwargs)

    def browse(self, **params):
        return self.client.get(reverse("product_collection", args=["all"]), params)

    def location(self):
        session = self.client.session
        session.update({"current_city": "Accra", "current_region": "Greater Accra", "current_country": "GH"})
        session.save()

    def test_canonical_alias_code_and_multi_token_search(self):
        self.assertEqual(set(self.browse(q="Ntoma").context["products"]), {self.remote, self.tomato})
        self.assertEqual(set(self.browse(q="discovery-tomato").context["products"]), {self.tomato, self.remote})
        self.assertEqual(list(self.browse(q="garden Accra").context["products"]), [self.tomato])
        matches = list(self.browse(q="Tomato").context["products"])
        self.assertLess(matches.index(self.tomato), matches.index(self.onion))
        self.assertNotIn(self.unavailable, matches)
        self.assertNotIn(self.inactive, matches)

    def test_effective_decimal_price_and_combined_filters(self):
        self.assertEqual(list(self.browse(deals="1", ghana="1", verified="1", rating="4",
            min_price="8.00", max_price="8.00", unit="kg", category=self.category.pk).context["products"]), [self.tomato])
        matches = list(self.browse(sort="price-low").context["products"])
        self.assertLess(matches.index(self.legacy), matches.index(self.tomato))
        self.assertLess(matches.index(self.remote), matches.index(self.tomato))
        self.assertEqual(self.browse(rating="5").context["result_count"], 0)

    def test_invalid_filters_fail_closed_and_bounded(self):
        for params in ({"unit": "basket"}, {"market": "9"*500}, {"min_price": "NaN"},
                       {"min_price": "10", "max_price": "9"}, {"q": "word "*40}, {"rating": "6"}):
            with self.subTest(params=params):
                response = self.browse(**params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["result_count"], 0)
                self.assertTrue(response.context["filter_errors"])
        self.assertNotIn("evil", self.browse(sort="evil", page="9"*500).context["page_query"])

    def test_location_scope_direct_market_store_and_directory(self):
        self.location()
        self.assertNotIn(self.remote, self.browse().context["products"])
        self.assertIn(self.remote, self.client.get(reverse("market_detail", args=[self.other_market.pk])).context["products"])
        self.assertIn(self.remote, self.client.get(reverse("public_storefront", args=[self.other_store.pk])).context["products"])
        url = reverse("market_directory")
        self.assertEqual(list(self.client.get(url).context["products"]), [self.market])
        self.assertEqual(list(self.client.get(url, {"scope": "all", "q": "Ashanti"}).context["products"]), [self.other_market])

    def test_comparison_only_same_catalog_and_scope(self):
        url = reverse("compare_products", args=[self.catalog.pk])
        self.assertEqual(list(self.client.get(url).context["products"]), [self.remote, self.tomato])
        self.location()
        self.assertEqual(list(self.client.get(url).context["products"]), [self.tomato])
        self.assertEqual(list(self.client.get(url, {"market": self.other_market.pk}).context["products"]), [self.remote])
        self.assertEqual(self.client.get(url, {"market": "invalid"}).status_code, 404)
        CatalogProduct.objects.filter(pk=self.catalog.pk).update(active=False)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_pagination_bounded_stable_and_preserves_filters(self):
        for i in range(50):
            self.offer(f"Pagination {i}", made_in_ghana=True)
        pages = [self.browse(q="Pagination", ghana="1", sort="price-low", page=i) for i in (1, 2, 3)]
        self.assertEqual([len(p.context["products"]) for p in pages], [24, 24, 2])
        ids = [product.pk for response in pages for product in response.context["products"]]
        self.assertEqual(len(set(ids)), 50)
        self.assertContains(pages[0], 'ghana=1')
        self.assertContains(pages[0], 'rel="next"')
        self.assertEqual(pages[0].context["result_count"], 50)
        self.assertEqual(self.browse(q="Pagination", page="999").context["page"].number, 3)
