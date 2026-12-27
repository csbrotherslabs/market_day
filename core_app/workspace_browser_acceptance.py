"""Optional Chromium qualification; run separately from core_app.tests."""
import os

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse

from core_app.tests.role_fixtures import fixture_role
from core_app.models import DriverProfile, Market, Profile, QAProfile, SellerProfile, SellerStore, Product


class IntegratedBrowserAcceptance(StaticLiveServerTestCase):
    def test_workspace_navigation_themes_and_offline(self):
        from playwright.sync_api import sync_playwright

        market = Market.objects.create(name="Demo market", city="Accra", region="Greater Accra", country="GH")
        actors = {}
        for role, route in (("BUYER", "buyer_dashboard"), ("SELLER", "seller_dashboard"),
                            ("QA", "qa_dashboard"), ("DRIVER", "driver_dashboard"), ("ADMIN_STAFF", "admin_dashboard")):
            user = User.objects.create_user(username=f"browser-{role.lower()}")
            fixture_role(user, role)
            Profile.objects.filter(user=user).update(current_city="Accra", current_region="Greater Accra")
            if role == "SELLER":
                seller = SellerProfile.objects.create(user=user, market=market)
                store = SellerStore.objects.create(seller=seller, market=market, name="Demo produce")
                Product.objects.create(seller=seller, store=store, name="Tomatoes", unit="kg", price="10.02", available_qty="4")
            elif role == "QA":
                QAProfile.objects.create(user=user, region=market.region)
            elif role == "DRIVER":
                DriverProfile.objects.create(user=user)
            self.client.force_login(User.objects.get(pk=user.pk))
            actors[role] = (route, self.client.session.session_key)
            # New independent client/session for each role.
            self.client = self.client_class()

        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            try:
                for role, (route, session) in actors.items():
                    context = browser.new_context(service_workers="block", reduced_motion="reduce")
                    context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": self.live_server_url}])
                    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
                    page = context.new_page()
                    for width in (320, 390, 768, 1024, 1440):
                        page.set_viewport_size({"width": width, "height": 900})
                        for theme in ("light", "dark"):
                            for url in (reverse("home"), reverse("product_collection", args=["all"]), reverse(route)):
                                with self.subTest(role=role, width=width, theme=theme, path=url):
                                    if page.url == "about:blank":
                                        page.goto(self.live_server_url + url)
                                    page.evaluate("(theme) => {localStorage.setItem('marketflow-theme',theme);}", theme)
                                    page.goto(self.live_server_url + url)
                                    self.assertEqual(page.locator("body").evaluate("(el) => el.classList.contains('light')"), theme == "light")
                                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                                    self.assertTrue(page.locator("#mainContent").is_visible())
                                    # Wider system fonts must not push role navigation past the viewport.
                                    if width == 320 and url in (reverse("home"), reverse("product_collection", args=["all"])):
                                        style = page.add_style_tag(content=".public-market .public-bottom-nav a {font-size:13px !important}")
                                        try:
                                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width + 1)
                                            self.assertTrue(page.locator(".public-bottom-nav a").evaluate_all(
                                                "(links) => links.every(a => a.clientWidth >= 44 && a.clientHeight >= 44 && a.scrollWidth <= a.clientWidth + 1)"
                                            ))
                                        finally:
                                            style.evaluate("(el) => el.remove()")
                    page.set_viewport_size({"width": 390, "height": 844})
                    page.goto(self.live_server_url + reverse("home"))
                    page.locator(f'.public-bottom-nav a[href="{reverse(route)}"]').click()
                    page.wait_for_url(self.live_server_url + reverse(route))
                    sidebar = page.locator("#mobileSidebar")
                    self.assertTrue(sidebar.evaluate("(el) => el.inert"))
                    page.locator("#collapseBtn").click()
                    self.assertFalse(sidebar.evaluate("(el) => el.inert"))
                    self.assertEqual(page.locator("#collapseBtn").get_attribute("aria-expanded"), "true")
                    page.keyboard.press("Shift+Tab")
                    self.assertTrue(sidebar.evaluate("(el) => el.contains(document.activeElement)"))
                    page.keyboard.press("Escape")
                    self.assertTrue(sidebar.evaluate("(el) => el.inert"))
                    self.assertEqual(page.evaluate("document.activeElement.id"), "collapseBtn")
                    page.locator("#profileMenuToggle").click()
                    self.assertEqual(page.locator("#profileMenuToggle").get_attribute("aria-expanded"), "true")
                    page.keyboard.press("Escape")
                    self.assertTrue(page.locator("#profileMenu").evaluate("(el) => el.inert"))
                    self.assertEqual(page.evaluate("document.activeElement.id"), "profileMenuToggle")
                    context.close()

                context = browser.new_context()
                route, session = actors["BUYER"]
                context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": self.live_server_url}])
                page = context.new_page()
                page.goto(self.live_server_url + reverse(route))
                page.evaluate("navigator.serviceWorker.ready")
                page.reload()
                page.wait_for_function("navigator.serviceWorker.controller !== null")
                self.assertEqual(page.evaluate("""async () => {
                    const keys = await caches.keys();
                    return (await Promise.all(keys.map(async k => (await (await caches.open(k)).keys()).map(r => new URL(r.url).pathname)))).flat().sort();
                }"""), ["/pwa/offline/"])
                context.set_offline(True)
                page.wait_for_function("navigator.onLine === false")
                self.assertTrue(page.evaluate("""() => {
                    const form = document.createElement('form');
                    form.method = 'post'; document.body.append(form);
                    return !form.dispatchEvent(new Event('submit', {bubbles:true,cancelable:true}));
                }"""))
                self.assertTrue(page.get_by_text("Nothing was submitted", exact=False).is_visible())
                page.goto(self.live_server_url + reverse("buyer_orders"))
                self.assertTrue(page.get_by_role("heading", name="You're offline").is_visible())
                self.assertNotIn("browser-buyer", page.locator("body").inner_text())
                context.set_offline(False)
                page.get_by_role("link", name="Return to marketplace").click()
                page.wait_for_url(self.live_server_url + "/")
                self.assertTrue(page.locator(".public-main").is_visible())
                context.close()
            finally:
                browser.close()
