"""Responsive seller commercial journey; no producer history is read on public routes."""
import os
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.models import CatalogProduct, Category, Market, Product, SellerProfile, SellerStore
from core_app.tests.role_fixtures import fixture_role


class CommercialBrowserAcceptance(StaticLiveServerTestCase):
    def test_seller_catalog_inventory_history_and_comparison(self):
        from playwright.sync_api import sync_playwright
        user = User.objects.create_user("commercial-browser")
        fixture_role(user, "SELLER")
        seller = SellerProfile.objects.create(user=user)
        market = Market.objects.create(name="Commercial browser market", city="Accra", region="Greater Accra", country="GH")
        store = SellerStore.objects.create(seller=seller, market=market, name="Browser shop")
        category = Category.objects.create(name="Browser produce")
        catalog = CatalogProduct.objects.create(name="Commercial tomato", code="commercial-browser-tomato", aliases="Ntoma",
            unit="kg", category=category, active=True)
        self.client.force_login(user)
        response = self.client.post(reverse("add_product"), {"store":store.pk,"catalog":catalog.pk,"price":"12.50",
            "discount_price":"10.25","available_qty":"3.125"})
        self.assertEqual(response.status_code, 302)
        product = Product.objects.get(seller=seller)
        session = self.client.session.session_key
        routes = [reverse("seller_dashboard"), reverse("seller_products"), reverse("add_product"),
                  reverse("edit_product", args=[product.pk]), reverse("compare_products", args=[catalog.pk])]
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = p.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block", reduced_motion="reduce")
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session,"url":self.live_server_url}])
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
                page = context.new_page()
                page.goto(self.live_server_url+routes[0])
                for width in (320, 768, 1440):
                    page.set_viewport_size({"width":width,"height":900})
                    for theme in ("light", "dark"):
                        for route in routes:
                            page.evaluate("(theme) => localStorage.setItem('marketflow-theme', theme)", theme)
                            page.goto(self.live_server_url+route)
                            page.locator("#mainContent").wait_for(state="visible")
                            self.assertEqual(page.locator("body").evaluate("(el) => el.classList.contains('light')"), theme == "light")
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width+1,
                                                 f"{width} {theme} {route}")
                            if route == routes[2]:
                                page.locator("#catalogSearch").fill("Ntoma")
                                page.locator("#catalogSelect").select_option(str(catalog.pk))
                                self.assertIn("Minimum purchase:", page.locator("#catalogRule").inner_text())
                            if route == routes[3]:
                                self.assertEqual(page.locator("meter").count(), 3)
                                self.assertTrue(page.locator("input[name=price_revision]").count())
                            if route == routes[4]:
                                self.assertIn("10.25", page.locator(".md-compare-summary").inner_text())
                            if width == 1440 and theme == "light" and route == routes[3] and os.environ.get("MD3_SCREENSHOT_DIR"):
                                page.screenshot(path=os.path.join(os.environ["MD3_SCREENSHOT_DIR"],"commercial-edit.png"),full_page=True)
            finally:
                browser.close()
