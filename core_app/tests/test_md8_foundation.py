"""MD8.A targeted tests: synthetic metadata only, no network or database required."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from core_app.communications.config import CommunicationConfig, load_config
from core_app.communications.contracts import (
    Channel, ConsentDecision, ConsentEvidence, DeliveryIntent, Purpose,
    SubmissionOutcome, TemplateApproval, TemplateVersion,
)
from core_app.communications.mock import CommunicationDenied, MockGateway, MockTransport


class CommunicationFoundationTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 24, 10, tzinfo=timezone.utc)
        self.subject = uuid4()
        self.template = TemplateVersion(uuid4(), 1, Channel.WHATSAPP, Purpose.AUTHENTICATION,
                                        "en", TemplateApproval.SYNTHETIC)
        self.evidence = ConsentEvidence(uuid4(), self.subject, Channel.WHATSAPP,
                                        Purpose.AUTHENTICATION, ConsentDecision.OPT_IN, 1,
                                        self.now, self.now + timedelta(minutes=5))
        self.intent = DeliveryIntent(uuid4(), self.subject, self.template, self.evidence,
                                     self.now + timedelta(minutes=5))
        self.config = CommunicationConfig("test", "mock", 2)

    def gateway(self, outcome=SubmissionOutcome.ACCEPTED):
        return MockGateway(self.config, (MockTransport(Channel.WHATSAPP, outcome),))

    def test_default_disabled_and_invalid_config(self):
        self.assertEqual(load_config("development", {}).mode, "disabled")
        for values in (
            {"MD8_COMMUNICATION_MODE": "live"},
            {"MD8_COMMUNICATION_MODE": "mock"},
            {"MD8_DAILY_ATTEMPT_LIMIT": "-1"},
            {"MD8_DAILY_ATTEMPT_LIMIT": "99999999999999999999"},
            {"MD8_USAGE_ALERT_PERCENT": "0"},
            {"MD8_TRANSPORT_TIMEOUT_SECONDS": "31"},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                load_config("development", values)
        with self.assertRaises(ValueError):
            load_config("production", {"MD8_COMMUNICATION_MODE": "mock", "MD8_DAILY_ATTEMPT_LIMIT": "2"})
        with self.assertRaises(CommunicationDenied):
            MockGateway(load_config("production", {}), ())

    def test_no_real_transport_injection(self):
        with self.assertRaises(CommunicationDenied):
            MockGateway(self.config, (object(),))
        with self.assertRaises(CommunicationDenied):
            MockGateway(self.config, (MockTransport(Channel.SMS), MockTransport(Channel.SMS)))

    def test_synthetic_acceptance_is_not_delivery_and_idempotency(self):
        gateway = self.gateway()
        receipt = gateway.submit(self.intent, now=self.now)
        self.assertEqual(receipt.outcome, SubmissionOutcome.ACCEPTED)
        self.assertEqual(receipt, gateway.submit(self.intent, now=self.now))
        self.assertEqual(gateway.usage()["attempts"], 1)
        with self.assertRaises(CommunicationDenied):
            gateway.submit(replace(self.intent, expires_at=self.now + timedelta(minutes=4)), now=self.now)
        self.assertNotIn(str(self.subject), repr(self.intent))
        self.assertNotIn(str(self.subject), repr(gateway.usage()))

    def test_consent_and_template_scope(self):
        gateway = self.gateway()
        invalid = (
            replace(self.intent, evidence=replace(self.evidence, subject=uuid4())),
            replace(self.intent, evidence=replace(self.evidence, channel=Channel.SMS)),
            replace(self.intent, evidence=replace(self.evidence, purpose=Purpose.MARKETING)),
            replace(self.intent, evidence=replace(self.evidence, decision=ConsentDecision.OPT_OUT)),
            replace(self.intent, template=replace(self.template, approval=TemplateApproval.APPROVED)),
            replace(self.intent, template=replace(self.template, approval=TemplateApproval.DRAFT)),
            replace(self.intent, template=replace(self.template, locale="untrusted content")),
            replace(self.intent, evidence=replace(self.evidence, policy_version=0)),
            replace(self.intent, evidence=replace(self.evidence, expires_at=None)),
            replace(self.intent, evidence=replace(self.evidence, recorded_at=self.now + timedelta(seconds=1))),
            replace(self.intent, expires_at=self.now),
        )
        for intent in invalid:
            with self.subTest(intent=intent.request_id), self.assertRaises(CommunicationDenied):
                gateway.submit(intent, now=self.now)
        self.assertEqual(gateway.usage()["attempts"], 0)

    def test_expired_and_naive_timestamp_rejected(self):
        gateway = self.gateway()
        for now in (self.now + timedelta(minutes=5), self.now.replace(tzinfo=None)):
            with self.assertRaises(CommunicationDenied):
                gateway.submit(self.intent, now=now)

    def test_unknown_outcome_does_not_trigger_fallback(self):
        gateway = self.gateway(SubmissionOutcome.UNKNOWN)
        receipt = gateway.submit(self.intent, now=self.now)
        self.assertEqual(receipt.outcome, SubmissionOutcome.UNKNOWN)
        self.assertIsNone(receipt.provider_reference)
        self.assertEqual(gateway.submit(self.intent, now=self.now), receipt)
        self.assertEqual(gateway.usage()["attempts"], 1)

    def test_attempt_cap_and_alert(self):
        gateway = self.gateway()
        for _ in range(2):
            gateway.submit(replace(self.intent, request_id=uuid4()), now=self.now)
        self.assertEqual(gateway.usage(), {"attempts": 2, "limit": 2, "alert": True})
        with self.assertRaises(CommunicationDenied):
            gateway.submit(replace(self.intent, request_id=uuid4()), now=self.now)

    def test_concurrent_mock_budget(self):
        gateway = self.gateway()
        def attempt(_):
            try:
                gateway.submit(replace(self.intent, request_id=uuid4()), now=self.now)
                return True
            except CommunicationDenied:
                return False
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(attempt, range(12))), 2)
        self.assertEqual(gateway.usage()["attempts"], 2)

    def test_partitioned_channel_no_automatic_sms(self):
        gateway = self.gateway()
        sms = replace(self.intent, template=replace(self.template, channel=Channel.SMS),
                      evidence=replace(self.evidence, channel=Channel.SMS))
        with self.assertRaises(CommunicationDenied):
            gateway.submit(sms, now=self.now)
        self.assertEqual(gateway.usage()["attempts"], 0)

    def test_mock_daily_reset_and_backward_clock(self):
        gateway = self.gateway()
        gateway.submit(self.intent, now=self.now)
        next_day = self.now + timedelta(days=1)
        next_intent = replace(self.intent, request_id=uuid4(), expires_at=next_day + timedelta(minutes=5),
                              evidence=replace(self.evidence, recorded_at=next_day,
                                               expires_at=next_day + timedelta(minutes=5)))
        gateway.submit(next_intent, now=next_day)
        self.assertEqual(gateway.usage()["attempts"], 1)
        with self.assertRaises(CommunicationDenied):
            gateway.submit(self.intent, now=self.now)
