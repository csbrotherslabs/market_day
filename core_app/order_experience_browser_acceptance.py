"""MD4.F native interaction and responsive order experience at five widths."""
import os
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse

from core_app.tests.test_seller_orders import multi_fixture, order_for


class OrderExperienceBrowserAcceptance(StaticLiveServerTestCase):
    def test_buyer_seller_queues_and_preparation(self):
        from playwright.sync_api import sync_playwright
        buyer, first, second, third = multi_fixture()
        order = order_for(buyer, [first, second, third])
        own_group = order.seller_orders.get(seller=first.seller)
        clients = [Client(), Client()]
        clients[0].force_login(buyer)
        clients[1].force_login(first.seller.user)
        sessions = [client.session.session_key for client in clients]
        routes = [
            (reverse("buyer_dashboard"), reverse("buyer_orders"), reverse("buyer_order_detail", args=[order.pk])),
            (reverse("seller_dashboard"), reverse("seller_orders"), reverse("seller_order_detail", args=[order.pk])),
        ]
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                for index, urls in enumerate(routes):
                    context = browser.new_context(service_workers="block", reduced_motion="reduce")
                    context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": sessions[index], "url": self.live_server_url}])
                    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
                    page = context.new_page()
                    for width in (320, 390, 768, 1024, 1440):
                        page.set_viewport_size({"width": width, "height": 900})
                        for theme in ("light", "dark"):
                            for url in urls:
                                with self.subTest(seller=bool(index), width=width, theme=theme, url=url):
                                    page.goto(self.live_server_url + url, wait_until="domcontentloaded")
                                    page.evaluate("(theme) => {localStorage.setItem('marketflow-theme',theme); document.body.classList.toggle('light',theme==='light');}", theme)
                                    self.assertTrue(page.locator(".shop-page h1").is_visible())
                                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                                    if index:
                                        self.assertEqual(page.get_by_text(second.name, exact=True).count(), 0)
                                    screenshot_dir = os.environ.get("MD4_ORDER_SCREENSHOTS")
                                    if screenshot_dir and width in (390, 1440) and url in (urls[1], urls[-1]):
                                        folder = Path(screenshot_dir)
                                        folder.mkdir(parents=True, exist_ok=True)
                                        page.screenshot(path=folder / f"{'seller' if index else 'buyer'}-{'history' if url == urls[1] else 'detail'}-{width}-{theme}.png", full_page=True)
                                    # Main cards are bounded and all actionable controls remain reachable.
                                    self.assertTrue(page.evaluate("Array.from(document.querySelectorAll('.md-order-card,.md-seller-order-card,.md-tracking-panel')).every(e=>{const r=e.getBoundingClientRect();return r.left>=-1&&r.right<=innerWidth+1})"))
                    if index:
                        page.goto(self.live_server_url + urls[1])
                        page.get_by_label("Search your orders").fill(first.name)
                        page.get_by_role("button", name="Search", exact=True).last.click()
                        page.get_by_role("link", name=f"Order #{order.pk}", exact=True).click()
                        page.get_by_role("button", name="Confirm products").click()
                        page.get_by_role("button", name="Send to quality assurance").click()
                        page.get_by_text("No preparation action required right now.").wait_for()
                    context.close()
            finally:
                browser.close()
        own_group.refresh_from_db()
        self.assertEqual(own_group.stage, "READY")
        order.refresh_from_db()
        self.assertEqual(order.status, "CREATED")
