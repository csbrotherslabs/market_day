"""Premium identity presentation, real-browser responsive and keyboard acceptance."""
import os
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app import staff_authority, staff_mfa
from core_app.models import Country, Currency, Market
from core_app.tests.test_staff_authority import account, proof


class IdentityBrowserAcceptance(StaticLiveServerTestCase):
    def test_identity_and_governance_at_five_widths_and_both_themes(self):
        from playwright.sync_api import expect, sync_playwright
        governor,second,target=account("identity-browser-governor"),account("identity-browser-second"),account("identity-browser-target")
        market=Market.objects.create(name="Identity browser market",city="Accra",region="Accra")
        currency, _ = Currency.objects.get_or_create(code="GHS", defaults={"minor_units":2})
        Country.objects.get_or_create(code="GH", defaults={"name":"Ghana","currency":currency,"timezone":"Africa/Accra"})
        staff_authority.bootstrap(governor.pk,second.pk)
        proof(governor)
        staff_authority.propose(governor,target.pk,{"action":"issue","role":"PERSONNEL_REVIEWER","scope":"MARKET","market":market.pk,"codes":[]})
        self.client.force_login(governor)
        session=self.client.session
        session[staff_mfa.SESSION]=governor._staff_mfa
        session.save()
        with sync_playwright() as playwright:
            options={"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser=playwright.chromium.launch(**options)
            try:
                context=browser.new_context(service_workers="block",reduced_motion="reduce")
                context.route("**/*",lambda route: route.continue_() if route.request.url.startswith(self.live_server_url+"/") else route.abort())
                page=context.new_page()
                login=self.live_server_url+reverse("login")
                page.goto(login)
                for width in (320,390,768,1024,1440):
                    page.set_viewport_size({"width":width,"height":900})
                    for theme in ("light","dark"):
                        page.evaluate("(theme)=>localStorage.setItem('marketflow-theme',theme)",theme)
                        page.goto(login)
                        expect(page.get_by_role("heading",name="Welcome back")).to_be_visible()
                        self.assertEqual(page.locator("body").evaluate("(el)=>el.classList.contains('light')"),theme=="light")
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
                        self.assertGreaterEqual(page.get_by_role("button",name="Sign in",exact=True).bounding_box()["height"],44)
                page.keyboard.press("Tab")
                expect(page.get_by_role("link",name="Skip to content")).to_be_focused()
                page.keyboard.press("Enter")
                expect(page.locator("#mainContent")).to_be_focused()
                if os.environ.get("MD2_IDENTITY_SCREENSHOT_DIR"):
                    page.screenshot(path=os.path.join(os.environ["MD2_IDENTITY_SCREENSHOT_DIR"],"login-desktop.png"),full_page=True)
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session.session_key,"url":self.live_server_url}])
                for width in (320,390,768,1024,1440):
                    page.set_viewport_size({"width":width,"height":900})
                    for theme in ("light","dark"):
                        page.evaluate("(theme)=>localStorage.setItem('marketflow-theme',theme)",theme)
                        for route,query,heading in (("profile","","My Account"),("profile","?view=settings","Account Settings"),
                                                     ("account_access","","My access"),("staff_governance","","Staff access governance"),
                                                     ("staff_governance","?section=proposals","Staff access governance"),("staff_governance","?section=audit","Staff access governance")):
                            page.goto(self.live_server_url+reverse(route)+query)
                            with self.subTest(width=width,theme=theme,route=route+query):
                                expect(page.get_by_role("heading",name=heading,exact=True)).to_be_visible()
                                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
                                self.assertEqual(page.locator("body").evaluate("(el)=>el.classList.contains('light')"),theme=="light")
                        if os.environ.get("MD2_IDENTITY_SCREENSHOT_DIR") and (width,theme) in ((390,"light"),(1440,"dark")):
                            page.goto(self.live_server_url+reverse("profile"))
                            page.screenshot(path=os.path.join(os.environ["MD2_IDENTITY_SCREENSHOT_DIR"],f"profile-{width}-{theme}.png"),full_page=True)
                            page.goto(self.live_server_url+reverse("staff_governance"))
                            page.screenshot(path=os.path.join(os.environ["MD2_IDENTITY_SCREENSHOT_DIR"],f"governance-{width}-{theme}.png"),full_page=True)
                page.get_by_role("link",name="Authority proposals").click()
                expect(page.get_by_text("Issue grant · identity-browser-target")).to_be_visible()
                expect(page.get_by_role("button",name="Approve",exact=True)).to_have_count(0)
            finally:
                browser.close()
