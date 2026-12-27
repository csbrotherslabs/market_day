"""Explicit F.10 target. Requires a local Chromium and synthetic PostgreSQL."""

import os
from uuid import uuid4
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from core_app.test_md12_panels import (
    login,
    product_fixture,
    ops,
    workers,
    multi_fixture,
    inbound,
)


@override_settings(**ops.MOCK)
class Workspaces(StaticLiveServerTestCase):
    def launch(self):
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        self.browser = pw.chromium.launch(
            executable_path=os.environ.get("MD1_CHROMIUM_EXECUTABLE")
        )
        self.addCleanup(self.browser.close)
        self.ctx = self.browser.new_context(service_workers="block")
        self.ctx.route(
            "**/*",
            lambda r: (
                r.continue_()
                if r.request.url.startswith(self.live_server_url + "/")
                else r.abort()
            ),
        )
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(5500)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def open(self, user, role, location):
        login(self.client, user, role)
        cookie = self.client.session.session_key
        self.launch()
        self.ctx.add_cookies(
            [
                dict(
                    name=settings.SESSION_COOKIE_NAME,
                    value=cookie,
                    url=self.live_server_url,
                )
            ]
        )
        self.page.goto(self.live_server_url + reverse("lumi_workspace"))
        if self.page.locator("select[name=location]").count():
            self.page.select_option("select[name=location]", str(location))
        else:
            self.page.fill("[name=location]", str(location))
        self.click("open")

    def click(self, action):
        if self.page.locator("[name=parked]").count():
            self.page.check("[name=parked]")
        self.page.locator('[value="panel.' + action + '"]:visible').last.click()
        self.page.wait_for_selector("#lumi:not([aria-busy])")
        self.assertFalse(
            self.page.get_by_text("Request unavailable.", exact=False).count(), action
        )

    def widths(self, selector):
        p = self.page
        p.wait_for_selector(selector)
        for width in (320, 390, 768, 1024, 1440):
            p.set_viewport_size(dict(width=width, height=800))
            p.wait_for_function(
                "()=>document.querySelector('#lumi').classList.contains('compact')===(innerWidth<1000)"
            )
            for theme in (True, False):
                if width < 1000:
                    p.click("[data-toggle=aside]")
                p.click("[data-theme-switch]")
                if width < 1000:
                    p.keyboard.press("Escape")
                    self.assertTrue(
                        p.locator("[data-toggle=aside]").evaluate(
                            "e=>e===document.activeElement"
                        )
                    )
                self.assertTrue(p.locator(selector).first.is_visible())
                self.assertTrue(
                    p.evaluate(
                        "()=>[document.documentElement,document.querySelector('#lumi section')].every(e=>e.scrollWidth<=e.clientWidth+1)"
                    ),
                    (selector, width),
                )
        self.assertFalse(self.errors, self.errors)

    def test_buyer(self):
        user, p = product_fixture()
        self.open(user, "BUYER", p.store.market_id)
        page = self.page
        page.fill("[name=list]", "1 kg tomato")
        page.fill("[name=budget]", "50")
        self.click("plan")
        self.widths("progress")
        page.click('[data-adjust="1"]')
        page.wait_for_selector('[data-qty="1.25"]')
        self.click("tasks")
        self.widths("#current")
        self.click("resume")
        self.click("add")
        self.widths("[data-deadline]")
        self.ctx.set_offline(True)
        page.wait_for_selector("text=Offline.")
        self.ctx.set_offline(False)
        self.click("reject")
        self.click("tasks")
        page.get_by_text("cancelled", exact=False).first.wait_for()
        self.ctx.clear_cookies()
        page.click('[value="panel.resume"]')
        page.wait_for_selector("#lumi", state="detached")

    def test_seller(self):
        _, p, _, _ = multi_fixture()
        self.open(p.seller.user, "SELLER", p.store_id)
        self.widths('[value="panel.detail"]')
        self.click("detail")
        self.page.fill("[name=after]", "24")
        self.click("price")
        self.widths("[data-deadline]")
        self.click("approve")
        self.page.get_by_text("Confirmed · Price", exact=False).wait_for()

    @override_settings(MD9_PAYMENT=ops.PaymentConfig("test"))
    def test_pick(self):
        _, actor, _, _, _, order, *_ = workers.exc.setup()
        self.open(actor, "ERRAND", order.market_id)
        self.click("pick")
        self.widths("article input[type=checkbox]")

    @override_settings(MD9_PAYMENT=ops.PaymentConfig("test"))
    def test_quality(self):
        order, plan, admin, user = workers.inspect.fixture()
        workers.p.qa.command(
            admin, plan.pk, "ASSIGN", revision=0, key=uuid4(), worker_id=user.pk
        )
        workers.p.qa.command(user, plan.pk, "ACCEPT", revision=1, key=uuid4())
        self.open(user, "QA", order.market_id)
        self.click("inspect")
        self.widths("article input[type=checkbox]")

    @override_settings(MD9_PAYMENT=ops.PaymentConfig("test"))
    def test_driver(self):
        f = workers.dispatch.DispatchTests()
        f.setUp()
        run, _ = workers.dispatch_routes.create_run(f.ops, **f.args)
        job = run.jobs.get().dispatch
        workers.custody.decide(
            f.driver, job.pk, version=job.version, accepted=True, key=uuid4()
        )
        self.open(f.driver, "DRIVER", f.order.market_id)
        self.click("delivery")
        self.widths("[name=reason]")
        self.click("incident")
        self.click("reject")

    def test_support(self):
        claim, p, market, order = ops.md8.fixture()
        user = ops.md8.staff("support", market, "CASE_READ", "CASE_DECIDE")
        ops.support.open_case(claim.user, order.pk, "QUALITY", "Missing item", uuid4())
        self.open(user, "ADMIN_STAFF", market.pk)
        self.widths('[value="panel.TAKE"]')

    def test_transfer(self):
        claim, p, market, order = ops.md8.fixture()
        inbound.record(uuid4(), claim.pk, "ORDER_STATUS", timezone.now(), "a" * 64)
        self.open(claim.user, "BUYER", market.pk)
        self.click("connect")
        self.widths("[name=wa_order]")
        self.page.fill("[name=wa_order]", str(order.pk))
        self.click("continue")
        self.page.get_by_text(order.status, exact=False).first.wait_for()
