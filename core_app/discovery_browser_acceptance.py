"""Focused discovery browser journey at mobile and desktop sizes."""
import os
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.models import CatalogProduct, Category, Market, Product, SellerProfile, SellerStore


class DiscoveryBrowserAcceptance(StaticLiveServerTestCase):
    def test_search_compare_and_market_directory_responsive(self):
        from playwright.sync_api import sync_playwright
        seller = SellerProfile.objects.create(user=User.objects.create_user("discovery-browser"))
        market = Market.objects.create(name="Accra discovery", city="Accra", region="Greater Accra", country="GH")
        store = SellerStore.objects.create(seller=seller, market=market, name="Demo produce")
        category = Category.objects.create(name="Browser crops")
        catalog = CatalogProduct.objects.create(name="Tomato", code="browser-tomato", unit="kg", category=category, active=True)
        Product.objects.create(seller=seller, store=store, category=category, catalog=catalog, name="Red tomato",
                               unit="kg", price="12.30", discount_price="10.25", available_qty="4.5")
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = p.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block", reduced_motion="reduce")
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
                page = context.new_page()
                listing = self.live_server_url + reverse("product_collection", args=["all"])
                page.goto(listing)
                for width in (320, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    for theme in ("light", "dark"):
                        page.evaluate("(theme) => localStorage.setItem('marketflow-theme', theme)", theme)
                        page.goto(listing)
                        form = page.locator(".md-discovery-filters")
                        form.locator('input[name="q"]').fill("Tomato")
                        form.locator("summary").click()
                        form.locator('input[name="deals"]').check()
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                        form.get_by_role("button", name="Apply filters").click()
                        link = page.get_by_role("link", name="Compare offers for Red tomato")
                        link.click()
                        self.assertTrue(page.get_by_role("heading", name="Compare Tomato").is_visible())
                        quantity = page.locator(".md-compare-quantity")
                        quantity.wait_for(state="visible")
                        self.assertIn("Available: 4.500 kg", quantity.inner_text())
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                        page.goto(self.live_server_url + reverse("market_directory"))
                        self.assertTrue(page.get_by_role("heading", name="Explore markets").is_visible())
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                        page.get_by_role("link", name="Accra discovery", exact=False).click()
                        self.assertTrue(page.get_by_role("heading", name="Accra discovery").is_visible())
            finally:
                browser.close()
