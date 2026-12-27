"""C.24 optional Chromium acceptance of account recovery and logout."""
import os
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse


class ReleaseBrowserAcceptance(StaticLiveServerTestCase):
    def test_recovery_and_signout_responsive(self):
        from playwright.sync_api import expect, sync_playwright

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
                toggle = page.locator("#profileMenuToggle")
                panel = page.locator("#profileMenu")
                toggle.click()
                # The initially inert drawer leaves the accessibility tree until
                # Chromium processes the opened state. Wait for the actual
                # accessible button rather than taking an immediate snapshot.
                expect(toggle).to_have_attribute("aria-expanded", "true")
                expect(panel).to_be_visible()
                self.assertFalse(panel.evaluate("(el) => el.inert"))
                signout = panel.get_by_role("button", name="Sign Out", exact=True)
                expect(signout).to_be_visible()
                signout.scroll_into_view_if_needed()
                self.assertGreaterEqual(signout.bounding_box()["height"], 44)
                signout.click()
                page.wait_for_url(self.live_server_url + reverse("login"))
                page.goto(self.live_server_url + reverse("profile"))
                self.assertEqual(urlsplit(page.url).path, reverse("login"))
                context.close()
            finally:
                browser.close()

    def test_identity_registration_and_email_login(self):
        from playwright.sync_api import expect, sync_playwright

        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                context = browser.new_context(viewport={"width": 320, "height": 900}, service_workers="block")
                context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url + "/") else route.abort())
                page = context.new_page()
                page.goto(self.live_server_url + reverse("register"))
                for theme in ("light", "dark"):
                    page.evaluate("(theme) => localStorage.setItem('marketflow-theme', theme)", theme)
                    page.reload()
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 321)
                    expect(page.get_by_role("button", name="Create account")).to_be_visible()
                for field, value in (
                    ("first_name", "Demo"), ("username", "browser-identity"),
                    ("email", "Browser@Example.invalid"), ("password", "Local-only!Password-2026"),
                    ("confirm_password", "bad-confirmation"),
                ):
                    page.locator(f'[name="{field}"]').fill(value)
                page.get_by_role("button", name="Create account").click()
                expect(page.get_by_role("alert")).to_contain_text("Passwords do not match")
                # A POST navigation can expose the alert before the new document
                # finishes loading its responsive CSS. Measure the rendered page.
                page.wait_for_load_state("load")
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 321)
                page.locator('[name="password"]').fill("Local-only!Password-2026")
                page.locator('[name="confirm_password"]').fill("Local-only!Password-2026")
                page.get_by_role("button", name="Create account").click()
                page.wait_for_url(self.live_server_url + reverse("home"))
                context.clear_cookies()
                page.goto(self.live_server_url + reverse("login"))
                page.locator('[name="username"]').fill("BROWSER@EXAMPLE.INVALID")
                page.locator('[name="password"]').fill("Local-only!Password-2026")
                page.get_by_role("button", name="Sign in", exact=True).click()
                page.wait_for_url(self.live_server_url + reverse("home"))
                context.close()
            finally:
                browser.close()
        self.assertEqual(User.objects.get(username="browser-identity").email, "browser@example.invalid")

    def test_verified_email_account_experience(self):
        from django.core import mail
        from django.test import override_settings
        from playwright.sync_api import expect, sync_playwright

        user = User.objects.create_user("browser-verify", email="browser-verify@example.invalid", password="Synthetic!Browser-2026")
        self.client.force_login(user)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                context = browser.new_context(viewport={"width":320,"height":900}, service_workers="block")
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":self.client.session.session_key,"url":self.live_server_url}])
                page = context.new_page()
                page.goto(self.live_server_url + reverse("profile"))
                for theme in ("light", "dark"):
                    page.evaluate("(theme) => localStorage.setItem('marketflow-theme',theme)", theme)
                    page.reload()
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),321)
                    expect(page.get_by_text("Not verified", exact=True)).to_be_visible()
                page.get_by_role("button",name="Send verification link").click()
                page.wait_for_url(self.live_server_url + reverse("profile"))
                link = next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("http"))
                page.goto(link)
                page.wait_for_url(self.live_server_url + reverse("email_challenge_confirm"))
                expect(page.get_by_role("button", name="Confirm email")).to_be_visible()
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),321)
                page.get_by_role("button",name="Confirm email").click()
                page.wait_for_url(self.live_server_url + reverse("profile"))
                expect(page.get_by_text("Verified",exact=True)).to_be_visible()
                context.clear_cookies()
                page.goto(self.live_server_url + reverse("password_reset"))
                page.get_by_label("Email address").fill(user.email)
                page.get_by_role("button", name="Send reset link").click()
                page.wait_for_url(self.live_server_url + reverse("password_reset_done"))
                reset_link = next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("http"))
                page.goto(reset_link)
                expect(page.get_by_role("button", name="Save password")).to_be_visible()
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),321)
                page.locator('[name="new_password1"]').fill("New!Browser-2026-Password")
                page.locator('[name="new_password2"]').fill("New!Browser-2026-Password")
                page.get_by_role("button", name="Save password").click()
                page.wait_for_url(self.live_server_url + reverse("password_reset_complete"))
                context.close()
            finally:
                browser.close()
        user.profile.refresh_from_db()
        self.assertIsNotNone(user.profile.email_verified_at)
        user.refresh_from_db()
        self.assertTrue(user.check_password("New!Browser-2026-Password"))

    def test_grant_context_switch_and_revocation(self):
        from playwright.sync_api import expect, sync_playwright
        from core_app.grants import provision_development_grant, change_grant

        user = User.objects.create_user("browser-grants")
        grant = provision_development_grant(user, "SELLER", audit=False)
        self.client.force_login(user)
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                context = browser.new_context(viewport={"width": 320, "height": 900}, service_workers="block")
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":self.client.session.session_key,"url":self.live_server_url}])
                page = context.new_page()
                page.goto(self.live_server_url + reverse("profile"))
                select = page.get_by_role("combobox", name="Workspace", exact=True)
                for theme in ("light", "dark"):
                    page.evaluate("(theme) => localStorage.setItem('marketflow-theme',theme)", theme)
                    page.reload()
                    expect(select).to_be_visible()
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),321)
                    self.assertCountEqual(select.locator("option").evaluate_all("(opts)=>opts.map(o=>o.value)"), ["BUYER", "SELLER"])
                select.select_option("BUYER")
                page.get_by_role("button", name="Switch workspace").click()
                page.wait_for_url(self.live_server_url + reverse("profile"))
                expect(select).to_have_value("BUYER")
                page.goto(self.live_server_url + reverse("seller_dashboard"))
                self.assertEqual(urlsplit(page.url).path, reverse("home"))
                page.goto(self.live_server_url + reverse("profile"))
                select.select_option("SELLER")
                page.get_by_role("button", name="Switch workspace").click()
                page.wait_for_url(self.live_server_url + reverse("profile"))
                expect(select).to_have_value("SELLER")
                page.goto(self.live_server_url + reverse("seller_dashboard"))
                self.assertEqual(urlsplit(page.url).path, reverse("seller_dashboard"))
                context.close()
            finally:
                browser.close()
        change_grant(grant.pk, "REVOKED", development=True)
        self.assertEqual(self.client.get(reverse("seller_dashboard")).status_code, 302)

    def test_personnel_application_and_review_responsive(self):
        from playwright.sync_api import expect, sync_playwright
        from core_app.tests.test_personnel import candidate
        from core_app.models import Market, PersonnelApplication
        from core_app.grants import provision_development_grant

        user = candidate("browser-applicant")
        reviewer = candidate("browser-reviewer")
        market = Market.objects.create(name="Browser market", city="Accra", region="Accra")
        provision_development_grant(reviewer, "PERSONNEL_REVIEWER", market=market)
        self.client.force_login(user)
        user_session = self.client.session.session_key
        from django.test import Client
        reviewer_client = Client()
        reviewer_client.force_login(reviewer)
        reviewer_session = reviewer_client.session.session_key
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block", reduced_motion="reduce")
                context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url + "/") else route.abort())
                context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": user_session, "url": self.live_server_url}])
                page = context.new_page()
                url = self.live_server_url + reverse("personnel_applications")
                page.goto(url)
                for width in (320, 390, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    for theme in ("light", "dark"):
                        page.evaluate("(theme) => localStorage.setItem('marketflow-theme',theme)", theme)
                        page.goto(url)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                        expect(page.get_by_role("button", name="Submit application")).to_be_visible()
                page.get_by_label("Role").select_option("SELLER")
                page.get_by_label("Market:", exact=True).select_option(str(market.pk))
                page.get_by_role("button", name="Submit application").click()
                expect(page.get_by_text("Awaiting review", exact=True)).to_be_visible()
                context.clear_cookies()
                context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": reviewer_session, "url": self.live_server_url}])
                url = self.live_server_url + reverse("personnel_review")
                for width in (320, 390, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    for theme in ("light", "dark"):
                        page.evaluate("(theme) => localStorage.setItem('marketflow-theme',theme)", theme)
                        page.goto(url)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                        expect(page.get_by_role("button", name="Approve", exact=True)).to_be_visible()
                page.get_by_label("Decision reason").select_option("CHECKS_PASSED")
                page.get_by_role("button", name="Approve", exact=True).click()
                expect(page.get_by_text("Personnel decision recorded.")).to_be_visible()
            finally:
                browser.close()
        self.assertEqual(PersonnelApplication.objects.get(user=user).grant.status, "ACTIVE")
