"""Targeted MD5.F responsive browser acceptance, isolated fixtures and no live funds."""
import os
from pathlib import Path
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse
from core_app import procurement_handoff as handoff
from core_app.tests.test_procurement_spending import fixture, staff
from core_app.tests.test_procurement_handoff import verified, values
from core_app.tests.test_procurement_workspace import login


class ProcurementBrowserAcceptance(StaticLiveServerTestCase):
    def test_private_workspaces_and_party_progress_responsive(self):
        from playwright.sync_api import sync_playwright
        buyer,runner,ops,approver,verifier,order,task=fixture()
        seller=task.seller_order.seller.user
        verified(runner,task,approver,verifier)
        observed=values(task)
        receiver=staff("browser-receiver-f",order.market,handoff.RECEIVE)
        routes=[
            (runner,[("worker-queue",reverse("procurement_my_tasks")),("worker-detail",reverse("procurement_task",args=[task.pk])),
                ("spending",reverse("procurement_spending_worker",args=[task.pk])),
                ("exceptions",reverse("procurement_exceptions_worker",args=[task.pk])),
                ("handoff",reverse("procurement_handoff_worker",args=[task.pk]))]),
            (ops,[("ops-queue",reverse("procurement_dispatch")),("ops-detail",reverse("procurement_dispatch_task",args=[task.pk]))]),
            (buyer,[("buyer",reverse("buyer_order_detail",args=[order.pk]))]),
            (seller,[("seller",reverse("seller_order_detail",args=[order.pk]))]),
        ]
        sessions=[]
        for user,urls in routes:
            client=Client()
            login(client,user)
            sessions.append((client.session.session_key,urls))
        client=Client();login(client,receiver)
        receiver_session=client.session.session_key
        with sync_playwright() as playwright:
            opts={"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                opts["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser=playwright.chromium.launch(**opts)
            def make_context(session):
                ctx=browser.new_context(service_workers="block",reduced_motion="reduce")
                ctx.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session,"url":self.live_server_url}])
                ctx.route("**/*",lambda route:route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
                return ctx
            try:
                for session,urls in sessions:
                    ctx=make_context(session);page=ctx.new_page()
                    for width in (320,390,768,1440):
                        page.set_viewport_size({"width":width,"height":900})
                        for theme in ("light","dark"):
                            for label,url in urls:
                                with self.subTest(width=width,theme=theme,route=label):
                                    page.goto(self.live_server_url+url,wait_until="domcontentloaded")
                                    page.evaluate("(theme)=>{localStorage.setItem('marketflow-theme',theme);document.body.classList.toggle('light',theme==='light');}",theme)
                                    self.assertTrue(page.locator(".shop-page h1").is_visible())
                                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
                                    self.assertTrue(page.evaluate("Array.from(document.querySelectorAll('.proc-panel,.proc-metric,.md-procurement-progress')).every(e=>{const r=e.getBoundingClientRect();return r.left>=-1&&r.right<=innerWidth+1})"))
                                    target=os.environ.get("MD5F_SCREENSHOTS")
                                    if target and width in (390,1440) and label in ("worker-queue","worker-detail","spending","ops-queue","buyer"):
                                        folder=Path(target);folder.mkdir(parents=True,exist_ok=True)
                                        page.screenshot(path=folder/f"{label}-{width}-{theme}.png",full_page=True)
                    if urls[0][0]=="worker-queue":
                        page.goto(self.live_server_url+reverse("procurement_handoff_worker",args=[task.pk]))
                        for pk,_,qty in observed:
                            page.locator(f"#quantity-{pk}").fill(qty)
                        page.get_by_role("button",name="Submit exact custody offer").click()
                        page.get_by_text("Awaiting independent receipt",exact=True).wait_for()
                    ctx.close()
                ctx=make_context(receiver_session);page=ctx.new_page()
                page.set_viewport_size({"width":390,"height":844})
                page.goto(self.live_server_url+reverse("procurement_handoff_dispatch",args=[task.pk]))
                for pk,_,qty in observed:
                    page.locator(f"#quantity-{pk}").fill(qty)
                page.get_by_role("button",name="Confirm independent receipt").click()
                page.get_by_text("Custody accepted",exact=True).wait_for()
                ctx.close()
            finally: browser.close()
        order.refresh_from_db()
        self.assertEqual(order.status,"QA_PENDING")
