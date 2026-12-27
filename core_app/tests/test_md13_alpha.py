"""Synthetic process settings, no external endpoints or real credentials."""

import os
from pathlib import Path
import secrets
import subprocess
import sys
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from marketflow_project.alpha import KEYS, configure


def fixture():
    return dict(
        DJANGO_ENV="alpha", DJANGO_ALLOWED_HOSTS="market.alpha.internal",
        DJANGO_SECRET_KEY=secrets.token_hex(40), POSTGRES_HOST="db.alpha.internal",
        POSTGRES_DB="market_alpha", POSTGRES_USER="market_alpha_app",
        POSTGRES_PASSWORD=secrets.token_hex(24), MD9_WEBHOOK_KEY=secrets.token_hex(32),
        MD8_COMMUNICATION_MODE="mock", MD8_DAILY_ATTEMPT_LIMIT="10",
        MD9_PAYMENT_MODE="mock", MD9_MOCK_ATTEMPT_LIMIT="10",
        CELERY_BROKER_URL=f"rediss://worker:{secrets.token_hex(24)}@redis.alpha.internal:6379/0",
        MD7_TRACKING_REDIS_URL=f"rediss://tracking:{secrets.token_hex(24)}@redis.alpha.internal:6379/1",
        **{key: Fernet.generate_key().decode() for key in KEYS},
    )


class AlphaTests(SimpleTestCase):
    def test_closed_process(self):
        subprocess.run([sys.executable, "-c", """
import asyncio, django
from django.test import Client
from django.conf import settings
from django.core.files.storage import default_storage
from marketflow_project.asgi import application
from marketflow_project.celery import app
from django.core.management import call_command
call_command('check', deploy=True, fail_level='ERROR')
client = Client(HTTP_HOST='market.alpha.internal')
for path in ('/', '/accounts/signup/', '/admin/', '/media/private.png', '/otp/'):
    response = client.post(path, secure=True)
    assert response.status_code == 403 and not response.cookies
    assert 'no-store' in response['Cache-Control']
    assert 'frame-ancestors' in response['Content-Security-Policy']
assert client.get('/').status_code == 301
assert settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
assert settings.DATABASES['default']['OPTIONS']['sslmode'] == 'verify-full'
assert app.conf.task_default_queue == 'md13.alpha' and app.conf.task_ignore_result
assert app.conf.broker_use_ssl['ssl_check_hostname'] and not app.conf.result_backend
assert not app.conf.worker_enable_remote_control
try:
    default_storage.url('private.png')
except ValueError:
    pass
else:
    raise AssertionError('public evidence URL')
events = []
async def send(event):
    events.append(event)
asyncio.run(application({'type':'websocket'}, None, send))
assert events == [{'type':'websocket.close','code':4403}]
"""], env=fixture(), check=True, timeout=30)

    def test_invalid_startup(self):
        import runpy
        env = fixture()
        for name, value in {
            "DJANGO_DEBUG": "1", "DJANGO_ALLOWED_HOSTS": ".internal",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://other.invalid",
            "ACCOUNT_PUBLIC_ORIGIN": "http://market.alpha.internal",
            "POSTGRES_DB": "market_dev", "POSTGRES_USER": "postgres",
            "CELERY_BROKER_URL": "redis://localhost/0", "CELERY_RESULT_BACKEND": "redis://localhost",
            "MD7_TRACKING_REDIS_URL": "", "MD7_MAPBOX_LIVE": "1", "EMAIL_HOST": "smtp.invalid",
            "MD8_COMMUNICATION_MODE": "live", "MD9_PAYMENT_MODE": "disabled",
            "MD11_LUMI_MODE": "mock", "MD12_SYNTHETIC": "1",
            "MD11_CONTEXT_KEY": env["STAFF_MFA_KEY"], "MD9_WEBHOOK_KEY": "",
            **{k: "" for k in KEYS if k != "MD11_CONTEXT_KEY"},
        }.items():
            with self.subTest(name=name), patch.dict(os.environ, {**env, name: value}, clear=True):
                with self.assertRaises(ImproperlyConfigured):
                    runpy.run_path(str(Path(__file__).resolve().parents[2] / "marketflow_project" / "settings.py"), run_name="marketflow_project.probe")

    def test_release_gates_independent(self):
        from io import StringIO
        from django.core.management import call_command, CommandError
        from core_app.management.commands import check_md13_infrastructure as checks
        with self.settings(DJANGO_ENV="alpha"), patch.object(checks, "check_archive", return_value=69), \
                patch.object(checks, "call_command", side_effect=CommandError("missing index")) as strict:
            for version, blocked in (("13.0.0", True), ("13.1.0rc1", True), ("13.1.0", False)):
                with patch.object(checks, "__version__", version), self.assertRaises(CommandError) as outcome:
                    call_command("check_md13_infrastructure", catalog_zip="fixture", stdout=StringIO())
                self.assertEqual("Pillow" in str(outcome.exception), blocked)
                self.assertIn("strict spatial integrity", str(outcome.exception))
                strict.assert_called_with("check_geospatial_integrity", require_postgresql=True, require_postgis=True)

    def test_unreviewed_archive_rejected(self):
        from io import BytesIO
        from zipfile import ZipFile
        from django.core.management import CommandError
        from core_app.management.commands.check_md13_infrastructure import check_archive
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("../private.webp", b"invalid")
        with self.assertRaises(CommandError):
            check_archive(data)
