"""MD9.G responsive Chromium acceptance; no external network or real payments."""
import os
from datetime import timedelta
from uuid import uuid4
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app.ordering import place_order
from core_app.payments import checkout, reconciliation as rec
from core_app.payments.config import PaymentConfig
from core_app.payments.ledger import Approvals
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login


@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100))
class FinancialBrowserAcceptance(StaticLiveServerTestCase):
    def test_private_finance_and_buyer_statements(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL financial guards required")
        from playwright.sync_api import sync_playwright, expect
        buyer, *products = multi_fixture()
        cart, token = quote_order(buyer, products)
        order = place_order(buyer, cart, token, "Synthetic delivery", "", "123")[0]
        intent = order.payment_intents.get()
        approvals = Approvals(*[staff("browser-g-"+d, order.market, "FINANCE_READ","FINANCE_"+d)
            for d in ("PREPARE","REVIEW","AUTHORIZE")])
        reconciler = staff("browser-g-recon", order.market, "FINANCE_READ","FINANCE_RECONCILE")
        checkout.submit(buyer, order.pk, intent.pk, "MTN")
        checkout.verify(buyer, order.pk, intent.pk)
        checkout.post_verified(intent.pk, approvals)
        run = rec.capture(reconciler, order.market_id, timezone.now()-timedelta(days=1), timezone.now(), key=uuid4())
        finance_url = reverse("finance_command")+"?market="+str(order.market_id)+"&run="+str(run.pk)
        statements_url = reverse("financial_statements")+"?view=buyer"
        sessions = {}
        for name, actor in (("buyer", buyer), ("reviewer", approvals.reviewer), ("reconciler", reconciler)):
            client = Client()
            login(client, actor)
            sessions[name] = client.session.session_key
        with sync_playwright() as p:
            options = {"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser = p.chromium.launch(**options)
            try:
                for name, path, heading in (("buyer", statements_url, "Financial statements"),
                    ("reviewer", finance_url, "Finance command center"), ("reconciler", finance_url, "Finance command center")):
                    context = browser.new_context(service_workers="block", reduced_motion="reduce")
                    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.live_server_url+"/") else route.abort())
                    context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value":sessions[name],"url":self.live_server_url}])
                    page = context.new_page()
                    page.goto(self.live_server_url+path)
                    for width in (320,390,768,1440):
                        page.set_viewport_size({"width":width,"height":900})
                        for theme in ("light","dark"):
                            page.evaluate("(theme)=>localStorage.setItem('marketflow-theme',theme)",theme)
                            with self.subTest(role=name,width=width,theme=theme):
                                response=page.goto(self.live_server_url+path)
                                expect(page.get_by_role("heading",name=heading,exact=True)).to_be_visible(timeout=4000)
                                self.assertIn("no-store",response.headers["cache-control"])
                                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
                                self.assertEqual(page.locator("body").evaluate("(el)=>el.classList.contains('light')"),theme=="light")
                                if name == "buyer":
                                    expect(page.get_by_text("Recorded synthetic collection",exact=False)).to_be_visible()
                                else:
                                    expect(page.get_by_role("heading",name="Three-way reconciliation")).to_be_visible()
                                    self.assertEqual(page.get_by_role("button",name="Accept matched snapshot").is_visible(),name=="reviewer")
                    context.close()
                # Exercise the real worker (not merely its source) using only
                # an authenticated synthetic buyer and the local offline shell.
                context = browser.new_context(service_workers="allow", reduced_motion="reduce")
                network = {"offline": False}
                def local_network(route):
                    if network["offline"] or not route.request.url.startswith(self.live_server_url+"/"):
                        route.abort("internetdisconnected")
                    else:
                        route.continue_()
                context.route("**/*", local_network)
                context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":sessions["buyer"],"url":self.live_server_url}])
                page = context.new_page()
                payment_url=reverse("buyer_payment",args=[order.pk])
                page.goto(self.live_server_url+payment_url)
                expect(page.get_by_role("heading",name="Mobile Money payment")).to_be_visible()
                expect(page.get_by_text("Verified and recorded")).to_be_visible()
                page.evaluate("navigator.serviceWorker.register('/sw.js', {scope:'/'}).then(()=>navigator.serviceWorker.ready)")
                page.wait_for_function("navigator.serviceWorker.controller !== null",timeout=15000)
                page.goto(self.live_server_url+statements_url)
                expect(page.get_by_role("heading",name="Financial statements")).to_be_visible()
                cached = page.evaluate("async () => (await Promise.all((await caches.keys()).map(async k=> (await (await caches.open(k)).keys()).map(r=>new URL(r.url).pathname)))).flat()")
                self.assertEqual(cached,["/pwa/offline/"])
                network["offline"] = True
                context.set_offline(True)
                for path in (payment_url,statements_url):
                    page.goto(self.live_server_url+path)
                    expect(page.get_by_role("heading",name="You're offline")).to_be_visible(timeout=5000)
                    self.assertNotIn("Verified and recorded",page.locator("body").inner_text())
                    self.assertNotIn("Recorded synthetic collection",page.locator("body").inner_text())
                network["offline"] = False
                context.set_offline(False)
                page.goto(self.live_server_url+payment_url)
                expect(page.get_by_text("Verified and recorded")).to_be_visible()
                context.close()
            finally:
                browser.close()
