"""Synthetic, targeted MD7.E tests; never contact Mapbox or real GPS."""
import json
import time
from copy import deepcopy
from unittest.mock import patch, Mock, AsyncMock
from uuid import uuid4
from asgiref.sync import async_to_sync
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, SimpleTestCase, Client, override_settings
from django.urls import reverse
from django.db import transaction
from core_app import custody, packaging, delivery_tracking as tracking
from core_app.models import Order, Profile
from core_app.order_tracking import set_order_status
from core_app.tests.test_md6_inspection import fixture
from core_app.tests.test_md6_packaging import approve, exact, seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login
from core_app.tracking_socket import request_for, websocket, read_frame


class FakeStore:
    def __init__(self):
        self.states = {}

    def change(self, driver_id, operation):
        state, result = operation(deepcopy(self.states.get(driver_id)))
        if state is None:
            self.states.pop(driver_id, None)
        else:
            self.states[driver_id] = state
        return result

    def read(self, driver_id):
        return deepcopy(self.states.get(driver_id))


@override_settings(MD7_TRACKING_REDIS_URL="redis://synthetic.invalid/0")
class TrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.order, plan, ops, cls.qa = fixture(geographic=True)
        approve(cls.order, plan, ops, cls.qa)
        manifest, _ = packaging.draft(cls.qa, plan.pk, revision=0, packages=exact(plan), key=uuid4())
        seal(cls.qa, plan, manifest, manifest.packages.get())
        cls.release, _ = packaging.release(cls.qa, plan.pk, revision=1, confirmed=True, key=uuid4())
        cls.ops = staff("tracking-ops", cls.order.market, "ORDER_READ", "ORDER_DISPATCH")
        cls.driver = driver("tracking-driver", cls.order.market, cls.ops)
        cls.other = driver("tracking-other", cls.order.market, cls.ops)
        cls.order.refresh_from_db()
        cls.dispatch, _ = custody.dispatch(cls.ops, cls.order.pk, driver_id=cls.driver.pk,
                                          revision=cls.order.lifecycle_revision, key=uuid4())

    def setUp(self):
        self.backend = FakeStore()
        self.patch = patch("core_app.delivery_tracking.store", return_value=self.backend)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def depart(self):
        d = self.dispatch
        custody.decide(self.driver, d.pk, version=d.version, accepted=True, key=uuid4())
        rows = custody.expected_rows(self.release)
        custody.handoff(self.qa, d.pk, version=d.version, rows=rows, key=uuid4())
        custody.handoff(self.driver, d.pk, version=d.version, rows=rows, receive=True, key=uuid4())
        self.order.refresh_from_db()
        with transaction.atomic():
            set_order_status(self.order, "OUT_FOR_DELIVERY", action="DRIVER_OUT", actor=self.driver)

    def sample(self, nonce, seq=1, **kwargs):
        return {"session": nonce, "seq": seq, "latitude": 5.7001, "longitude": -0.1001,
                "accuracy": 10, "observed_at": int(time.time() * 1000)} | kwargs

    def test_scope_consent_exact_receipt_and_departure(self):
        with self.assertRaises(PermissionDenied):
            tracking.start(self.driver, self.order.pk, "browser", True)
        self.depart()
        with self.assertRaises(ValidationError):
            tracking.start(self.driver, self.order.pk, "browser", False)
        with self.assertRaises(PermissionDenied):
            tracking.start(self.other, self.order.pk, "other", True)
        nonce = tracking.start(self.driver, self.order.pk, "browser", True)["session"]
        self.assertEqual(tracking.buyer_update(self.order.buyer, self.order.pk)["state"], "WAITING")
        with self.assertRaises(PermissionDenied):
            tracking.ingest(self.driver, self.order.pk, "wrong", self.sample(nonce))
        with self.assertRaises(PermissionDenied):
            tracking.buyer_update(self.other, self.order.pk)
        state = tracking.ingest(self.driver, self.order.pk, "browser", self.sample(nonce))
        self.assertEqual(state["state"], "NEARBY")
        buyer = tracking.buyer_update(self.order.buyer, self.order.pk)
        self.assertEqual(buyer["coarse_position"], [5.7, -0.1])
        self.assertNotIn("distance_m", buyer)
        self.assertNotIn("lat", buyer)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "OUT_FOR_DELIVERY")
        self.assertEqual(tracking.stop(self.driver, self.order.pk, "browser", nonce)["state"], "STOPPED")
        self.assertEqual(tracking.buyer_update(self.order.buyer, self.order.pk)["state"], "NOT_SHARING")

    def test_replay_old_timestamp_stale_and_revoked(self):
        self.depart()
        nonce = tracking.start(self.driver, self.order.pk, "browser", True)["session"]
        sample = self.sample(nonce)
        tracking.ingest(self.driver, self.order.pk, "browser", sample)
        for value in (sample, self.sample(nonce, 2, observed_at=sample["observed_at"]-40000),
                      self.sample(nonce, 2, latitude="NaN"),
                      self.sample(nonce, 2, accuracy=1001), self.sample(nonce, 2)):
            with self.assertRaises(ValidationError):
                tracking.ingest(self.driver, self.order.pk, "browser", value)
        with patch("core_app.delivery_tracking.time.time", return_value=time.time()+40):
            self.assertEqual(tracking.buyer_update(self.order.buyer, self.order.pk)["state"], "STALE")
        Profile.objects.filter(user=self.driver).update(session_generation=1)
        self.assertEqual(tracking.buyer_update(self.order.buyer, self.order.pk)["state"], "NOT_SHARING")
        with self.assertRaises(PermissionDenied):
            tracking.ingest(self.driver, self.order.pk, "browser", self.sample(nonce, 2))
        self.driver.role_grants.filter(role="DRIVER").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            tracking.buyer_update(self.order.buyer, self.order.pk)

    def test_http_csrf_no_store_logout_and_socket_session(self):
        self.depart()
        driver_client = Client(enforce_csrf_checks=True)
        login(driver_client, self.driver)
        nav = reverse("driver_navigation", args=[self.order.pk])
        page = driver_client.get(nav)
        self.assertContains(page, "Secret address")
        self.assertIn("no-store", page["Cache-Control"])
        url = reverse("driver_tracking_control", args=[self.order.pk, "start"])
        self.assertEqual(driver_client.post(url, {"consent": True}, content_type="application/json").status_code, 403)
        token = driver_client.cookies["csrftoken"].value
        response = driver_client.post(url, {"consent": True}, content_type="application/json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        nonce = response.json()["session"]
        self.assertIn("no-store", response["Cache-Control"])
        status_url = reverse("buyer_tracking_status", args=[self.order.pk])
        login(self.client, self.other)
        self.assertEqual(self.client.get(status_url).status_code, 403)
        login(self.client, self.order.buyer)
        response = self.client.get(status_url)
        self.assertEqual(response.json()["state"], "WAITING")
        self.assertIn("no-store", response["Cache-Control"])
        scope = {"scheme":"ws", "headers":[(b"host", b"testserver"), (b"origin", b"http://testserver"),
            (b"cookie", f"sessionid={self.client.session.session_key}".encode())]}
        # Direct synchronous invocation inside TestCase's outer transaction:
        # don't close the test connection; real ASGI thread still performs cleanup.
        with patch("core_app.tracking_socket.close_old_connections"):
            self.assertEqual(read_frame.__wrapped__(scope, self.order.pk)["state"], "WAITING")
        driver_client.post("/accounts/logout/", HTTP_X_CSRFTOKEN=token)
        self.assertIsNone(self.backend.read(self.driver.pk))
        self.assertEqual(self.client.get(status_url).json()["state"], "NOT_SHARING")
        self.assertTrue(nonce)

    def test_replacement_expiry_and_estimate(self):
        self.depart()
        now = time.time()
        nonce = tracking.start(self.driver, self.order.pk, "browser", True)["session"]
        tracking.ingest(self.driver, self.order.pk, "browser", self.sample(nonce, latitude=5.69))
        with patch("core_app.delivery_tracking.time.time", return_value=now+15):
            sample = self.sample(nonce, 2, latitude=5.692)
            result = tracking.ingest(self.driver, self.order.pk, "browser", sample)
            self.assertIsNotNone(result["eta_minutes"])
            replacement = tracking.start(self.driver, self.order.pk, "new-browser", True)["session"]
            self.assertNotEqual(nonce, replacement)
            with self.assertRaises(PermissionDenied):
                tracking.stop(self.driver, self.order.pk, "browser", nonce)
            self.assertEqual(tracking.buyer_update(self.order.buyer, self.order.pk)["state"], "WAITING")
        with patch("core_app.delivery_tracking.time.time", return_value=now+1900):
            self.assertEqual(tracking.buyer_update(self.order.buyer, self.order.pk)["state"], "NOT_SHARING")

    def test_hold_immediately_blocks_buyer_and_driver(self):
        self.depart()
        nonce = tracking.start(self.driver, self.order.pk, "browser", True)["session"]
        tracking.ingest(self.driver, self.order.pk, "browser", self.sample(nonce))
        custody.issue(self.driver, self.dispatch.pk, version=self.dispatch.version, reason="DAMAGED", key=uuid4())
        with self.assertRaises(PermissionDenied):
            tracking.buyer_update(self.order.buyer, self.order.pk)
        with self.assertRaises(PermissionDenied):
            tracking.ingest(self.driver, self.order.pk, "browser", self.sample(nonce, 2))
        tracking.stop(self.driver, self.order.pk, "browser", nonce)
        self.assertIsNone(self.backend.read(self.driver.pk))


@override_settings(ALLOWED_HOSTS=["testserver"], MD7_TRACKING_REDIS_URL="redis://synthetic.invalid/0")
class TrackingContractTests(SimpleTestCase):
    def test_projection_fresh_accurate_and_privacy(self):
        now = time.time()
        sample = {"lat":"5.712345","lng":"-0.123456","accuracy":10,"observed":int(now*1000),
                  "received":now,"distance":3000,"eta":None}
        self.assertNotIn("coarse_position", tracking.projection(sample, now=now))
        self.assertEqual(tracking.projection(sample | {"accuracy":200}, now=now)["state"], "LOW_ACCURACY")
        self.assertEqual(tracking.projection(sample, now=now+36)["state"], "STALE")
        self.assertEqual(tracking.projection(sample | {"distance":100}, now=now)["state"], "NEARBY")

    def test_socket_origin_and_read_only(self):
        scope = {"scheme":"ws", "path":"/ws/delivery-tracking/1/", "headers":[
            (b"host", b"testserver"), (b"origin", b"http://evil.example"), (b"cookie", b"sessionid=x")]}
        with self.assertRaises(PermissionDenied):
            request_for(scope)
        scope["headers"][1] = (b"origin", b"http://testserver")
        self.assertEqual(request_for(scope).COOKIES["sessionid"], "x")
        receive = AsyncMock(side_effect=[{"type":"websocket.connect"},{"type":"websocket.receive","text":"{}"}])
        send = AsyncMock()
        with patch("core_app.tracking_socket.read_frame",new=AsyncMock(return_value={"state":"WAITING"})):
            async_to_sync(websocket)(scope,receive,send)
        self.assertEqual(send.await_args_list[0].args[0]["type"], "websocket.accept")
        self.assertEqual(send.await_args_list[-1].args[0]["code"], 1008)

    def test_redis_atomic_expiry_contract(self):
        redis = tracking.RedisTrackingStore("redis://localhost:6379/15")
        pipe = Mock()
        pipe.get.return_value = None
        manager = Mock()
        manager.__enter__ = Mock(return_value=pipe)
        manager.__exit__ = Mock(return_value=False)
        redis.client = Mock()
        redis.client.pipeline.return_value = manager
        self.assertEqual(redis.change(42, lambda old: ({"a":1}, "OK")), "OK")
        pipe.watch.assert_called_once_with("md7:tracking:v1:42")
        pipe.set.assert_called_once_with("md7:tracking:v1:42",'{"a":1}',ex=90)
        pipe.execute.assert_called_once()
