"""Isolated configuration and in-memory image regression tests."""
import io
import os
import runpy
from pathlib import Path
from unittest.mock import patch

from django import forms
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

SETTINGS_PATH = Path(__file__).resolve().parents[2] / "marketflow_project" / "settings.py"
PRODUCTION = {
    "DJANGO_ENV": "production",
    "DJANGO_DEBUG": "0",
    "DJANGO_SECRET_KEY": "synthetic-test-secret-" * 4,
    "DJANGO_ALLOWED_HOSTS": "example.invalid",
    "DJANGO_CSRF_TRUSTED_ORIGINS": "https://example.invalid",
    "DB_ENGINE": "postgresql",
    "POSTGRES_DB": "test_config",
    "POSTGRES_USER": "test_config",
    "POSTGRES_PASSWORD": "synthetic-test-password",
    "EMAIL_HOST": "smtp.example.invalid",
}


class ConfigurationAcceptanceTests(SimpleTestCase):
    def load(self, values):
        with patch.dict(os.environ, values, clear=True):
            with patch("dotenv.load_dotenv") as loader:
                result = runpy.run_path(str(SETTINGS_PATH))
                return result, loader

    def test_production_never_loads_dotenv_and_enforces_security(self):
        config, loader = self.load(PRODUCTION)
        loader.assert_not_called()
        for key in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE",
                    "SESSION_COOKIE_HTTPONLY", "SECURE_SSL_REDIRECT",
                    "SECURE_HSTS_INCLUDE_SUBDOMAINS"):
            self.assertTrue(config[key], key)
        self.assertFalse(config["DEBUG"])
        self.assertGreaterEqual(config["SECURE_HSTS_SECONDS"], 31536000)
        self.assertEqual(config["X_FRAME_OPTIONS"], "DENY")

    def test_missing_secret_fails_without_dotenv(self):
        values = dict(PRODUCTION)
        del values["DJANGO_SECRET_KEY"]
        with patch.dict(os.environ, values, clear=True), patch("dotenv.load_dotenv") as loader:
            with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_SECRET_KEY"):
                runpy.run_path(str(SETTINGS_PATH))
            loader.assert_not_called()

    def test_production_rejects_unsafe_configuration(self):
        for changes, message in [
            ({"DJANGO_DEBUG": "1"}, "DEBUG"),
            ({"DJANGO_ALLOWED_HOSTS": "*"}, "DJANGO_ALLOWED_HOSTS"),
            ({"DJANGO_CSRF_TRUSTED_ORIGINS": "http://example.invalid"}, "HTTPS"),
            ({"DB_ENGINE": "sqlite"}, "PostgreSQL"),
            ({"DJANGO_SECRET_KEY": "CHANGE_ME" * 10}, "DJANGO_SECRET_KEY"),
        ]:
            with self.subTest(changes=changes):
                with self.assertRaisesMessage(ImproperlyConfigured, message):
                    self.load(dict(PRODUCTION, **changes))

    def test_test_mode_never_loads_dotenv(self):
        _, loader = self.load(dict(PRODUCTION, DJANGO_ENV="test", DB_ENGINE="sqlite"))
        loader.assert_not_called()

    def test_development_dotenv_preserves_process_environment(self):
        from dotenv import load_dotenv
        def load_fixture(path, **kwargs):
            return load_dotenv(stream=io.StringIO("DJANGO_SECRET_KEY=local-file-value\nPOSTGRES_HOST=fixture-db\n"), **kwargs)
        values = dict(PRODUCTION, DJANGO_ENV="development")
        values.pop("POSTGRES_HOST", None)
        with patch.dict(os.environ, values, clear=True), patch("dotenv.load_dotenv", side_effect=load_fixture) as loader:
            config = runpy.run_path(str(SETTINGS_PATH))
            loader.assert_called_once_with(SETTINGS_PATH.parents[1] / ".env", override=False, interpolate=False)
            self.assertEqual(config["SECRET_KEY"], PRODUCTION["DJANGO_SECRET_KEY"])
            self.assertEqual(config["DATABASES"]["default"]["HOST"], "fixture-db")


class ImageCompatibilityTests(SimpleTestCase):
    def test_image_roundtrip_thumbnail_and_upload(self):
        for fmt in ("JPEG", "PNG", "WEBP"):
            with self.subTest(format=fmt):
                with Image.new("RGB", (120, 80), "green") as source:
                    source.thumbnail((60, 60))
                    self.assertEqual(source.size, (60, 40))
                    buffer = io.BytesIO()
                    source.save(buffer, format=fmt)
                payload = buffer.getvalue()
                with Image.open(io.BytesIO(payload)) as decoded:
                    decoded.load()
                    self.assertEqual(decoded.format, fmt)
                    self.assertEqual(decoded.size, (60, 40))
                    self.assertEqual(decoded.resize((30, 20)).size, (30, 20))
                upload = SimpleUploadedFile("sample." + fmt.lower(), payload)
                self.assertIsNotNone(forms.ImageField().clean(upload))

    def test_invalid_image_upload_is_rejected(self):
        with self.assertRaises(ValidationError):
            forms.ImageField().clean(SimpleUploadedFile("fake.png", b"not an image"))
