"""C.24 regression checks for account and location boundaries."""
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.core import mail
from django.core.management import call_command, CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app.models import Profile, EmailChallenge


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ReleaseBoundaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("release-buyer", email="release@example.invalid", password="Original-secret-2026!")
        Profile.objects.filter(user=cls.user).update(verified_email=cls.user.email, email_verified_at=timezone.now())

    def test_password_reset_requires_token_and_prevents_replay(self):
        url = reverse("password_reset")
        response = self.client.post(url, {"email": self.user.email, "new_password": "Injected-secret-2026!", "confirm_password": "Injected-secret-2026!"})
        self.assertRedirects(response, reverse("password_reset_done"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Original-secret-2026!"))
        self.assertEqual(len(mail.outbox), 1)
        link = next(line.strip() for line in mail.outbox[0].body.splitlines() if line.startswith("http"))
        path = urlsplit(link).path
        response = self.client.get(path)
        self.assertEqual(response.status_code, 302)
        form_url = response.url
        self.assertContains(self.client.get(form_url), "Choose a new password")
        weak = self.client.post(form_url, {"new_password1": "123", "new_password2": "123"})
        self.assertEqual(weak.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Original-secret-2026!"))
        response = self.client.post(form_url, {"new_password1": "Changed-secret-2026!", "new_password2": "Changed-secret-2026!"})
        self.assertRedirects(response, reverse("password_reset_complete"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Changed-secret-2026!"))
        self.assertContains(self.client.get(path), "Reset link unavailable")

    def test_reset_unknown_and_duplicate_email_are_safe(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("duplicate-email", email=self.user.email, password="Another-secret-2026!")
        response = self.client.post(reverse("password_reset"), {"email": "unknown@example.invalid"})
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)
        response = self.client.post(reverse("password_reset"), {"email": self.user.email})
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)

    def test_logout_requires_post_with_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.get(reverse("logout")).status_code, 405)
        self.assertEqual(client.post(reverse("logout")).status_code, 403)
        self.assertIn("_auth_user_id", client.session)
        client.get(reverse("profile"))
        csrf = client.cookies["csrftoken"].value
        self.assertRedirects(client.post(reverse("logout"), {"csrfmiddlewaretoken": csrf}), reverse("login"))
        self.assertNotIn("_auth_user_id", client.session)

    def test_invalid_coordinates_never_reach_geocoder_or_change_location(self):
        self.client.force_login(self.user)
        url = reverse("location_update")
        for data in ({}, {"latitude": "NaN", "longitude": "0"},
                     {"latitude": "91", "longitude": "0"}, {"latitude": "0", "longitude": "-181"},
                     {"latitude": "1e99999", "longitude": "0"}, {"latitude": "1e99999999", "longitude": "0"}):
            with self.subTest(data=data), patch("core_app.views.reverse_geocode_coordinates") as provider:
                self.assertEqual(self.client.post(url, data).status_code, 400)
                provider.assert_not_called()
        self.user.profile.refresh_from_db()
        self.assertIsNone(self.user.profile.current_latitude)

    def test_manual_location_clears_old_coordinates_for_guest_and_user(self):
        geo = {"city": "Accra", "region": "Greater Accra", "country": "Ghana",
               "latitude": Decimal("0"), "longitude": Decimal("0")}
        for authenticated in (False, True):
            if authenticated:
                self.client.force_login(self.user)
            with patch("core_app.views.reverse_geocode_coordinates", return_value=geo):
                response = self.client.post(reverse("location_update"), {"latitude": "0", "longitude": "0"})
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(self.client.post(reverse("manual_location_update"), {"city": "x" * 121}).status_code, 400)
            response = self.client.post(reverse("manual_location_update"), {"city": "Tema", "region": "Greater Accra", "country": "Ghana"})
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(self.client.session["current_latitude"])
            self.assertIsNone(self.client.session["current_longitude"])
            if authenticated:
                self.user.profile.refresh_from_db()
                self.assertEqual(self.user.profile.current_city, "Tema")
                self.assertIsNone(self.user.profile.current_latitude)

    def test_geocoder_failure_does_not_overwrite_selection(self):
        self.client.post(reverse("manual_location_update"), {"city": "Accra"})
        with patch("core_app.views.reverse_geocode_coordinates", return_value={"city": "Unknown Location"}):
            self.assertEqual(self.client.post(reverse("location_update"), {"latitude": "5.5", "longitude": "0"}).status_code, 503)
        self.assertEqual(self.client.session["current_city"], "Accra")

    def test_profile_validation_does_not_partially_save(self):
        self.client.force_login(self.user)
        data = {"first_name": "Changed", "email": self.user.email, "phone": "123", "theme_preference": "light",
                "profile_image": SimpleUploadedFile("avatar.png", b"not an image")}
        self.client.post(reverse("profile"), data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "")
        self.assertEqual(self.user.profile.phone, "")

    def test_email_change_requires_current_password_and_unique_address(self):
        self.client.force_login(self.user)
        User.objects.create_user("another-user", email="existing@example.invalid")
        data = {"email": "new@example.invalid", "theme_preference": "light", "first_name": "Updated"}
        self.client.post(reverse("profile"), data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "release@example.invalid")
        data["current_password"] = "Original-secret-2026!"
        self.client.post(reverse("profile"), dict(data, email="existing@example.invalid"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "release@example.invalid")
        self.client.post(reverse("profile"), data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "release@example.invalid")
        self.assertTrue(EmailChallenge.objects.filter(user=self.user, target_email="new@example.invalid", consumed_at__isnull=True).exists())
        self.assertEqual(self.user.first_name, "Updated")

    @override_settings(DEBUG=True, ALLOWED_HOSTS=["localhost", "testserver"])
    def test_demo_performance_budget_and_failure(self):
        output = StringIO()
        call_command("marketplace_acceptance", enforce_demo_budget=True, stdout=output)
        self.assertIn("Marketplace demo budgets passed", output.getvalue())
        from django.http import HttpResponse
        with patch("core_app.management.commands.marketplace_acceptance.Client") as client:
            client.return_value.get.return_value = HttpResponse("x" * (64 * 1024 + 1))
            with self.assertRaisesMessage(CommandError, "demo budget exceeded"):
                call_command("marketplace_acceptance", enforce_demo_budget=True, stdout=StringIO())
