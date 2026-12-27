"""MD6.F targeted private responsive acceptance; full browser suite deferred to G."""
import os
from pathlib import Path
from uuid import uuid4
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse
from core_app import custody
from core_app.tests.test_md6_workspace import released_fixture
from core_app.tests.test_procurement_workspace import login


class FulfillmentBrowserAcceptance(StaticLiveServerTestCase):
    def test_fulfillment_workspaces_five_widths_themes(self):
        from playwright.sync_api import sync_playwright
        order,plan,qa,ops,worker,release=released_fixture()
        d,_=custody.dispatch(ops,order.pk,driver_id=worker.pk,revision=order.lifecycle_revision,key=uuid4())
        custody.decide(worker,d.pk,version=d.version,accepted=True,key=uuid4())
        custody.handoff(qa,d.pk,version=d.version,rows=custody.expected_rows(release),key=uuid4())
        routes=[
            (qa,[("qa-queue","qa_inspection_queue",[], "Assigned inspections"),
                 ("inspection","qa_inspection_detail",[plan.pk],"Original inspection checklist"),
                 ("packaging","qa_package_detail",[plan.pk],"Manifest revision"),
                 ("exceptions","qa_exception_queue",[],"Quality exceptions")]),
            (ops,[("ops-custody","custody_ops_queue",[],"Custody dispatch")]),
            (worker,[("driver","custody_driver",[order.pk],"Verify physical receipt")]),
            (order.buyer,[("buyer","buyer_order_detail",[order.pk],"Preparing driver handoff")]),
            (order.items.get().seller.user,[("seller","seller_order_detail",[order.pk],"Preparing driver handoff")]),
        ]
        sessions=[]
        for actor,pages in routes:
            client=Client();login(client,actor)
            sessions.append((client.session.session_key,pages))
        with sync_playwright() as playwright:
            options={"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser=playwright.chromium.launch(**options)
            try:
                for session,pages in sessions:
                    ctx=browser.new_context(viewport={"width":1440,"height":900},service_workers="block",reduced_motion="reduce")
                    ctx.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session,"url":self.live_server_url}])
                    ctx.route("**/*",lambda route:route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
                    page=ctx.new_page()
                    for label,name,args,expected in pages:
                        response=page.goto(self.live_server_url+reverse(name,args=args),wait_until="domcontentloaded")
                        self.assertEqual(response.status,200)
                        self.assertIn(expected,page.locator("body").inner_text())
                        for width in (320,390,768,1024,1440):
                            page.set_viewport_size({"width":width,"height":900})
                            for theme in ("light","dark"):
                                with self.subTest(route=label,width=width,theme=theme):
                                    page.evaluate("(theme)=>{localStorage.setItem('marketflow-theme',theme);document.body.classList.toggle('light',theme==='light');}",theme)
                                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
                                    sizes=page.evaluate("""() => ({doc:document.documentElement.scrollWidth,viewport:innerWidth,
                                        body:document.body.scrollWidth,wide:[...document.querySelectorAll('.fulfillment-workspace input:not([type=hidden]), .fulfillment-workspace select, .fulfillment-workspace button')].filter(e=>e.getBoundingClientRect().width>0 && (e.getBoundingClientRect().left< -1 || e.getBoundingClientRect().right>innerWidth+1)).map(e=>e.name||e.textContent.trim())})""")
                                    self.assertLessEqual(sizes["doc"],sizes["viewport"]+1,sizes)
                                    self.assertLessEqual(sizes["body"],sizes["viewport"]+1,sizes)
                                    self.assertEqual(sizes["wide"],[],sizes)
                                    if label=="driver":
                                        self.assertEqual(page.locator('input[name="identifier"][required]').input_value(),"")
                                        self.assertEqual(page.locator('input[name="seal"]').input_value(),"")
                                    output=os.environ.get("MD6F_SCREENSHOTS")
                                    if output and label in ("qa-queue","driver") and width in (390,1440) and theme=="light":
                                        Path(output).mkdir(parents=True,exist_ok=True)
                                        page.screenshot(path=str(Path(output)/f"{label}-{width}.png"),full_page=True,animations="disabled")
                        if label=="driver":
                            page.locator('input[name="identifier"][required]').focus()
                            self.assertTrue(page.locator('input[name="identifier"][required]').evaluate("e => e === document.activeElement && e.matches(':focus-visible')"))
                            self.assertNotIn("Secret address",page.locator("body").inner_text())
                    ctx.close()
            finally:browser.close()

    def test_allocation_helper_native_fallback_and_commit(self):
        from playwright.sync_api import sync_playwright
        from core_app.tests.test_md6_packaging import single
        from core_app.models import PackageManifest
        order,plan,ops,qa=single()
        line=plan.lines.get()
        client=Client();login(client,qa)
        url=self.live_server_url+reverse("qa_package_detail",args=[plan.pk])
        with sync_playwright() as playwright:
            options={"headless":True}
            if os.environ.get("MD1_CHROMIUM_EXECUTABLE"):
                options["executable_path"]=os.environ["MD1_CHROMIUM_EXECUTABLE"]
            browser=playwright.chromium.launch(**options)
            try:
                ctx=browser.new_context(viewport={"width":390,"height":900},service_workers="block")
                ctx.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":client.session.session_key,"url":self.live_server_url}])
                ctx.route("**/*",lambda route:route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort())
                page=ctx.new_page();page.goto(url,wait_until="domcontentloaded")
                helper=page.locator("[data-allocation-helper]")
                helper.wait_for(state="visible")
                target=page.locator('textarea[name="lines_1"]')
                target.fill("")
                helper.locator("[data-line]").select_option(str(line.pk))
                helper.locator("[data-quantity]").fill(str(line.requested))
                helper.get_by_role("button",name="Add line").click()
                self.assertEqual(target.input_value(),f"{line.pk},{line.requested}")
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),391)
                page.get_by_role("button",name="Record complete allocation").click()
                page.get_by_role("heading",name="Manifest revision 1 · 1 packages").wait_for()
                ctx.close()
            finally:browser.close()
        manifest=PackageManifest.objects.get(submission__plan=plan)
        self.assertEqual(manifest.packages.get().allocations.get().quantity,line.requested)
        # With scripting unavailable the same native textarea remains the actual input.
        response=client.get(reverse("qa_package_detail",args=[plan.pk]))
        self.assertContains(response,'name="lines_1"')
