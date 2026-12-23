from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

class PublicMarketTests(TestCase):
    def test_public_layout(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "public_base.html")
        self.assertContains(response, "public-header")
        self.assertNotContains(response, 'id="mobileSidebar"')
        login = self.client.get(reverse("login"))
        self.assertTemplateUsed(login, "core_app/identity_base.html")
        self.assertContains(login, "identity-header")
        self.assertNotContains(login, 'id="mobileSidebar"')

    def test_privileged_registration_rejected(self):
        for role in ("ADMIN_STAFF", "SUPER_USER", "QA", "UNKNOWN"):
            response = self.client.post(reverse("register"), {
                "first_name": "Test", "username": "publictest",
                "email": "publictest@example.com", "role": role,
                "password": "Strong-example-29!", "confirm_password": "Strong-example-29!",
            })
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Select a public account type.")
            self.assertFalse(User.objects.filter(username="publictest").exists())

