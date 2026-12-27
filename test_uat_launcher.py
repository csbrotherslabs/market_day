"""Run separately with python -m unittest test_uat_launcher."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import uat


class SandboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.object(uat, "HOME", Path(temp.name))
        home.start()
        self.addCleanup(home.stop)
        uat.initialize()

    def test_no_key_rotation(self):
        initial = (uat.HOME / "keys.json").read_bytes()
        with self.assertRaises(SystemExit):
            uat.initialize()
        self.assertEqual(initial, (uat.HOME / "keys.json").read_bytes())

    def test_environment_isolation(self):
        with patch.dict(os.environ, DJANGO_ENV="development", MD7_MAPBOX_LIVE="1",
                        CELERY_BROKER_URL="redis://example.invalid", POSTGRES_DB="md13_founder",
                        MD7_MAPBOX_SERVER_TOKEN="unused", CELERY_BROKER_WRITE_URL="unused"):
            args, env = uat.command("worker")
        self.assertIn("--queues=marketday_uat", args)
        self.assertEqual(env["POSTGRES_DB"], "marketday_uat")
        self.assertEqual(env["DJANGO_ENV"], "test")
        self.assertRegex(env["MD9_WEBHOOK_KEY"], "^[0-9a-f]{64}$")
        self.assertFalse(any(k.startswith(("CELERY_", "MD7_")) for k in env))
        self.assertNotIn("MD14_ADMIN", env)
        self.assertIn("127.0.0.1:8014", uat.command("web")[0])

    def test_web_accepts_core_runserver_parser(self):
        args, env = uat.command("web")
        subprocess.run([sys.executable, "-c", """
import sys
import django
django.setup()
from django.conf import settings
from django.core.management.commands.runserver import Command
opts = Command().create_parser("manage.py", "runserver").parse_args(sys.argv[1:])
assert opts.addrport == "127.0.0.1:8014"
assert not opts.use_reloader and not settings.DEBUG
""", *args[3:]], env=env, check=True)

    def test_wrong_target_refused(self):
        _, env = uat.command("check")
        for key, value in (("POSTGRES_PORT", "5432"), ("POSTGRES_DB", "md13_source"),
                           ("MD9_PAYMENT_MODE", "disabled"), ("DJANGO_DEBUG", "1"),
                           ("CELERY_BROKER_URL", "redis://localhost")):
            with self.subTest(key=key):
                result = subprocess.run([sys.executable, "-c", "import marketflow_project.settings_uat"],
                                        capture_output=True, env={**env, key: value})
                self.assertIn(b"Unsafe UAT configuration", result.stderr)

    def test_closed_surface(self):
        _, env = uat.command("check")
        subprocess.run([sys.executable, "-c", """
import asyncio
import django
django.setup()
from django.test import Client
from marketflow_project.asgi import application
client = Client(HTTP_HOST="localhost")
assert client.get("/uat/health/").json()["admission"] is False
assert client.get("/uat/health/", REMOTE_ADDR="192.0.2.10").status_code == 404
for path in ("/admin/", "/accounts/phone/register/", "/accounts/register/", "/media/example.jpg", "/static/admin/css/base.css", "/"):
    assert client.get(path).status_code == 404, path
events = []
async def send(event):
    events.append(event)
asyncio.run(application({"type": "websocket"}, None, send))
assert events == [{"type": "websocket.close", "code": 4403}]
"""], env=env, check=True)
