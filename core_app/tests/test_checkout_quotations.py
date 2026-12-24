"""MD4.C: durable checkout terms and transaction reconciliation."""
from datetime import timedelta
from decimal import Decimal as D
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from core_app.tests.order_fixtures import synthetic_order_drift
from django.core import signing
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import RestrictedError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core_app.models import CheckoutQuote, Order, OrderItem, Product, StockMovement
from core_app.ordering import cart_lines, issue_quote, place_order
from core_app.quotations import QUOTE_SALT, quote_token, snapshot_valid
from core_app.tests.test_cart_governance import fixtures


class CheckoutQuotationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer, cls.product = fixtures()
        cls.other = User.objects.create_user("quote-other-buyer")

    def cart(self, qty="0.75"):
        return {str(self.product.pk): qty}

    def issue(self, cart=None, **kwargs):
        cart = cart or self.cart()
        items, _, _, total = cart_lines(cart)
        return issue_quote(self.buyer, items, total, **kwargs)

    def place(self, token, cart=None, **kwargs):
        return place_order(self.buyer, cart or self.cart(), token, "Synthetic address", "", "123", **kwargs)

    def test_durable_terms_refresh_and_consumption(self):
        first = self.issue()
        second = self.issue()
        record = CheckoutQuote.objects.get()
        self.assertEqual(signing.loads(first, salt=QUOTE_SALT)["key"], signing.loads(second, salt=QUOTE_SALT)["key"])
        self.assertEqual(record.expires_at - record.issued_at, timedelta(seconds=900))
        self.assertTrue(snapshot_valid(record))
        self.assertEqual(record.snapshot["currency"], "GHS")
        self.assertEqual(record.snapshot["total"], "22.52")
        row = record.snapshot["lines"][0]
        self.assertEqual((row["product_name"], row["store_name"], row["quantity"], row["line_total"]),
                         (self.product.name, self.product.store.name, "0.75", "7.52"))
        self.assertFalse(StockMovement.objects.exists())
        order, created = self.place(first)
        self.assertTrue(created)
        self.assertEqual(order.checkout_quote_id, record.pk)
        self.assertEqual(order.total, D("22.52"))
        replay, created = self.place(second)
        self.assertFalse(created)
        self.assertEqual(replay.pk, order.pk)
        self.assertEqual(StockMovement.objects.count(), 1)
        self.assertNotEqual(signing.loads(self.issue(), salt=QUOTE_SALT)["key"], str(record.pk))

    def test_refresh_does_not_extend_expiry_and_resigned_expired_quote_fails(self):
        self.issue()
        record = CheckoutQuote.objects.get()
        with patch("core_app.quotations.timezone.now", return_value=record.expires_at - timedelta(seconds=1)):
            self.assertEqual(signing.loads(self.issue(), salt=QUOTE_SALT)["key"], str(record.pk))
        with patch("core_app.ordering.timezone.now", return_value=record.expires_at):
            with self.assertRaisesMessage(ValueError, "expired"):
                self.place(quote_token(record))
            fresh = self.issue()
        self.assertNotEqual(signing.loads(fresh, salt=QUOTE_SALT)["key"], str(record.pk))
        self.assertFalse(Order.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_tampering_wrong_buyer_missing_quote_and_invalid_context(self):
        token = self.issue(cart_context=["scope", 2])
        signed = signing.loads(token, salt=QUOTE_SALT)
        for bad in ("invalid", signing.dumps({**signed, "key": str(uuid4())}, salt=QUOTE_SALT),
                    signing.dumps({**signed, "fingerprint": "0"*64}, salt=QUOTE_SALT),
                    signing.dumps({"buyer": self.buyer.pk}, salt=QUOTE_SALT)):
            with self.assertRaises(ValueError):
                self.place(bad, cart_context=["scope", 2])
        with self.assertRaises(ValueError):
            self.place(token, cart_context=["other-scope", 2])
        with self.assertRaises(ValueError):
            place_order(self.other, self.cart(), token, "Address", "", "123", cart_context=["scope", 2])
        self.assertFalse(Order.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_legacy_quote_can_acknowledge_only_existing_historical_order(self):
        key = uuid4()
        token = signing.dumps({"buyer": self.buyer.pk, "key": str(key)}, salt=QUOTE_SALT)
        with self.assertRaises(ValueError):
            self.place(token)
        historical = Order.objects.create(buyer=self.buyer, checkout_key=key, subtotal=7, delivery_fee=15, total=22,
                                          market=self.product.store.market, delivery_address="Legacy")
        replay, created = self.place(token)
        self.assertFalse(created)
        self.assertEqual(replay.pk, historical.pk)
        self.assertIsNone(replay.checkout_quote_id)
        self.assertFalse(CheckoutQuote.objects.exists())

    def test_regular_discount_identity_change_and_inventory_recheck(self):
        Product.objects.filter(pk=self.product.pk).update(price=12, discount_price=D("10.02"))
        token = self.issue()
        Product.objects.filter(pk=self.product.pk).update(price=13)
        with self.assertRaisesMessage(ValueError, "changed"):
            self.place(token)
        token = self.issue()
        Product.objects.filter(pk=self.product.pk).update(name="Changed identity")
        with self.assertRaisesMessage(ValueError, "changed"):
            self.place(token)
        token = self.issue()
        Product.objects.filter(pk=self.product.pk).update(available_qty=D(".25"))
        with self.assertRaises(ValueError):
            self.place(token)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_financial_overflow_refuses_quote_and_order(self):
        Product.objects.filter(pk=self.product.pk).update(price=D("99999990.00"))
        with self.assertRaisesMessage(ValueError, "storage capacity"):
            self.issue(self.cart("1"))
        self.assertFalse(CheckoutQuote.objects.exists())
        self.assertFalse(Order.objects.exists())

    def test_quote_terms_are_immutable_and_order_protects_record(self):
        token = self.issue()
        order, _ = self.place(token)
        record = order.checkout_quote
        if connection.vendor == "postgresql":
            with self.assertRaises(IntegrityError), transaction.atomic():
                CheckoutQuote.objects.filter(pk=record.pk).update(fingerprint="bad")
        with self.assertRaises(RestrictedError):
            record.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.filter(pk=order.pk).update(checkout_key=uuid4())

    def test_integrity_detects_order_drift_not_current_offer_change(self):
        order, _ = self.place(self.issue())
        Product.objects.filter(pk=self.product.pk).update(name="Later listing", price=20)
        out = StringIO()
        call_command("check_order_integrity", stdout=out)
        self.assertIn("invalid durable quote snapshots: 0", out.getvalue())
        self.assertIn("orders differing from durable quotes: 0", out.getvalue())
        self.assertNotIn("Synthetic address", out.getvalue())
        with synthetic_order_drift("line"):
            OrderItem.objects.filter(order=order).update(line_total=1)
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_order_integrity", stdout=out)
        self.assertIn("orders differing from durable quotes: 1", out.getvalue())
        self.assertEqual(order.checkout_quote.snapshot["total"], "22.52")

    def test_integrity_detects_lost_quote_link(self):
        order, _ = self.place(self.issue())
        with synthetic_order_drift("order"):
            Order.objects.filter(pk=order.pk).update(checkout_quote=None)
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_order_integrity", stdout=out)
        self.assertIn("keyed orders missing existing durable quote link: 1", out.getvalue())

    def test_http_shows_expiry_reuses_quote_and_keeps_session_secret_private(self):
        self.client.force_login(self.buyer)
        self.client.post(reverse("add_to_cart", args=[self.product.pk]), {"qty": "0.75"})
        page = self.client.get(reverse("buyer_checkout"))
        self.assertContains(page, "Quote valid until")
        self.assertEqual(page.context["quote_expires_at"], CheckoutQuote.objects.get().expires_at)
        self.assertNotIn(self.client.session.session_key, str(CheckoutQuote.objects.get().cart_context))
        self.assertNotIn(self.client.session.session_key, str(signing.loads(page.context["quote"], salt=QUOTE_SALT)))
        self.client.get(reverse("buyer_checkout"))
        self.assertEqual(CheckoutQuote.objects.count(), 1)


class QuoteMigrationTests(TransactionTestCase):
    def test_legacy_orders_preserved_and_reverse_refuses_quote_loss(self):
        from django.db.migrations.executor import MigrationExecutor
        before = ("core_app", "0023_shopping_cart")
        after = ("core_app", "0024_checkout_quotes")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        key = uuid4()
        buyer = old.get_model("auth", "User").objects.create(username="quote-historical-migration")
        order = old.get_model("core_app", "Order").objects.create(buyer_id=buyer.pk, checkout_key=key,
            subtotal=D("7.52"), delivery_fee=D("15.00"), total=D("22.52"), delivery_address="Legacy")
        try:
            MigrationExecutor(connection).migrate([after])
            migrated = MigrationExecutor(connection).loader.project_state([after]).apps
            preserved = migrated.get_model("core_app", "Order").objects.get(pk=order.pk)
            self.assertEqual((preserved.checkout_key, preserved.checkout_quote_id, preserved.total),
                             (key, None, D("22.52")))
            self.assertFalse(CheckoutQuote.objects.exists())
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            # Actual new quote evidence makes rollback unsafe, even without consumption.
            new_buyer, product = fixtures()
            items, _, _, total = cart_lines({str(product.pk): "0.75"})
            issue_quote(new_buyer, items, total)
            with self.assertRaisesMessage(RuntimeError, "preserve evidence"):
                MigrationExecutor(connection).migrate([before])
            self.assertEqual(CheckoutQuote.objects.count(), 1)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
