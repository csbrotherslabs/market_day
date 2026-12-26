"""Opt-in synthetic F responsive/visual acceptance; no live provider or Redis."""
import os
from unittest.mock import patch
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings, Client
from django.urls import reverse
from core_app.tests import test_md7_tracking as e
from core_app.tests.test_procurement_workspace import login
from core_app import delivery_tracking as tracking


@override_settings(MD7_TRACKING_REDIS_URL="redis://synthetic.invalid/0")
class LogisticsBrowserAcceptance(StaticLiveServerTestCase):
    def test_responsive_tracking_and_command_center(self):
        from playwright.sync_api import sync_playwright
        e.TrackingTests.setUpTestData.__func__(type(self))
        e.TrackingTests.depart(self)
        backend=e.FakeStore()
        assignment_id = self.order.deliveryassignment.pk
        with patch("core_app.delivery_tracking.store",return_value=backend):
            nonce=tracking.start(self.driver,self.order.pk,"browser",True,True)["session"]
            tracking.ingest(self.driver,self.order.pk,"browser",e.TrackingTests.sample(self,nonce))
            options={"headless":True,"args":["--no-sandbox"]}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            sessions=[]
            for user,name,heading in ((self.order.buyer,"buyer_live_tracking","Delivery location"),
                                      (self.driver,"driver_navigation","Live delivery sharing"),
                                      (self.ops,"logistics_command","Fleet and service coverage")):
                client=Client()
                login(client,user)
                url=reverse(name,args=[self.order.pk]) if name!="logistics_command" else reverse(name)+f"?market={self.order.market_id}"
                sessions.append((client.session.session_key,name,heading,url))
            with sync_playwright() as p:
                browser=p.chromium.launch(**options)
                try:
                    for session_key,name,heading,url in sessions:
                        context=browser.new_context(service_workers="block")
                        context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session_key,"url":self.live_server_url}])
                        context.route("**/*",lambda r:r.continue_() if r.request.url.startswith(self.live_server_url+"/") else r.abort())
                        page=context.new_page()
                        for width in (320,390,1440):
                            page.set_viewport_size({"width":width,"height":900})
                            page.goto(self.live_server_url+url)
                            page.get_by_role("heading",name=heading,exact=True).wait_for()
                            for theme in ("light","dark"):
                                page.evaluate("(theme)=>document.body.classList.toggle('light',theme==='light')",theme)
                                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1,(name,width,theme))
                            if name!="driver_navigation":
                                page.get_by_role("button",name="Zoom in").click()
                                page.get_by_role("button",name="Fit view").click()
                            else:
                                page.locator("#md13-driver-map .md7-map-marker").first.wait_for()
                                page.locator('[data-map-action="in"]').click()
                                page.locator('[data-map-action="reset"]').click()
                                page.goto(self.live_server_url + reverse("driver_assignment_detail",
                                          args=[assignment_id]))
                                parked = page.locator("[data-parked]")
                                self.assertTrue(page.locator("#recipient").is_disabled())
                                parked.check()
                                self.assertTrue(page.locator("#recipient").is_enabled())
                                parked.uncheck()
                                self.assertTrue(page.locator("#recipient").is_disabled())
                        context.close()
                finally:
                    browser.close()
