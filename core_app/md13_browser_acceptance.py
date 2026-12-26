"""Responsive, private and offline checks. Only local test-server requests are allowed."""
import os
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.tests.test_cart_governance import fixtures


class RehearsalBrowser(StaticLiveServerTestCase):
    def test_responsive_and_offline(self):
        from playwright.sync_api import expect, sync_playwright
        buyer, product = fixtures()
        self.client.force_login(buyer)
        session = self.client.session
        session["cart"] = {str(product.pk): "0.75"}
        session.save()
        base = self.live_server_url
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get("MD1_CHROMIUM_EXECUTABLE"))
            context = browser.new_context(reduced_motion="reduce")
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
            context.add_cookies([dict(name=settings.SESSION_COOKIE_NAME, value=session.session_key, url=base)])
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(e.name))
            page.goto(base + reverse("home"))
            page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=12000)
            for name in ("home", "buyer_cart", "buyer_checkout"):
                page.goto(base + reverse(name))
                for width in (320, 360, 390, 412, 768, 1024, 1440):
                    page.set_viewport_size({"width": width, "height": 850})
                    for light in (True, False):
                        with self.subTest(name=name, width=width, light=light):
                            page.evaluate("v => document.body.classList.toggle('light', v)", light)
                            self.assertTrue(page.locator(".md-rehearsal").is_visible())
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width+1)
                            self.assertGreaterEqual(page.locator("[data-lite]").bounding_box()["height"], 44)
                            if width <= 700 and name != "home":
                                self.assertIn("Delivery GH₵", page.locator(".shop-checkout-action").inner_text())
            # Keyboard operation at doubled root text size with reduced motion.
            page.add_style_tag(content="html { font-size: 200% !important; }")
            button = page.get_by_role("button", name="Save data")
            button.focus()
            self.assertTrue(button.evaluate("el => document.activeElement === el"))
            page.keyboard.press("Space")
            self.assertEqual(page.get_by_role("button", name="Data saver on").get_attribute("aria-pressed"), "true")
            page.goto(base + reverse("buyer_cart"))
            self.assertEqual(page.locator("[data-lite]").get_attribute("aria-pressed"), "true")
            cached = page.evaluate("""async () => (await Promise.all((await caches.keys()).map(async k =>
                (await (await caches.open(k)).keys()).map(r => new URL(r.url).pathname)))).flat()""")
            self.assertEqual(cached, ["/pwa/offline/"])
            posts = []
            page.on("request", lambda r: posts.append(1) if r.method == "POST" else None)
            status = page.locator(".md-pwa-tools").get_by_role("status")
            context.set_offline(True)
            page.wait_for_function("!navigator.onLine")
            expect(status).to_contain_text("You are offline")
            page.locator("[data-step='1']").first.click()
            expect(status).to_contain_text("You are offline")
            context.set_offline(False)
            page.wait_for_function("navigator.onLine")
            # The network flag changes before the online event updates the live region.
            expect(status).to_have_text("Connection restored. Review your changes before submitting again.")
            expect(status).to_be_visible()
            self.assertFalse(posts)
            context.set_offline(True)
            page.goto(base + reverse("buyer_checkout"))
            self.assertIn("You're offline", page.locator("h1").inner_text())
            self.assertEqual(page.locator("form").count(), 0)
            self.assertNotIn(product.name, page.locator("body").inner_text())
            self.assertFalse(errors)
            browser.close()
