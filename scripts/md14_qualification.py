"""Run from the repo root with python -m scripts.md14_qualification on a disposable Linux runner."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import ProxyHandler, build_opener

PYTHON = sys.executable
LABELS = [
    "testing_center." + label
    for label in (
        "acceptance",
        "batch_tests",
        "field_tests",
        "operations_tests",
        "commercial_tests",
        "market_tests",
    )
]


def run(*args, env=None):
    subprocess.run(args, env=env, check=True)


@contextmanager
def service(home, name, args, env):
    with (home / name).open("wb") as log:
        proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=env)
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def wait_for(proc, ready):
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("Fixture process exited during startup")
        try:
            if ready():
                return
        except OSError:
            pass
        time.sleep(0.25)
    raise RuntimeError("Fixture did not start")


def provision(home, stack):
    from redis import Redis
    from redis.exceptions import ConnectionError as RedisUnavailable

    import uat

    if uat.HOME.parent != home:
        raise RuntimeError("Refusing a reused operator profile")
    uat.initialize()
    keys = json.loads((uat.HOME / "keys.json").read_text())
    password = home / "pgpass-init"
    password.write_text(keys["ADMIN"])
    data = home / "data"
    run("initdb", "-U", "postgres", "-D", data, "-A", "scram-sha-256", "--pwfile", password)
    run(
        "pg_ctl",
        "-D",
        data,
        "-l",
        home / "postgres.log",
        "-o",
        "-h 127.0.0.1 -p 55414 -k ''",
        "-w",
        "start",
    )
    stack.callback(run, "pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
    admin = dict(
        os.environ,
        PGHOST="127.0.0.1",
        PGPORT="55414",
        PGUSER="postgres",
        PGPASSWORD=keys["ADMIN"],
        APP_PASSWORD=keys["DB"],
    )
    run("createdb", "marketday_uat", env=admin)
    run("sh", "ops/md14/init.sh", env=admin)
    for db in ("test_marketday_uat", "marketday_uat_drill"):
        run("createdb", "-O", "marketday_uat", db, env=admin)
    conf = home / "redis.conf"
    conf.write_text(
        'bind 127.0.0.1\nport 16380\nsave ""\nappendonly no\nrequirepass ' + keys["REDIS"] + "\n"
    )
    proc = stack.enter_context(service(home, "redis.log", ["redis-server", conf], os.environ))
    redis = Redis(host="127.0.0.1", port=16380, password=keys["REDIS"])

    def ping():
        try:
            return redis.ping()
        except RedisUnavailable:
            return False

    wait_for(proc, ping)


def enroll():
    from django.test import Client

    from testing_center import operations
    from testing_center.acceptance import HOST, login
    from testing_center.access import operate
    from testing_center.market_seed import prepare
    from testing_center.models import Campaign, Membership
    from testing_center.workspace import SEATS, launch

    operations.duty("g-primary", "g-backup")
    operate("open")
    campaign = Campaign.objects.create(name="Disposable qualification")
    roster, keys = {}, {}
    for seat in SEATS:
        alias, role = "g-" + seat, seat.split("-")[0]
        first = operate("invite", alias, role)
        assert login(Client(HTTP_HOST=HOST), first, alias).status_code == 302
        roster[seat] = str(Membership.objects.get(tester__alias=alias).pk)
        keys[seat] = alias, operate("invite", alias, role)
    assert len(roster) == len(set(roster.values())) == 10
    launch(roster, campaign)
    prepare(campaign.pk)
    return keys


def exercise(keys, executable):
    from playwright.sync_api import Error as BrowserError
    from playwright.sync_api import sync_playwright

    base = "http://127.0.0.1:8014"
    pages, errors = {}, []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=executable)
        for seat, (alias, ticket) in keys.items():
            width = {"buyer": 320, "driver-first": 375, "qa": 768}.get(seat, 1280)
            page = browser.new_page(viewport={"width": width, "height": 860})
            page.set_default_timeout(10000)
            page.on("pageerror", lambda error: errors.append(type(error).__name__))
            try:
                page.goto(base + "/uat/join/#" + ticket)
                page.fill("[name=alias]", alias)
                page.check("[name=consent]")
                page.click("button")
                page.click("text=Enter marketplace")
            except BrowserError:
                raise RuntimeError("Synthetic browser enrollment failed for " + seat) from None
            pages[seat] = page

        def step(seat, action="advance", **fields):
            page = pages[seat]
            page.reload()
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), seat
            assert "YOUR TURN" in page.locator(".hero").inner_text(), seat
            for name, value in fields.items():
                control = page.locator("[name=" + name + "]").first
                if value is True:
                    control.check()
                else:
                    control.fill(value)
            with page.expect_response(lambda r: r.request.method == "POST") as response:
                page.locator("button[value=" + action + "]").first.click()
            assert response.value.status == 302, seat
            page.locator(".hero").wait_for()

        step("buyer")
        step("seller", "price", price="18", stock="6")
        step("seller")
        step("buyer", "update", qty="0.75")
        buyer = pages["buyer"]
        assert "28.50" in buyer.inner_text("body")
        buyer.fill("[name=note]", "Check the synthetic basket total")
        buyer.locator("#proof summary").click()
        buyer.set_input_files(
            "#pick",
            {
                "name": "basket.png",
                "mimeType": "image/png",
                "buffer": buyer.locator(".hero").screenshot(),
            },
        )
        buyer.check("[name=reviewed]")
        buyer.click("button[value=feedback]")
        image = buyer.locator("#feedback article img").get_attribute("src")
        assert buyer.request.get(base + image).status == 200
        assert pages["seller"].request.get(base + image).status == 404
        for seat in [
            "buyer",
            "buyer",
            "buyer",
            "finance-maker",
            "finance-checker",
            "finance-reviewer",
            "buyer",
            "seller",
            "seller",
            "errand",
        ]:
            step(seat)
        step("qa", verified=True)
        seal = pages["qa"].locator("#next strong").last.inner_text()
        step("qa")
        step("driver-first", seal=seal)
        step("driver-first", verified=True)
        step("buyer", "dispute")
        for seat in [
            "support",
            "support",
            "finance-maker",
            "finance-checker",
            "finance-reviewer",
            "finance-maker",
            "finance-checker",
        ]:
            step(seat)
        assert "Statement matched" in pages["finance-checker"].inner_text("body")
        buyer.reload()
        buyer.fill("[name=note]", "Synthetic emergency stop")
        buyer.locator("summary", has_text="Critical incident").click()
        buyer.click("button[value=critical]")
        assert buyer.request.get(base + image).status == 404
        for page in pages.values():
            assert page.request.get(base + "/uat/session/").status == 404
        assert not errors, errors
        browser.close()
        print("Ten seats, order, private screenshot, support, reconciliation and containment passed")


def restore():
    from cryptography.fernet import Fernet

    from testing_center import operations, recovery
    from testing_center.models import MarketTrial

    trial = MarketTrial.objects.get()
    assert trial.phase == "closed" and trial.order.status == "DELIVERED"
    assert trial.data["results"] == ["matched", "matched"] and trial.data["residual"] == "15.00"
    for action, actor in (("ack", "g-primary"), ("handoff", "g-backup")):
        operations.transition(action, operations.active().pk, actor, "g-drill")
    key = Fernet.generate_key()
    saved = recovery.backup("g-primary", key)
    result = recovery.drill("g-backup", saved["archive"], saved["digest"], key)
    assert not result["promoted"] and result["images"] == 1 and not result["legacy_images"]
    print(
        "Verified isolated restore",
        {k: result[k] for k in ("tables", "objects", "images", "elapsed_ms")},
    )
    for action, actor in (("recovered", "g-backup"), ("closed", "g-primary")):
        operations.transition(action, operations.active().pk, actor, "g-drill")
    return trial.round.campaign_id


def main(home):
    if not __debug__ or os.geteuid() == 0:
        raise RuntimeError("Use an unprivileged disposable runner with assertions enabled")
    executable = os.environ.get("MD14_TEST_CHROMIUM")
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache/ms-playwright"))
    path = os.environ["PATH"]
    os.environ.clear()
    os.environ.update(PATH=path, HOME=str(home), LANG="C.UTF-8", PLAYWRIGHT_BROWSERS_PATH=cache)
    with socket.socket() as check:
        check.bind(("127.0.0.1", 8014))
    import django

    import uat

    with ExitStack() as stack:
        provision(home, stack)
        cmd, env = uat.command("check")
        run(PYTHON, "-m", "unittest", "test_uat_launcher")
        run(PYTHON, "uat.py", "migrate")
        run(*cmd[:2], "makemigrations", "--check", "--dry-run", env=env)
        run(*cmd[:2], "test", *LABELS, "--keepdb", "--noinput", env=env)
        os.environ.update(env)
        django.setup()
        with (
            service(home, "worker.log", *uat.command("worker")),
            service(home, "web.log", *uat.command("web")) as web,
        ):
            opener = build_opener(ProxyHandler({}))
            wait_for(
                web, lambda: opener.open("http://127.0.0.1:8014/uat/health/", timeout=2).status == 200
            )
            run(*uat.command("verify")[0], env=env)
            exercise(enroll(), executable)
        run(
            *cmd[:2],
            "check_financial_readiness",
            "--require-postgresql",
            "--require-mock-config",
            env=env,
        )
        campaign = restore()
        command, profile = uat.command("readiness", [str(campaign)])
        status = json.loads(subprocess.check_output(command, env=profile))
        assert status["same_build"] and status["active_seats"] == 10
        assert not status["guided_accepted_on_candidate"] and not status["incident_open"]
        assert not status["local_gate_open"] and not status["field_window_configured"]
        assert not status["external_admission_authorized"] and status["release"] == "blocked"
        print(json.dumps(status, indent=2))
        from django.db import connections

        connections.close_all()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="marketday-g-") as folder:
        main(Path(folder))
