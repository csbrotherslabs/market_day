from io import BytesIO
from django.test import SimpleTestCase
from django.urls import reverse
from PIL import Image

class PWATests(SimpleTestCase):
    def test_manifest_and_icons(self):
        response = self.client.get(reverse("pwa_manifest"))
        self.assertEqual(response["Content-Type"], "application/manifest+json")
        self.assertEqual(response.json()["scope"], "/")
        self.assertEqual([item["url"] for item in response.json()["shortcuts"]], ["/", "/products/all/"])
        for size in (192, 512):
            response = self.client.get(reverse("pwa_icon", args=[size]))
            self.assertEqual(Image.open(BytesIO(response.content)).size, (size, size))
        self.assertEqual(self.client.get(reverse("pwa_icon", args=[64])).status_code, 404)

    def test_worker_and_offline_contract(self):
        response = self.client.get(reverse("pwa_worker"))
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertContains(response, "credentials: 'omit'")
        self.assertContains(response, "request.method !== 'GET'")
        self.assertContains(response, "fetch(request, {cache: 'no-store'})")
        self.assertContains(response, "market-day-offline-v3")
        self.assertNotContains(response, "addEventListener('sync'")
        offline = self.client.get(reverse("pwa_offline"))
        self.assertEqual(offline["X-Market-Day-Public"], "offline-v1")
        self.assertContains(offline, "You're offline")
        self.assertContains(offline, "Nothing will be resent automatically")
        self.assertNotContains(offline, "csrfmiddlewaretoken")
        self.assertEqual(self.client.post(reverse("pwa_offline")).status_code, 405)

