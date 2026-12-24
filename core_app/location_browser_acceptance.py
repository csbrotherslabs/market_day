"""Opt-in MD7.G browser acceptance for private location selector."""
import os
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from core_app.models import Country, Currency, Market


class LocationBrowserAcceptance(StaticLiveServerTestCase):
    def test_responsive_gps_search_keyboard_and_save(self):
        from playwright.sync_api import sync_playwright
        buyer = User.objects.create_user("md7b-browser-buyer")
        currency, _ = Currency.objects.get_or_create(code="GHS", defaults={"minor_units":2})
        country, _ = Country.objects.get_or_create(code="GH", defaults={"name":"Ghana","currency":currency,"timezone":"Africa/Accra"})
        Market.objects.create(name="Adenta reference", city="Adenta", region="Greater Accra",
                              country_ref=country, latitude="5.7", longitude="-0.1")
        self.client.force_login(buyer)
        session = self.client.session
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = p.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block", permissions=["geolocation"],
                                              geolocation={"latitude":5.7,"longitude":-0.1,"accuracy":12})
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session.session_key,"url":self.live_server_url}])
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
                page = context.new_page()
                for width in (320, 390, 768, 1440):
                    page.set_viewport_size({"width":width,"height":900})
                    for theme in ("light","dark"):
                        page.goto(self.live_server_url + reverse("geo_location_new"))
                        page.evaluate("(theme)=>document.body.classList.toggle('light',theme==='light')",theme)
                        self.assertTrue(page.get_by_role("button",name="Use current location").is_visible())
                        self.assertEqual(page.locator("#id_latitude").input_value(),"")
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1,
                            page.evaluate("""() => [...document.querySelectorAll('*')].filter(e=>e.scrollWidth>e.clientWidth+2 && getComputedStyle(e).visibility==='visible' && !e.closest('.hidden'))
                                .slice(0,30).map(e=>[e.tagName,e.id,e.className.toString(),e.scrollWidth,e.clientWidth,Math.round(e.getBoundingClientRect().right)])"""))
                page.get_by_role("button",name="Use current location").click()
                page.wait_for_function("document.querySelector('#id_source').value === 'GPS'")
                self.assertEqual(page.locator("#id_accuracy_m").input_value(),"12.00")
                page.locator("#geo-map").focus()
                page.keyboard.press("ArrowUp")
                self.assertEqual(page.locator("#id_source").input_value(),"PIN")
                self.assertEqual(page.locator("#id_accuracy_m").input_value(),"")
                page.locator("#geo-search").fill("Adenta")
                page.locator("#geo-find").click()
                page.get_by_role("button",name="Select reference point:",exact=False).click()
                self.assertEqual(page.locator("#id_city").input_value(),"Adenta")
                point = page.locator("#id_latitude").input_value()
                page.locator("#geo-reverse").click()
                page.get_by_role("button",name="Use place details only:",exact=False).click()
                self.assertEqual(page.locator("#id_latitude").input_value(),point)
                page.locator("#id_label").fill("Home")
                page.locator("#id_make_default").check()
                page.locator("#id_confirmed").check()
                self.assertTrue(page.locator("#geo-form").evaluate("f=>f.checkValidity()"),
                                page.locator("#geo-form").evaluate("f=>[...f.elements].filter(e=>!e.validity?.valid).map(e=>[e.name,e.validationMessage])"))
                with page.expect_response(lambda r: r.request.method=="POST" and r.url.endswith("/account/locations/new/"),timeout=10000) as response:
                    page.get_by_role("button",name="Save confirmed location").click()
                self.assertEqual(response.value.status,302,page.locator(".errorlist").all_text_contents())
                page.wait_for_url("**/account/locations/")
                self.assertTrue(page.get_by_role("heading",name="Home",exact=True).is_visible())
            finally:
                browser.close()
