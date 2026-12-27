"""Synthetic checkout acceptance, including durable PostgreSQL guards."""
import json
from uuid import uuid4
from io import StringIO
from django.core.management import call_command
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app.models import Order, PaymentIntent, MockCollection, PaymentCallback, LedgerJournal
from core_app.ordering import place_order, seller_transition, cancel_locked_order
from core_app.payments import checkout
from core_app.payments.config import PaymentConfig
from core_app.payments.ledger import Approvals
from core_app.payments.mock import PaymentDenied
from core_app.payments.webhook import signature
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff

@override_settings(DJANGO_ENV="test", MD9_PAYMENT=PaymentConfig("test","mock",100), MD9_WEBHOOK_KEY="a"*64)
class PaymentCheckoutTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL payment guards required")
        self.buyer, self.product, _, _ = multi_fixture()
        market = self.product.store.market
        self.approvals = Approvals(*[staff("payment-"+cap,market,"FINANCE_READ","FINANCE_"+cap)
                                    for cap in ("PREPARE","REVIEW","AUTHORIZE")])
        self.cart,self.token=quote_order(self.buyer,[self.product])
        self.order=place_order(self.buyer,self.cart,self.token,"Synthetic delivery","","123")[0]
        self.intent=self.order.payment_intents.get()

    def submit(self, scenario="succeeded"):
        return checkout.submit(self.buyer,self.order.pk,self.intent.pk,"MTN",scenario=scenario)

    def verify(self):
        return checkout.verify(self.buyer,self.order.pk,self.intent.pk)

    def test_exact_value_replay_and_funding_gate(self):
        self.assertFalse(checkout.funded(self.order))
        with self.assertRaises(ValueError):
            seller_transition(self.order,self.product.seller,"confirm")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.order.items.update(seller_stage="CONFIRMED")
        replay,created=place_order(self.buyer,self.cart,self.token,"Synthetic delivery","","123")
        self.assertFalse(created)
        self.assertEqual(replay.pk,self.order.pk)
        self.assertEqual(PaymentIntent.objects.count(),1)
        self.assertEqual(self.intent.amount_minor, int(self.order.total*100))
        self.assertEqual(self.submit().state,"pending")
        self.assertEqual(self.submit().state,"pending")
        self.assertEqual(MockCollection.objects.count(),1)
        self.assertEqual(self.verify().state,"verified")
        with self.assertRaises(ValueError):
            checkout.require_funding(self.order)
        j=checkout.post_verified(self.intent.pk,self.approvals)
        self.assertEqual(j.total_minor,self.intent.amount_minor)
        self.assertTrue(checkout.funded(self.order))
        self.assertEqual(checkout.post_verified(self.intent.pk,self.approvals).pk,j.pk)
        self.assertEqual(LedgerJournal.objects.count(),1)
        out=StringIO()
        call_command("check_payment_integrity",stdout=out)
        self.assertIn("Invalid funding journals: 0",out.getvalue())
        self.assertTrue(seller_transition(self.order,self.product.seller,"confirm"))
        with self.assertRaises(ValueError):
            checkout.require_cancellable(self.order)

    def test_unknown_hold_then_failed_retry(self):
        self.assertEqual(self.submit("unknown").state,"uncertain")
        with self.assertRaises(PaymentDenied):
            checkout.abandon(self.buyer,self.order.pk,self.intent.pk)
        self.assertEqual(checkout.retry(self.buyer,self.order.pk).pk,self.intent.pk)
        checkout.resolve_mock_provider(self.intent.pk,"failed")
        self.assertEqual(self.verify().state,"failed")
        new=checkout.retry(self.buyer,self.order.pk)
        self.assertNotEqual(new.pk,self.intent.pk)
        self.assertEqual(checkout.abandon(self.buyer,self.order.pk,new.pk).state,"cancelled")
        checkout.require_cancellable(self.order)
        self.assertFalse(checkout.funded(self.order))

    def test_callback_signed_independent_and_idempotent(self):
        self.submit()
        row=MockCollection.objects.get(intent=self.intent)
        event=dict(event_key=str(uuid4()),intent_id=str(self.intent.pk),reference=row.reference,
                   status=row.status,amount_minor=row.amount_minor,currency=row.currency)
        ts=str(int(timezone.now().timestamp()))
        def send(payload, forged=False):
            raw=json.dumps(payload).encode()
            return self.client.post(reverse("mock_payment_webhook"),raw,content_type="application/json",
                HTTP_X_MD9_TIMESTAMP=ts,HTTP_X_MD9_SIGNATURE="b"*64 if forged else signature("a"*64,ts,raw))
        self.assertEqual(send(event,True).status_code,403)
        self.assertEqual(send(event|{"amount_minor":1}).status_code,400)
        self.assertEqual(send(event).status_code,204)
        self.assertEqual(send(event).status_code,204)
        self.assertEqual(PaymentCallback.objects.count(),1)
        self.assertEqual(send(event|{"status":"failed"}).status_code,400)
        self.assertFalse(checkout.funded(self.order))

    def test_ownership_permissions_and_database_bypass(self):
        outsider=User.objects.create_user("unrelated-payment")
        with self.assertRaises(PermissionDenied):
            checkout.retry(outsider,self.order.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.filter(pk=self.order.pk).update(financial_version=0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentIntent.objects.filter(pk=self.intent.pk).update(amount_minor=1)
        self.submit()
        self.verify()
        with self.assertRaises(PermissionDenied):
            checkout.post_verified(self.intent.pk,Approvals(self.buyer,self.approvals.reviewer,self.approvals.authorizer))
        with self.assertRaises(PermissionDenied):
            checkout.post_verified(self.intent.pk,Approvals(self.approvals.preparer,self.approvals.preparer,self.approvals.authorizer))
        self.assertFalse(LedgerJournal.objects.exists())

    def test_disabled_legacy_path_and_mock_unavailable(self):
        with override_settings(MD9_PAYMENT=PaymentConfig("test")):
            with self.assertRaises(PaymentDenied):
                self.submit()
            self.assertEqual(self.client.post(reverse("mock_payment_webhook")).status_code,404)
            cart,token=quote_order(self.buyer,[self.product])
            order=place_order(self.buyer,cart,token,"Legacy synthetic delivery","","123")[0]
            self.assertEqual(order.financial_version,0)
            self.assertFalse(order.payment_intents.exists())

    def test_buyer_status_and_private_navigation(self):
        self.client.force_login(self.buyer)
        url=reverse("buyer_payment",args=[self.order.pk])
        self.assertContains(self.client.get(url),"Test payment only")
        self.assertEqual(self.client.post(url,{"action":"submit","intent":self.intent.pk,"network":"MTN","amount":"1"}).status_code,302)
        self.assertContains(self.client.get(url),"Awaiting verification")
        self.assertEqual(MockCollection.objects.get(intent=self.intent).amount_minor,self.intent.amount_minor)
        outsider=User.objects.create_user("second-buyer-payment")
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(url).status_code,404)
