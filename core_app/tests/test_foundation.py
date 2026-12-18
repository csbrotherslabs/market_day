"""Small non-destructive tests; run PostgreSQL suite before acceptance."""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from marketflow_project.settings import env_bool


class FoundationTests(SimpleTestCase):
    def test_required_security_middleware(self):
        self.assertIn("django.middleware.csrf.CsrfViewMiddleware", settings.MIDDLEWARE)
        self.assertIn("django.middleware.security.SecurityMiddleware", settings.MIDDLEWARE)
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)

    def test_password_validators_enabled(self):
        self.assertGreaterEqual(len(settings.AUTH_PASSWORD_VALIDATORS), 4)

    def test_boolean_parser_rejects_invalid_values(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"MD1_SAMPLE_BOOL": "definitely"}, clear=False):
            with self.assertRaises(ImproperlyConfigured):
                env_bool("MD1_SAMPLE_BOOL")

    def test_key_public_routes(self):
        self.assertEqual(reverse("home"), "/")
        self.assertEqual(reverse("login"), "/accounts/login/")
        self.assertEqual(reverse("register"), "/accounts/register/")

    @override_settings(DEBUG=False)
    def test_development_debug_override_does_not_affect_password_security(self):
        self.assertTrue(settings.AUTH_PASSWORD_VALIDATORS)
