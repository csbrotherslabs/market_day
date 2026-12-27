from hashlib import sha256
from unittest.mock import AsyncMock, patch

from celery.exceptions import Reject
from cryptography.fernet import Fernet, InvalidToken
from django.core.management import CommandError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils.timezone import now

from core_app import md13_ops as ops
from core_app.md13_recovery import canonical, seal, unpack, rehearse
from core_app.tasks import process_recovery_request
from core_app.communications.config import CommunicationConfig
from core_app.payments.config import PaymentConfig


class Controls(SimpleTestCase):
    @override_settings(MD13_EMERGENCY_STOP=True, MD13_TELEMETRY=True)
    def test_pause(self):
        request = RequestFactory().post("/private/?token=PRIVATE", {"otp": "PRIVATE"}, HTTP_X_REQUEST_ID="PRIVATE")
        with self.assertLogs(ops.log, "INFO") as logs:
            response = ops.OperationsMiddleware(lambda r: self.fail())(request)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("PRIVATE", str(logs.output))
        self.assertIn(response["X-Request-ID"], str(logs.output))
        with self.assertRaises(Reject) as raised:
            process_recovery_request("invalid", "invalid")
        self.assertTrue(raised.exception.requeue)

    @override_settings(MD13_EMERGENCY_STOP=True)
    async def test_socket_closed(self):
        from marketflow_project.asgi import application
        send = AsyncMock()
        await application({"type": "websocket"}, AsyncMock(), send)
        send.assert_awaited_once_with({"type": "websocket.close", "code": 4403})

    def test_backup(self):
        key = Fernet.generate_key()
        meta = dict(database=sha256(b"db").hexdigest(), media=sha256(b"photo").hexdigest())
        archive = seal(key, b"db", b"photo", meta)
        self.assertEqual(unpack(key, archive, meta), (b"db", b"photo"))
        with self.assertRaises(InvalidToken):
            unpack(Fernet.generate_key(), archive, meta)
        with self.assertRaises(InvalidToken):
            unpack(key, archive[:20] + b"!" + archive[21:], meta)
        with self.assertRaises(CommandError):
            unpack(key, archive, {})

    @override_settings(DJANGO_ENV="alpha")
    def test_reject_alpha(self):
        with self.assertRaises(CommandError):
            rehearse("missing")

    def test_cast_preserves_values(self):
        expr = "(ARRAY['a'::character varying])::text[]"
        self.assertEqual(canonical(expr), "ARRAY[('a'::character varying)::text]")
        self.assertNotEqual(canonical(expr), canonical(expr.replace("'a'", "'b'")))

    @patch("core_app.md13_ops.broker")
    def test_heartbeat(self, broker):
        ops.heartbeat()
        broker.return_value.__enter__.return_value.set.assert_called_once_with(
            ops.queue() + ":heartbeat", "1", ex=60)


class Monitoring(TestCase):
    @override_settings(MD13_TELEMETRY=True, MD8_COMMUNICATION=CommunicationConfig("test", "mock", 10),
                       MD9_PAYMENT=PaymentConfig("test", "mock", 10))
    @patch("core_app.md13_ops.broker")
    def test_metrics(self, broker):
        client = broker.return_value.__enter__.return_value
        client.exists.return_value = 1
        client.llen.return_value = 0
        values = ops.metrics()
        self.assertEqual(ops.report(values)["alerts"], [])
        client.exists.return_value = 0
        client.llen.return_value = 25
        values = ops.metrics()
        self.assertEqual([a["code"] for a in ops.report(values)["alerts"]], ["worker", "backlog"])
        self.assertTrue(all(a["escalate"] for a in ops.report(values, 15)["alerts"]))
        self.assertEqual(ops.report(values, 30)["alerts"][0]["action"], "contain")

    def test_stalled_message(self):
        from datetime import timedelta
        from core_app.tests.test_md8_gateway import D_CONFIG, enqueue, make_claim, prepared
        with override_settings(**D_CONFIG):
            claim = make_claim()
            template, _ = prepared(claim)
            enqueue(claim, template)
            with patch("core_app.md13_ops.now", return_value=now() + timedelta(minutes=6)):
                self.assertEqual(ops.metrics()["stalled"], 1)

    def test_database_alarm(self):
        from django.db import OperationalError
        with patch("core_app.md13_ops.MigrationExecutor", side_effect=OperationalError("PRIVATE")):
            status = ops.report(ops.metrics())
        self.assertEqual(status["alerts"][0]["severity"], "P0")
        self.assertNotIn("PRIVATE", str(status))
