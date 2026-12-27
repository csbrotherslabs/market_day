import os
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from core_app.test_md11_tools import CONFIG


@override_settings(**CONFIG)
class LumiBrowser(StaticLiveServerTestCase):
    def test_layouts(self):
        from playwright.sync_api import sync_playwright

        self.client.force_login(User.objects.create_user("lumi-browser"))
        cookie = self.client.session.session_key
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ.get("MD1_CHROMIUM_EXECUTABLE")
            )
            ctx = browser.new_context(service_workers="block")
            ctx.add_cookies(
                [
                    dict(
                        name=settings.SESSION_COOKIE_NAME,
                        value=cookie,
                        url=self.live_server_url,
                    )
                ]
            )
            ctx.route(
                "**/*",
                lambda r: (
                    r.continue_()
                    if r.request.url.startswith(self.live_server_url)
                    else r.abort()
                ),
            )
            page = ctx.new_page()
            page.set_default_timeout(4000)
            page.goto(self.live_server_url + reverse("buyer_dashboard"))
            page.click("#askLumi")
            page.click('[data-topic="Shopping list"]')
            page.wait_for_selector("#lumi article img")
            page.click("[data-toggle=nav]")
            page.fill("#lumi input[type=search]", "missing")
            self.assertFalse(page.locator("[data-chat]").first.is_visible())
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#lumiDock").is_visible())
            page.click("#lumi .expand")
            page.wait_for_url("**/assistant/?chat=*")
            for width in (320, 390, 768, 1024, 1440):
                page.set_viewport_size(dict(width=width, height=800))
                page.wait_for_function(
                    "() => document.querySelector('#lumi').classList.contains('compact') === (innerWidth<1000)"
                )
                self.assertLessEqual(
                    page.evaluate("document.documentElement.scrollWidth"), width
                )
                self.assertTrue(page.locator(".compose").is_visible())
            page.route("**/assistant/", lambda route: route.abort(), times=1)
            page.click('[data-topic="Compare offers"]')
            page.get_by_text("Reload chat", exact=True).click()
            page.wait_for_selector("[data-status]:empty", state="attached")
            self.assertEqual(page.locator("article img").count(), 2)
            page.click("[data-theme-switch]")
            page.click("[data-lite]")
            self.assertFalse(page.locator("article img").first.is_visible())
            ctx.set_offline(True)
            page.wait_for_selector("text=Offline.", strict=False)
            ctx.set_offline(False)
            page.goto(self.live_server_url + reverse("buyer_dashboard"))
            page.click("#askLumi")
            page.click("#lumi [data-close]")
            self.assertTrue(
                page.locator("#askLumi").evaluate("el=>document.activeElement===el")
            )
            browser.close()
