"""Targeted MD4.D responsive grouped-order acceptance."""
import os

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse

from core_app.tests.test_seller_orders import multi_fixture, order_for


class SellerOrderBrowserAcceptance(StaticLiveServerTestCase):
    def test_grouped_order_buyer_and_scoped_seller_responsive(self):
        from playwright.sync_api import sync_playwright
        buyer, first, second, third = multi_fixture()
        order = order_for(buyer, [first, second, third])
        own_group = order.seller_orders.get(seller=first.seller)
        rival_group = order.seller_orders.get(seller=second.seller)
        buyer_client = Client()
        buyer_client.force_login(buyer)
        seller_client = Client()
        seller_client.force_login(first.seller.user)
        scopes = [
            (buyer_client.session.session_key, reverse("buyer_order_detail", args=[order.pk]), True),
            (seller_client.session.session_key, reverse("seller_order_detail", args=[order.pk]), False),
        ]
        own_label = f"Seller order #{own_group.pk}"
        rival_label = f"Seller order #{rival_group.pk}"
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                for session, url, is_buyer in scopes:
                    context = browser.new_context(service_workers="block", reduced_motion="reduce")
                    context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": self.live_server_url}])
                    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
                    page = context.new_page()
                    for width in (320, 768, 1440):
                        page.set_viewport_size({"width": width, "height": 900})
                        for theme in ("light", "dark"):
                            with self.subTest(buyer=is_buyer, width=width, theme=theme):
                                page.goto(self.live_server_url + url)
                                page.evaluate("(theme) => {localStorage.setItem('marketflow-theme',theme); document.body.classList.toggle('light',theme==='light');}", theme)
                                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                                self.assertTrue(page.get_by_text(own_label, exact=False).first.is_visible())
                                if is_buyer:
                                    self.assertTrue(page.get_by_text(rival_label, exact=False).first.is_visible())
                                    self.assertTrue(page.get_by_text("Rival secret produce", exact=True).is_visible())
                                else:
                                    self.assertEqual(page.get_by_text(rival_label, exact=False).count(), 0)
                                    self.assertEqual(page.get_by_text("Rival secret produce", exact=True).count(), 0)
                    if not is_buyer:
                        page.get_by_role("button", name="Confirm products").click()
                        page.get_by_role("button", name="Send to quality assurance").wait_for()
                        page.get_by_role("button", name="Send to quality assurance").click()
                        page.get_by_text("No preparation action required right now.").wait_for()
                    context.close()
            finally:
                browser.close()
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
        own_group.refresh_from_db()
        self.assertEqual(own_group.stage, "READY")
