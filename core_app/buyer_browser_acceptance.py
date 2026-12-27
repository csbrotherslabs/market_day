"""Optional local C.18 browser checks, separate from the required Django suite."""
import os
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.models import Order, Profile


class BuyerBrowserAcceptance(StaticLiveServerTestCase):
    def test_account_tracking_responsive_and_support(self):
        from playwright.sync_api import sync_playwright
        buyer = User.objects.create_user(username="browser-account")
        Profile.objects.filter(user=buyer).update(role="BUYER")
        order = Order.objects.create(buyer=buyer, status="CREATED", delivery_address="Demo street",
                                     delivery_phone="123", total="15.00")
        self.client.force_login(User.objects.get(pk=buyer.pk))
        session = self.client.session
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            context = browser.new_context(service_workers="block")
            context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session.session_key, "url": self.live_server_url}])
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
            page = context.new_page()
            urls = [reverse("buyer_dashboard"), reverse("buyer_orders"), reverse("buyer_order_detail", args=[order.pk]),
                    reverse("request_cancellation", args=[order.pk])]
            for width in (320, 390, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                for theme in ("light", "dark"):
                    for url in urls:
                        with self.subTest(width=width, theme=theme, route=url):
                            page.goto(self.live_server_url + url)
                            page.evaluate("(theme) => { localStorage.setItem('marketflow-theme', theme); document.body.classList.toggle('light', theme === 'light'); }", theme)
                            self.assertTrue(page.locator(".buyer-page h1").is_visible())
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
            page.goto(self.live_server_url + reverse("request_cancellation", args=[order.pk]))
            page.get_by_label("Reason for cancellation").fill("Demo request")
            page.get_by_role("button", name="Submit cancellation request").click()
            page.wait_for_url("**/buyers/orders/*/")
            self.assertTrue(page.get_by_text("Cancellation requested.", exact=False).is_visible())
            browser.close()
        # Keep synchronous ORM reads outside Playwright's event loop.
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
