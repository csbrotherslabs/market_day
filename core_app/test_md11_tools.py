from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from core_app import models as m
from core_app.lumi import context, tools
from core_app.test_md11_foundation import MOCK

CONFIG = dict(MOCK, MD11_CONTEXT_KEY=Fernet.generate_key().decode())


class Fixture:
    def setUp(self):
        self.user = m.User.objects.create_user("tool-user")
        self.other = m.User.objects.create_user("other-user")
        self.market = m.Market.objects.create(name="fixture")
        self.order = m.Order.objects.create(buyer=self.user, market=self.market)
        self.refs = dict(market=self.market.pk, order=self.order.pk)
        self.id = context.start(self.user, "pwa", self.refs)

    def read(self):
        return tools.execute(self.user, "pwa", self.id, "order.read", {}, key=uuid4())

    def preview(self, read):
        return tools.execute(
            self.user,
            "pwa",
            self.id,
            "order.preview",
            dict(read=read.key, version=read.version),
            key=uuid4(),
        )


@skipUnless(connection.vendor == "postgresql", "Requires row locks")
@override_settings(**CONFIG)
class Tools(Fixture, TestCase):
    def test_discovery(self):
        self.assertEqual(
            tools.discover(self.user, "pwa", self.id), ("order.read", "order.preview")
        )
        for tool, args in [
            ("store.read", {}),
            ("refund", {}),
            ("order.read", {"order": 1}),
            ("order.preview", {}),
            ("order.preview", {"read": 1, "version": True}),
            ([], None),
        ]:
            with self.assertRaises(PermissionDenied):
                tools.execute(self.user, "pwa", self.id, tool, args, key=uuid4())

    def test_read_preview(self):
        before = m.Order.objects.values().get(pk=self.order.pk)
        read = self.read()
        self.assertEqual(read.state, "CREATED")
        preview = self.preview(read)
        self.assertTrue(preview.nonbinding and preview.preview_text)
        self.assertEqual(before, m.Order.objects.values().get(pk=self.order.pk))
        self.assertEqual(
            m.AuditEvent.objects.filter(correlation_id=preview.key).count(), 3
        )
        with self.assertRaises(PermissionDenied):
            self.preview(preview)

    def test_stale(self):
        read = self.read()
        self.order.save(update_fields=["updated_at"])
        with self.assertRaises(PermissionDenied):
            self.preview(read)

    def test_scope(self):
        read = self.read()
        with self.assertRaises(PermissionDenied):
            tools.execute(self.other, "pwa", self.id, "order.read", {}, key=uuid4())
        self.id = context.start(self.user, "pwa", self.refs)
        with self.assertRaises(PermissionDenied):
            self.preview(read)
        self.market.active = False
        self.market.save()
        with self.assertRaises(PermissionDenied):
            self.read()

    def test_failure(self):
        for value in [RuntimeError, {"payment": 1}]:
            key = uuid4()
            with patch.object(
                tools,
                "_receipt",
                side_effect=RuntimeError if value is RuntimeError else None,
                return_value=value,
            ):
                with self.assertRaises(PermissionDenied):
                    tools.execute(self.user, "pwa", self.id, "order.read", {}, key=key)
            actions = set(
                m.AuditEvent.objects.filter(correlation_id=key).values_list(
                    "action", flat=True
                )
            )
            self.assertEqual(
                actions,
                {
                    "lumi.tool.order.read.proposed",
                    "lumi.tool.order.read."
                    + ("failed" if value is RuntimeError else "denied"),
                },
            )

    def test_store(self):
        self.user.role_grants.create(role="SELLER", scope="OWNED", source="DEVELOPMENT")
        self.user._workspace_context = "SELLER"
        seller = m.SellerProfile.objects.create(user=self.user, market=self.market)
        store = m.SellerStore.objects.create(seller=seller, market=self.market)
        key = context.start(
            self.user, "pwa", dict(store=store.pk, market=self.market.pk)
        )
        self.assertEqual(
            tools.execute(self.user, "pwa", key, "store.read", {}, key=uuid4()).state,
            "ACTIVE",
        )
        seller.user = self.other
        seller.save()
        with self.assertRaises(PermissionDenied):
            tools.execute(self.user, "pwa", key, "store.read", {}, key=uuid4())

    def test_driver(self):
        self.order.status = "DRIVER_ASSIGNED"
        self.order.save()
        self.other.role_grants.create(
            role="DRIVER", scope="ASSIGNED", source="APPROVED"
        )
        self.other._workspace_context = "DRIVER"
        assignment = m.DeliveryAssignment.objects.create(
            driver=self.other, order=self.order
        )
        key = context.start(
            self.other,
            "personnel",
            dict(assignment=assignment.pk, market=self.market.pk),
        )
        self.assertEqual(
            tools.execute(
                self.other, "personnel", key, "delivery.read", {}, key=uuid4()
            ).state,
            "ASSIGNED",
        )
        assignment.driver = self.user
        assignment.save()
        with self.assertRaises(PermissionDenied):
            tools.execute(
                self.other, "personnel", key, "delivery.read", {}, key=uuid4()
            )


@skipUnless(connection.vendor == "postgresql", "Requires row locks")
@override_settings(**CONFIG)
class Race(Fixture, TransactionTestCase):
    def test_concurrent(self):
        key = uuid4()
        barrier = Barrier(2)

        def run(_):
            try:
                user = m.User.objects.get(pk=self.user.pk)
                barrier.wait(timeout=10)
                tools.execute(user, "pwa", self.id, "order.read", {}, key=key)
                return True
            except PermissionDenied:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(run, range(2))), 1)
        self.assertEqual(
            m.AuditEvent.objects.filter(
                correlation_id=key, action="lumi.tool.order.read.success"
            ).count(),
            1,
        )
