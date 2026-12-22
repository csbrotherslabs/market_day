"""C.24 optional Chromium acceptance of account recovery and logout."""
import os
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse


class ReleaseBrowserAcceptance(StaticLiveServerTestCase):
    def test_recovery_and_signout_responsive(self):
        from playwright.sync_api import sync_playwright

        user = User.objects.create_user("browser-release", password="Local-test-password-2026!")
        self.client.force_login(user)
        session = self.client.session.session_key
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block", reduced_motion="reduce")
                context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url + "/") else route.abort())
                page = context.new_page()
                page.goto(self.live_server_url + reverse("password_reset"))
                for width in (320, 390, 768, 1024, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    for theme in ("light", "dark"):
                        with self.subTest(width=width, theme=theme):
                            page.evaluate("(theme) => localStorage.setItem('marketflow-theme',theme)", theme)
                            page.goto(self.live_server_url + reverse("password_reset"))
                            self.assertEqual(page.locator("body").evaluate("(el) => el.classList.contains('light')"), theme == "light")
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                            button = page.get_by_role("button", name="Send reset link")
                            self.assertTrue(button.is_visible())
                            self.assertGreaterEqual(button.bounding_box()["height"], 44)
                            self.assertTrue(page.get_by_label("Email address").is_visible())
                page.set_viewport_size({"width": 390, "height": 844})
                context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": self.live_server_url}])
                page.goto(self.live_server_url + reverse("profile"))
                page.locator("#profileMenuToggle").click()
                signout = page.get_by_role("button", name="Sign Out")
                self.assertTrue(signout.is_visible())
                self.assertGreaterEqual(signout.bounding_box()["height"], 44)
                signout.click()
                page.wait_for_url(self.live_server_url + reverse("login"))
                page.goto(self.live_server_url + reverse("profile"))
                self.assertEqual(urlsplit(page.url).path, reverse("login"))
                context.close()
            finally:
                browser.close()
