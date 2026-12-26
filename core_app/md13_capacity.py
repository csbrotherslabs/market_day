"""Opt-in PostgreSQL test DB only. No external target, money or production traffic."""
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from os import environ
from threading import Barrier
from time import monotonic, sleep

from django.contrib.auth.models import User
from django.db import connection, connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from core_app.models import ShoppingCart, StockMovement
from core_app.tests.test_cart_governance import AJAX, fixtures


class CartCapacity(TransactionTestCase):
    def test_isolated_sessions(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL required")
        sustained = environ.get("MD13_SUSTAINED") == "1"
        users = 25 if sustained else 3
        _, product = fixtures()
        clients = []
        for number in range(users):
            buyer = User.objects.create_user(f"md13-{number}")
            client = Client()
            client.force_login(buyer)
            clients.append((client, buyer.pk))
        add = reverse("add_to_cart", args=[product.pk])
        update = reverse("update_cart", args=[product.pk])
        cart = reverse("buyer_cart")
        start = Barrier(users, timeout=60)

        def exercise(pair):
            client, buyer_id = pair
            measurements = {"read": [], "write": []}
            try:
                self.assertEqual(client.post(add, {"qty": "0.25"}, **AJAX).status_code, 200)
                revision = 1
                self.assertEqual(client.get(cart).status_code, 200)
                start.wait()
                end = monotonic() + (1800 if sustained else 0)
                while True:
                    before = monotonic()
                    response = client.get(cart)
                    measurements["read"].append(monotonic() - before)
                    self.assertEqual(response.status_code, 200)
                    qty = "0.5" if revision % 2 else "0.25"
                    before = monotonic()
                    response = client.post(update, {"cart_revision": revision, "qty": qty}, **AJAX)
                    measurements["write"].append(monotonic() - before)
                    self.assertEqual(response.status_code, 200)
                    revision += 1
                    self.assertEqual(response.json()["cart_revision"], revision)
                    if monotonic() >= end:
                        break
                    sleep(1)
                row = ShoppingCart.objects.get(session_id=client.session.session_key, buyer_id=buyer_id)
                self.assertEqual((row.revision, row.items), (revision, {str(product.pk): qty}))
                return measurements
            except Exception:
                start.abort()
                raise
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=users) as pool:
            results = list(pool.map(exercise, clients))
        self.assertFalse(StockMovement.objects.exists())
        for operation, limit in (("read", 2), ("write", 3)):
            samples = sorted(value for result in results for value in result[operation])
            p95 = samples[ceil(.95 * len(samples)) - 1]
            print(f"MD13 {users} sessions {operation}: n={len(samples)} p95={p95:.3f}s")
            if sustained:
                self.assertGreaterEqual(len(samples), 100)
                self.assertLessEqual(p95, limit)
