"""Synthetic live-server checks. Block all non-local requests."""

import os
from concurrent.futures import ThreadPoolExecutor
from django.db import connections
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from core_app import test_md10_briefings as e


@override_settings(**e.MOCK_SETTINGS)
class MarketBrowser(e.EditionMixin, StaticLiveServerTestCase):
    def test_private_workspaces(self):
        from playwright.sync_api import sync_playwright, expect

        self.issue()
        with ThreadPoolExecutor(max_workers=1) as pool, sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True, executable_path=os.environ.get("MD1_CHROMIUM_EXECUTABLE")
            )
            try:
                for actor, desk, heading in [
                    (self.buyer, None, "Market intelligence"),
                    (self.collector, "collection", "Visit planner"),
                    (self.verifier, "review", "Verification desk"),
                    (self.publisher, "release", "Publication desk"),
                    (self.admin, "command", "Intelligence command center"),
                ]:
                    path, session = pool.submit(self.session_path, actor, desk).result()
                    context = browser.new_context(
                        service_workers="block", reduced_motion="reduce"
                    )
                    context.route(
                        "**/*",
                        lambda r: (
                            r.continue_()
                            if r.request.url.startswith(self.live_server_url + "/")
                            else r.abort()
                        ),
                    )
                    context.add_cookies(
                        [
                            dict(
                                name=settings.SESSION_COOKIE_NAME,
                                value=session,
                                url=self.live_server_url,
                            )
                        ]
                    )
                    page = context.new_page()
                    response = page.goto(self.live_server_url + path)
                    self.assertEqual(response.status, 200)
                    self.assertIn("no-store", response.headers["cache-control"])
                    expect(page.locator("h1")).to_have_text(heading)
                    for width in (320, 390, 768, 1440):
                        page.set_viewport_size({"width": width, "height": 900})
                        for theme in ("dark", "light"):
                            page.emulate_media(color_scheme=theme)
                            self.assertTrue(
                                page.evaluate(
                                    "document.documentElement.scrollWidth <= innerWidth"
                                )
                            )
                            self.assertTrue(
                                page.evaluate(
                                    "getComputedStyle(document.querySelector('main')).display==='grid'"
                                )
                            )
                    if not desk:
                        page.get_by_role(
                            "link", name=self.catalog.name, exact=True
                        ).click()
                        expect(page.locator("main")).to_contain_text("GHS 11.40")
                        pool.submit(self.withdraw).result()
                        page.reload()
                        expect(page.locator("main")).not_to_contain_text("GHS 11.40")
                    context.close()
            finally:
                browser.close()

    def session_path(self, actor, desk):
        try:
            if desk:
                self.login(actor)
                path = reverse("price_desk", args=[self.mid, desk])
            else:
                self.session_for(actor, "BUYER")
                path = reverse("price_center")
            return path, self.client.session.session_key
        finally:
            connections.close_all()

    def withdraw(self):
        try:
            e.decide(self.publisher, self.mid, self.snap, "withdraw")
        finally:
            connections.close_all()
