"""MD2.E responsive authenticator enrollment in a real browser."""
import os
import time
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.models import Market, RoleGrant, OperationalCapability, StaffMFA
from core_app.staff_mfa import otp
from core_app.tests.test_staff_authority import account, PASSWORD


class StaffBrowserAcceptance(StaticLiveServerTestCase):
    def test_authenticator_enrollment_and_access(self):
        from playwright.sync_api import expect, sync_playwright
        user=account("mfa-browser")
        market=Market.objects.create(name="MFA market",city="Accra",region="Accra")
        grant=RoleGrant.objects.create(user=user,role="ADMIN_STAFF",source="APPROVED",scope="MARKET",market=market)
        OperationalCapability.objects.create(grant=grant,code="ORDER_READ")
        self.client.force_login(user)
        with sync_playwright() as playwright:
            options={"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser=playwright.chromium.launch(**options)
            try:
                context=browser.new_context(service_workers="block",reduced_motion="reduce")
                context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url+"/") else route.abort())
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":self.client.session.session_key,"url":self.live_server_url}])
                page=context.new_page()
                url=self.live_server_url+reverse("staff_mfa")
                page.goto(self.live_server_url+reverse("admin_order_list"))
                page.wait_for_url(url)
                for width in (320,390,768,1440):
                    page.set_viewport_size({"width":width,"height":900})
                    for theme in ("light","dark"):
                        page.evaluate("(theme) => localStorage.setItem('marketflow-theme',theme)",theme)
                        page.goto(url)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
                        expect(page.get_by_role("button",name="Generate setup key")).to_be_visible()
                page.locator('input[name="password"]').fill(PASSWORD)
                page.get_by_role("button",name="Generate setup key").click()
                expect(page.get_by_role("button",name="Confirm enrollment")).to_be_visible()
                secret=page.locator("code").inner_text()
                page.locator('form').filter(has=page.get_by_role("button",name="Confirm enrollment")).locator('input[name="password"]').fill(PASSWORD)
                page.locator('input[name="code"]').fill(otp(secret,int(time.time())//30))
                page.get_by_role("button",name="Confirm enrollment").click()
                expect(page.get_by_text("Save these one-time recovery codes")).to_be_visible()
                self.assertEqual(page.locator("code").count(),8)
                page.goto(self.live_server_url+reverse("admin_order_list"))
                expect(page.get_by_role("heading",name="Order lifecycle",exact=True)).to_be_visible()
            finally:
                browser.close()
        self.assertTrue(StaffMFA.objects.filter(user=user,enabled_at__isnull=False).exists())
