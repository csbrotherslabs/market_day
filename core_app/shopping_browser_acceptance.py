"""Optional local browser acceptance: install Playwright, then run this module explicitly."""
import os
from decimal import Decimal
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.models import Market, Order, Product, Profile, SellerProfile, SellerStore


class ShoppingBrowserAcceptance(StaticLiveServerTestCase):
    def test_responsive_cart_and_checkout(self):
        from playwright.sync_api import sync_playwright
        buyer = User.objects.create_user(username="browser-buyer")
        Profile.objects.filter(user=buyer).update(role="BUYER", current_city="Accra", current_region="Greater Accra")
        seller = SellerProfile.objects.create(user=User.objects.create_user(username="browser-seller"))
        market = Market.objects.create(name="Demo market", city="Accra", region="Greater Accra", country="GH")
        store = SellerStore.objects.create(seller=seller, market=market, name="Fresh shop")
        product = Product.objects.create(seller=seller, store=store, name="Tomatoes", unit="kg",
            price=Decimal("12"), discount_price=Decimal("10.02"), available_qty=Decimal("4"))
        self.client.force_login(User.objects.get(pk=buyer.pk))
        session = self.client.session
        session["cart"] = {str(product.pk): "0.25"}
        session.save()
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            context = browser.new_context(service_workers="block")
            context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session.session_key, "url": self.live_server_url}])
            # Keep acceptance deterministic, no third-party CDN/geolocation requests.
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
            page = context.new_page()
            for width in (320, 390, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                for theme in ("light", "dark"):
                    for name in ("buyer_cart", "buyer_checkout"):
                        with self.subTest(width=width, theme=theme, page=name):
                            page.goto(self.live_server_url + reverse(name))
                            page.evaluate("(theme) => { localStorage.setItem('marketflow-theme', theme); document.body.classList.toggle('light', theme === 'light'); }", theme)
                            self.assertEqual(page.evaluate("document.body.classList.contains('light')"), theme == "light")
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                            action = page.locator(".shop-checkout-action .shop-primary")
                            self.assertTrue(action.is_visible())
                            action.scroll_into_view_if_needed()
                            box = action.bounding_box()
                            self.assertGreaterEqual(box["height"], 44)
                            self.assertGreaterEqual(box["x"], 0)
                            self.assertLessEqual(box["x"] + box["width"], width + 1)
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(self.live_server_url + reverse("buyer_cart"))
            page.locator('[data-step="1"]').click()
            page.wait_for_function("document.querySelector('#cart-feedback').textContent === 'Cart updated.'")
            self.assertEqual(page.locator("[name=qty]").input_value(), "0.5")
            self.assertIn("20.01", page.locator(".shop-total").inner_text())
            page.locator(".shop-checkout-action a").click()
            page.locator("#id_delivery_address").fill("Demo street")
            page.locator("[data-use-area]").click()
            self.assertEqual(page.locator("#id_delivery_area").input_value(), "Accra, Greater Accra")
            page.locator("#id_delivery_phone").fill("0240000000")
            page.locator("[data-place-order]").click()
            page.wait_for_url("**/buyers/orders/*/")
            self.assertTrue(page.get_by_role("heading", name="Order placed").is_visible())
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 391)
            for width in (320, 390, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                for theme in ("light", "dark"):
                    page.evaluate("(theme) => document.body.classList.toggle('light', theme === 'light')", theme)
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
            browser.close()
        # Playwright runs an event loop even through its synchronous API.
        # Verify persisted state only after that context has exited.
        self.assertEqual(Order.objects.get().total, Decimal("20.01"))
