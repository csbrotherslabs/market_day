from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone
from core_app import models as m
from core_app.tests.test_md8_gateway import D_CONFIG, make_claim
from core_app.lumi import context as c
from core_app.lumi.jobs import expire_memory
from core_app.test_md11_foundation import MOCK, envelope


@override_settings(**MOCK, MD11_CONTEXT_KEY=Fernet.generate_key().decode())
class Context(TestCase):
    def setUp(self):
        self.a = User.objects.create_user("context-a")
        self.b = User.objects.create_user("context-b")
        self.market = m.Market.objects.create(name="synthetic")
        self.id = c.start(self.a, "pwa")

    def deny(self, fn, *args, **kw):
        with self.assertRaises(PermissionDenied):
            fn(*args, **kw)

    def test_archive(self):
        c.archive(self.a, "pwa", self.id)
        self.assertTrue(c.retrieve(self.a, "pwa", self.id)["archived"])
        self.deny(c.resume, self.a, "pwa", self.id)
        self.deny(c.append, self.a, self.id, envelope())

    def test_identity(self):
        self.deny(c.start, AnonymousUser(), "pwa")
        self.deny(c.resume, self.b, "pwa", self.id)
        c.forget(self.b, "pwa", self.id)
        self.assertEqual(c.resume(self.a, "pwa", self.id)["turns"], [])
        self.a.role_grants.update(status="SUSPENDED")
        self.deny(c.resume, self.a, "pwa", self.id)

    @override_settings(**D_CONFIG)
    def test_phone(self):
        claim = make_claim()
        actor = claim.user
        new = c.start(actor, "pwa")
        c.resume(actor, "pwa", new)
        claim.revoked_at = timezone.now()
        claim.save()
        self.deny(c.resume, actor, "pwa", new)

    def test_store_switch(self):
        self.a.role_grants.create(role="SELLER", scope="OWNED", source="DEVELOPMENT")
        self.a._workspace_context = "SELLER"
        self.deny(c.resume, self.a, "pwa", self.id)
        seller = m.SellerProfile.objects.create(user=self.a, market=self.market)
        store = m.SellerStore.objects.create(seller=seller, market=self.market)
        new = c.start(self.a, "pwa", dict(store=store.pk, market=self.market.pk))
        self.a._workspace_context = "BUYER"
        self.deny(c.resume, self.a, "pwa", new)
        self.a._workspace_context = "SELLER"
        seller.user = self.b
        seller.save()
        self.deny(c.resume, self.a, "pwa", new)

    def test_cart(self):
        session = SessionStore()
        session.create()
        cart = m.ShoppingCart.objects.create(
            session_id=session.session_key, buyer=self.a
        )
        new = c.start(self.a, "pwa", dict(cart=True), session=session)
        self.deny(c.resume, self.a, "pwa", new)
        c.resume(self.a, "pwa", new, session=session)
        cart.revision += 1
        cart.save()
        self.deny(c.resume, self.a, "pwa", new, session=session)

    def test_assignment(self):
        order = m.Order.objects.create(
            buyer=self.b, market=self.market, status="DRIVER_ASSIGNED"
        )
        self.deny(c.start, self.a, "pwa", dict(order=order.pk, market=self.market.pk))
        c.start(self.b, "pwa", dict(order=order.pk, market=self.market.pk))
        self.a.role_grants.create(role="DRIVER", scope="ASSIGNED", source="APPROVED")
        self.a._workspace_context = "DRIVER"
        assignment = m.DeliveryAssignment.objects.create(driver=self.a, order=order)
        new = c.start(
            self.a, "personnel", dict(assignment=assignment.pk, market=self.market.pk)
        )
        assignment.driver = self.b
        assignment.save()
        self.deny(c.resume, self.a, "personnel", new)

    def test_replay(self):
        req = envelope()
        first = c.append(self.a, self.id, req)
        self.assertEqual(first.conversation_id, self.id)
        self.assertEqual(first, c.append(self.a, self.id, req))
        self.deny(c.append, self.a, c.start(self.a, "pwa"), req)
        for _ in range(6):
            c.append(self.a, self.id, envelope())
        self.assertEqual(len(c.resume(self.a, "pwa", self.id)["turns"]), 6)
        self.deny(c.append, self.a, self.id, req)

    def test_expiry(self):
        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(minutes=31),
        ):
            self.deny(c.resume, self.a, "pwa", self.id)
            self.assertEqual(expire_memory(), 1)
            self.assertEqual(expire_memory(), 0)

    def test_preferences(self):
        product = m.CatalogProduct.objects.create(
            category=m.Category.objects.create(name="fixture"), unit="kg", active=True
        )
        values = dict(
            language="tw",
            market=self.market.pk,
            product=product.pk,
            interaction="detailed",
        )
        self.deny(c.preferences, self.a, "pwa", values=values)
        c.preferences(self.a, "pwa", opt_in=True, values=values)
        self.assertEqual(c.preferences(self.a, "pwa"), values)
        self.assertEqual(c.preferences(self.b, "pwa"), {})
        self.assertNotIn("detailed", m.LumiMemory.objects.get(preference=True).sealed)
        product.active = False
        product.save()
        self.deny(c.preferences, self.a, "pwa")
        c.preferences(self.a, "pwa", opt_in=False)
        self.assertEqual(c.preferences(self.a, "pwa"), {})

    def test_key_loss(self):
        c.append(self.a, self.id, envelope())
        with override_settings(MD11_CONTEXT_KEY=""):
            self.deny(c.resume, self.a, "pwa", self.id)
        c.resume(self.a, "pwa", self.id)
        with override_settings(MD11_CONTEXT_KEY=Fernet.generate_key().decode()):
            self.deny(c.resume, self.a, "pwa", self.id)
            c.forget(self.a, "pwa", self.id)
        self.assertFalse(m.LumiMemory.objects.exists())
        self.assertTrue(m.LumiRequest.objects.filter(owner=self.a).exists())
        self.assertTrue(m.AuditEvent.objects.filter(action="lumi.forget").exists())

    def test_limits(self):
        for refs in [dict(phone="fixture"), dict(market=True), dict(store=1)]:
            self.deny(c.start, self.a, "pwa", refs)
        for _ in range(9):
            c.start(self.a, "pwa")
        self.deny(c.start, self.a, "pwa")

    def test_swap(self):
        new = c.start(self.a, "pwa")
        m.LumiMemory.objects.filter(pk=new).update(
            sealed=m.LumiMemory.objects.get(pk=self.id).sealed
        )
        self.deny(c.resume, self.a, "pwa", new)

    def test_preference_expiry(self):
        c.preferences(self.a, "pwa", opt_in=True, values={"language": "tw"})
        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(days=31),
        ):
            self.assertEqual(c.preferences(self.a, "pwa"), {})
            self.assertEqual(expire_memory(), 2)

    def test_generation(self):
        m.Profile.objects.filter(user=self.a).update(session_generation=3)
        self.deny(c.resume, self.a, "pwa", self.id)
        self.deny(c.resume, User.objects.get(pk=self.a.pk), "pwa", self.id)

    def test_downgrade_guard(self):
        from django.apps import apps
        from django.db import connection
        from importlib import import_module

        protect = import_module("core_app.migrations.0057_lumi_context").protect
        with self.assertRaisesMessage(
            RuntimeError, "Preserve Lumi evidence and private context"
        ):
            protect(apps, connection.schema_editor())

    def test_provider_minimization(self):
        new = c.start(self.a, "pwa", {"market": self.market.pk})
        with patch(
            "core_app.lumi.orchestration.MockProvider.reply", return_value="guide"
        ) as reply:
            c.append(self.a, new, envelope())
            reply.assert_called_once_with("guide")
