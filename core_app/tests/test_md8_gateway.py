import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone

from core_app.communications import gateway as g, otp
from core_app.communications.adapters import MockMetaAdapter, MockSMSAdapter
from core_app.communications.budget import current_usage
from core_app.communications.config import CommunicationConfig
from core_app.communications.contracts import SubmissionOutcome, SubmissionReceipt
from core_app.communications.mock import CommunicationDenied
from core_app.communications.phone_identity import stage
from core_app.communications.webhook import _signature
from core_app.models import (CommunicationTemplate, CommunicationConsent, CommunicationOutbox,
    CommunicationAttempt, CommunicationEvent, PhoneIdentity)
from core_app.tasks import process_communication_outbox
from core_app.tests.test_md8_otp import CONFIG, CODE, P1

D_CONFIG = dict(CONFIG, MD8_WEBHOOK_KEY=Fernet.generate_key().decode())


def make_claim():
    req = stage(session_id="mock-gateway-fixture", phone=P1, purpose="REGISTER", first_name="Synthetic")
    with patch("core_app.communications.otp.secrets.randbelow", return_value=int(CODE)):
        assert otp.issue(request_id=req, session_id="mock-gateway-fixture")
    user = otp.verify(request_id=req, session_id="mock-gateway-fixture", code=CODE).user
    return PhoneIdentity.objects.get(user=user)


def prepared(claim, channel="whatsapp", code="order_update"):
    template = g.publish_template(code=code,version=1,channel=channel)
    consent = g.record_consent(actor_id=claim.user_id, claim_id=claim.pk,channel=channel,
                               purpose=template.purpose, decision="opt_in")
    return template, consent


def enqueue(claim, template, key=None, expires=None):
    return g.enqueue(event_key=key or uuid4(),claim_id=claim.pk,template_id=template.pk,
                     expires_at=expires or timezone.now()+timedelta(hours=1))


def callback(client, attempt, state, event=None, stamp=None, provider=None, ref=None, sign=True, raw=None):
    provider = provider or attempt.provider
    stamp = str(int(timezone.now().timestamp())) if stamp is None else str(stamp)
    event = event or uuid4()
    body = raw if raw is not None else json.dumps({"event_key":str(event),"attempt_id":str(attempt.pk),
                    "reference":ref or attempt.reference,"state":state}).encode()
    signature = _signature(provider,stamp,body) if sign else "0"*64
    return client.post(reverse("mock_communication_webhook",args=[provider]),data=body,
        content_type="application/json",HTTP_X_MD8_TIMESTAMP=stamp,HTTP_X_MD8_SIGNATURE=signature)


@override_settings(**D_CONFIG)
class GatewayTests(TestCase):
    def setUp(self):
        self.claim=make_claim()

    def test_templates_version_and_pause(self):
        t=g.publish_template(code="order_update",version=1,channel="whatsapp")
        self.assertEqual(t.pk,g.publish_template(code="order_update",version=1,channel="whatsapp").pk)
        with self.assertRaises(CommunicationDenied):
            g.publish_template(code="arbitrary",version=1,channel="whatsapp")
        with self.assertRaises(CommunicationDenied):
            g.publish_template(code="order_update",version=2,channel="whatsapp")
        g.pause_template(t.pk)
        self.assertEqual(g.publish_template(code="order_update",version=1,channel="whatsapp").state,"paused")
        out=StringIO()
        call_command("seed_mock_communication_templates",confirm_synthetic=True,stdout=out)
        self.assertEqual(CommunicationTemplate.objects.count(),10)
        self.assertIn("synthetic approved: 9",out.getvalue())

    def test_consent_scope_and_owner(self):
        t=g.publish_template(code="order_update",version=1,channel="whatsapp")
        with self.assertRaises(CommunicationDenied):
            enqueue(self.claim,t)
        other=User.objects.create_user("other")
        with self.assertRaises(CommunicationDenied):
            g.record_consent(actor_id=other.pk,claim_id=self.claim.pk,channel="whatsapp",purpose="transactional",decision="opt_in")
        g.record_consent(actor_id=self.claim.user_id,claim_id=self.claim.pk,channel="sms",purpose="transactional",decision="opt_in")
        g.record_consent(actor_id=self.claim.user_id,claim_id=self.claim.pk,channel="whatsapp",purpose="marketing",decision="opt_in")
        with self.assertRaises(CommunicationDenied):
            enqueue(self.claim,t)
        with self.assertRaises(CommunicationDenied):
            g.record_consent(actor_id=self.claim.user_id,claim_id=self.claim.pk,channel="whatsapp",purpose="authentication",decision="opt_in")
        t,c=prepared(self.claim)
        _,duplicate=prepared(self.claim)
        self.assertEqual(c.pk,duplicate.pk)
        self.assertEqual(c.revision,1)

    def test_transaction_and_idempotency(self):
        t,_=prepared(self.claim)
        key=uuid4(); expires=timezone.now()+timedelta(hours=1)
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                enqueue(self.claim,t,key,expires)
                raise RuntimeError("rollback")
        self.assertFalse(CommunicationOutbox.objects.exists())
        m=enqueue(self.claim,t,key,expires)
        self.assertEqual(enqueue(self.claim,t,key,expires).pk,m.pk)
        with self.assertRaises(CommunicationDenied):
            enqueue(self.claim,t,key,expires+timedelta(seconds=1))
        other=g.publish_template(code="delivery_update",version=1,channel="whatsapp")
        with self.assertRaises(CommunicationDenied):
            enqueue(self.claim,other,key,expires)
        self.assertEqual(CommunicationOutbox.objects.count(),1)

    def test_meta_sms_and_celery_id_only(self):
        for channel,provider in (("whatsapp","mock_meta"),("sms","mock_sms")):
            t,_=prepared(self.claim,channel)
            m=enqueue(self.claim,t)
            self.assertIsNone(process_communication_outbox(str(m.pk)))
            m.refresh_from_db()
            self.assertEqual((m.state,m.attempts),("accepted",1))
            attempt=m.delivery_attempts.get()
            self.assertEqual((attempt.provider,attempt.outcome),(provider,"accepted"))
            g.process(m.pk)
            self.assertEqual(m.delivery_attempts.count(),1)
        out=StringIO()
        call_command("check_communication_delivery_integrity",stdout=out)
        self.assertIn("integrity passed",out.getvalue())

    def test_revocation_before_and_after_reservation(self):
        t,c=prepared(self.claim)
        m=enqueue(self.claim,t)
        g.record_consent(actor_id=self.claim.user_id,claim_id=self.claim.pk,channel=t.channel,
            purpose=t.purpose,decision="opt_out")
        g.process(m.pk); m.refresh_from_db()
        self.assertEqual((m.state,m.attempts),("cancelled",0))
        _,new=prepared(self.claim)
        self.assertEqual(new.revision,3)
        m=enqueue(self.claim,t)
        attempt=g.reserve(m.pk)
        g.record_consent(actor_id=self.claim.user_id,claim_id=self.claim.pk,channel=t.channel,
            purpose=t.purpose,decision="opt_out")
        _,latest=prepared(self.claim)
        with patch.object(MockMetaAdapter,"submit") as adapter:
            g.submit_reserved(attempt)
            adapter.assert_not_called()
        m.refresh_from_db()
        self.assertEqual(m.state,"cancelled")
        self.assertEqual(m.delivery_attempts.get().outcome,"cancelled")
        self.assertEqual(CommunicationConsent.objects.count(),5)

    def test_pause_and_revoked_claim_fail_closed(self):
        t,_=prepared(self.claim)
        m=enqueue(self.claim,t)
        attempt=g.reserve(m.pk)
        g.pause_template(t.pk)
        g.submit_reserved(attempt)
        m.refresh_from_db()
        self.assertEqual(m.state,"cancelled")
        t,_=prepared(self.claim,code="delivery_update")
        m=enqueue(self.claim,t)
        PhoneIdentity.objects.filter(pk=self.claim.pk).update(revoked_at=timezone.now())
        g.process(m.pk); m.refresh_from_db()
        self.assertEqual(m.state,"cancelled")

    def test_retry_backoff_and_exhaustion(self):
        t,_=prepared(self.claim); m=enqueue(self.claim,t)
        def reject(adapter,intent,*,now):
            return SubmissionReceipt(intent.request_id,SubmissionOutcome.RETRYABLE_REJECTION)
        with patch.object(MockMetaAdapter,"submit",autospec=True,side_effect=reject):
            g.process(m.pk); m.refresh_from_db()
            self.assertEqual((m.state,m.attempts),("queued",1))
            g.process(m.pk); m.refresh_from_db()
            self.assertEqual(m.attempts,1)
            for expected in (2,3):
                with patch("core_app.communications.gateway.timezone.now",return_value=m.next_at+timedelta(seconds=1)):
                    g.process(m.pk)
                m.refresh_from_db()
                self.assertEqual(m.attempts,expected)
        self.assertEqual((m.state,m.reason),("failed","retry_exhausted"))
        self.assertEqual(m.delivery_attempts.count(),3)

    def test_permanent_rejection_no_fallback(self):
        t,_=prepared(self.claim); m=enqueue(self.claim,t)
        def reject(adapter,intent,*,now):
            return SubmissionReceipt(intent.request_id,SubmissionOutcome.PERMANENT_REJECTION)
        with patch.object(MockMetaAdapter,"submit",autospec=True,side_effect=reject):
            g.process(m.pk)
        m.refresh_from_db()
        self.assertEqual((m.state,m.reason),("failed","rejected"))
        self.assertEqual(CommunicationOutbox.objects.count(),1)

    def test_transport_exception_is_unknown_and_reconciled(self):
        t,_=prepared(self.claim); m=enqueue(self.claim,t)
        with patch.object(MockMetaAdapter,"submit",side_effect=RuntimeError("synthetic crash")):
            g.process(m.pk)
        m.refresh_from_db()
        self.assertEqual(m.state,"unknown")
        g.process(m.pk)
        self.assertEqual(m.delivery_attempts.count(),1)
        a=m.delivery_attempts.get()
        self.assertEqual(callback(self.client,a,"delivered").status_code,204)
        m.refresh_from_db()
        self.assertEqual(m.state,"delivered")
        a.refresh_from_db()
        self.assertEqual(a.outcome,"unknown")

    def test_crash_after_reserve_and_expiry(self):
        t,_=prepared(self.claim); m=enqueue(self.claim,t)
        attempt=g.reserve(m.pk)
        self.assertFalse(g.recover_attempt(attempt))
        a=CommunicationAttempt.objects.get(pk=attempt)
        with patch("core_app.communications.gateway.timezone.now",return_value=a.reserved_at+g.LEASE+timedelta(seconds=1)):
            self.assertTrue(g.recover_attempt(attempt))
            g.submit_reserved(attempt)
        m.refresh_from_db()
        self.assertEqual((m.state,m.attempts),("unknown",1))
        short=enqueue(self.claim,t,expires=timezone.now()+timedelta(seconds=1))
        with patch("core_app.communications.gateway.timezone.now",return_value=short.expires_at+timedelta(seconds=1)):
            g.process(short.pk)
        short.refresh_from_db()
        self.assertEqual((short.state,short.attempts),("expired",0))

    def test_webhook_signature_correlates_and_monotonic(self):
        t,_=prepared(self.claim); m=enqueue(self.claim,t); g.process(m.pk)
        a=m.delivery_attempts.get()
        client=Client(enforce_csrf_checks=True)
        self.assertEqual(callback(client,a,"read",sign=False).status_code,403)
        self.assertEqual(callback(client,a,"read",stamp=int(timezone.now().timestamp())-301).status_code,403)
        self.assertEqual(callback(client,a,"read",provider="mock_sms").status_code,400)
        self.assertEqual(callback(client,a,"read",ref="mock_meta-"+uuid4().hex).status_code,400)
        self.assertFalse(CommunicationEvent.objects.exists())
        event=uuid4()
        self.assertEqual(callback(client,a,"read",event=event).status_code,204)
        self.assertEqual(callback(client,a,"read",event=event).status_code,204)
        self.assertEqual(callback(client,a,"delivered",event=event).status_code,400)
        self.assertEqual(callback(client,a,"delivered").status_code,204)
        m.refresh_from_db()
        self.assertEqual(m.state,"read")
        self.assertEqual(CommunicationEvent.objects.count(),2)
        self.assertEqual(CommunicationEvent.objects.filter(applied=True).count(),1)
        self.assertEqual(callback(client,a,"read",raw=b'{"event_key":"a","event_key":"b"}').status_code,400)

    def test_shared_otp_budget_and_alert(self):
        t,_=prepared(self.claim)
        with override_settings(MD8_COMMUNICATION=CommunicationConfig("test","mock",2)):
            m=enqueue(self.claim,t)
            g.process(m.pk)
            _,used,limit,alert=current_usage()
            self.assertEqual((used,limit,alert),(2,2,True))
            m2=enqueue(self.claim,t); g.process(m2.pk); m2.refresh_from_db()
            self.assertEqual((m2.state,m2.reason,m2.attempts),("queued","budget",0))
            out=StringIO(); call_command("check_communication_usage",stdout=out)
            self.assertIn("reservation count: 2",out.getvalue())
            self.assertIn("paid cost: zero",out.getvalue())

    def test_dispatch_bounds_and_disabled_mode(self):
        t,_=prepared(self.claim); m=enqueue(self.claim,t)
        with self.assertRaises(CommandError):
            call_command("dispatch_mock_communications")
        with override_settings(CELERY_BROKER_URL="redis://127.0.0.1:6379/0"):
            with patch.object(process_communication_outbox,"apply_async") as queue:
                call_command("dispatch_mock_communications",confirm_synthetic=True,via_celery=True,stdout=StringIO())
                queue.assert_called_once_with(args=[str(m.pk)],retry=False)
        with override_settings(MD8_WEBHOOK_KEY=""):
            self.assertFalse(g.enabled())
            self.assertEqual(self.client.post(reverse("mock_communication_webhook",args=["mock_meta"])).status_code,404)
            self.assertIsNone(process_communication_outbox(str(m.pk)))
        m.refresh_from_db()
        self.assertEqual(m.state,"queued")

    @skipUnless(connection.vendor=="postgresql","PostgreSQL retained evidence triggers")
    def test_db_guards(self):
        t,c=prepared(self.claim); m=enqueue(self.claim,t)
        g.process(m.pk); a=m.delivery_attempts.get()
        self.assertEqual(callback(self.client,a,"delivered").status_code,204)
        event=CommunicationEvent.objects.get()
        mutations=(
            lambda: CommunicationTemplate.objects.filter(pk=t.pk).update(body="forged"),
            lambda: CommunicationConsent.objects.filter(pk=c.pk).update(decision="opt_out"),
            lambda: CommunicationOutbox.objects.filter(pk=m.pk).update(state="read"),
            lambda: CommunicationAttempt.objects.filter(pk=a.pk).update(outcome="unknown"),
            lambda: CommunicationEvent.objects.filter(pk=event.pk).update(state="read"),
        )
        for mutation in mutations:
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutation()


@override_settings(**D_CONFIG)
@skipUnless(connection.vendor=="postgresql","PostgreSQL concurrency")
class GatewayConcurrency(TransactionTestCase):
    def test_duplicate_workers_single_reservation(self):
        claim=make_claim(); t,_=prepared(claim); m=enqueue(claim,t)
        barrier=Barrier(2)
        def worker(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10); g.process(m.pk)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(2) as executor:
            list(executor.map(worker,range(2)))
        m.refresh_from_db()
        self.assertEqual((m.state,m.attempts),("accepted",1))
        self.assertEqual(m.delivery_attempts.count(),1)


@override_settings(**D_CONFIG)
class GatewayMigration(TransactionTestCase):
    def test_upgrade_and_retained_downgrade_refusal(self):
        from django.db.migrations.executor import MigrationExecutor
        before=("core_app","0041_phone_otp"); after=("core_app","0042_communication_gateway")
        MigrationExecutor(connection).migrate([before])
        try:
            claim=make_claim()
            MigrationExecutor(connection).migrate([after])
            # Current gateway also consults E source evidence; migrate the additive
            # empty successor before exercising current runtime code.
            ex=MigrationExecutor(connection); ex.migrate(ex.loader.graph.leaf_nodes())
            t,_=prepared(claim); m=enqueue(claim,t); g.process(m.pk)
            self.assertEqual(PhoneIdentity.objects.get(pk=claim.pk).user_id,claim.user_id)
            with self.assertRaisesMessage(RuntimeError,"Refuse downgrade with retained communication evidence"):
                MigrationExecutor(connection).migrate([before])
        finally:
            ex=MigrationExecutor(connection); ex.migrate(ex.loader.graph.leaf_nodes())
