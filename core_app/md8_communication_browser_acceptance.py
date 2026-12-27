"""Mock-only responsive communication experience in real Chromium."""
import os
from uuid import uuid4
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client, override_settings
from django.urls import reverse
from core_app.communications import support
from core_app.tests.test_md8_support_experience import F_CONFIG,fixture
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login


@override_settings(**F_CONFIG)
class MD8CommunicationBrowserAcceptance(StaticLiveServerTestCase):
    def test_identity_inbox_support_and_scoped_operations(self):
        from playwright.sync_api import sync_playwright,expect
        claim,first,market,order=fixture()
        case,_=support.open_case(claim.user,order.pk,"DELIVERY","Synthetic case message",uuid4())
        reviewer=staff("browser-support",market,"CASE_READ","CASE_DECIDE")
        sessions={}
        for label,user in (("buyer",claim.user),("seller",first.seller.user),("staff",reviewer)):
            client=Client()
            login(client,user)
            sessions[label]=client.session.session_key
        routes={
            "anonymous":[("phone_login",[],"Sign in with your phone"),("phone_register",[],"Create a phone-first account")],
            "buyer":[("communication_preferences",[],"Buyer notifications"),("support_center",[],"Customer support"),
                ("support_case",[case.pk],"Delivery question")],
            "seller":[("communication_preferences",[],"Seller notifications")],
            "staff":[("communication_command",[],"Communication command center"),("support_case",[case.pk],"Delivery question")],
        }
        with sync_playwright() as p:
            options={"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):options["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser=p.chromium.launch(**options)
            try:
                for label,pages in routes.items():
                    context=browser.new_context(service_workers="block",reduced_motion="reduce")
                    context.route("**/*",lambda route:route.continue_() if route.request.url.startswith(self.live_server_url+"/") else route.abort())
                    if label in sessions:context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":sessions[label],"url":self.live_server_url}])
                    page=context.new_page()
                    page.goto(self.live_server_url+reverse(pages[0][0],args=pages[0][1]))
                    for width in (320,390,768,1440):
                        page.set_viewport_size({"width":width,"height":900})
                        for theme in ("light","dark"):
                            page.evaluate("(theme)=>localStorage.setItem('marketflow-theme',theme)",theme)
                            for route,args,heading in pages:
                                with self.subTest(role=label,width=width,theme=theme,route=route):
                                    page.goto(self.live_server_url+reverse(route,args=args))
                                    expect(page.get_by_role("heading",name=heading,exact=True)).to_be_visible(timeout=4000)
                                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
                                    self.assertEqual(page.locator("body").evaluate("(el)=>el.classList.contains('light')"),theme=="light")
                    if label == "buyer":
                        page.locator("[data-review-message]").fill("Synthetic review")
                        button = page.get_by_role("button", name="Review reply")
                        button.click()
                        self.assertTrue(page.get_by_text("Draft only.", exact=False).is_visible())
                        page.locator("[data-review-message]").fill("Revised draft")
                        self.assertTrue(button.is_visible())
                    context.close()
            finally:browser.close()
