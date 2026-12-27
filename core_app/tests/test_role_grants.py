"""MD2.C authority cutover: grants, context, scope, revocation and migration."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, skipUnlessDBFeature, override_settings
from django.urls import reverse
from django.utils import timezone

from core_app.grants import (WORKSPACE_SESSION_KEY, change_grant, provision_development_grant,
                             workspace_roles)
from core_app.models import (AuditEvent, DeliveryAssignment, DriverProfile, Market, Order, Product,
                             Profile, QAProfile, RoleGrant, SellerProfile)
from core_app.policies import actor_role, available_drivers, buyer_orders, driver_assignments, qa_orders, seller_products
from core_app.services import set_seller_price
from core_app.tests.test_identity_foundation import registration


class RoleGrantTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("grant-user", password="Synthetic!Test-2026")
        self.peer = User.objects.create_user("grant-peer")
        self.market = Market.objects.create(name="Grant market", city="Accra", region="Greater Accra", country="GH")
        self.other_market = Market.objects.create(name="Other market", city="Tema", region="Greater Accra", country="GH")

    def grant(self, role, **kwargs):
        return provision_development_grant(self.user, role, audit=False, **kwargs)

    def test_profile_flags_and_forged_context_do_not_grant_privilege(self):
        Profile.objects.filter(user=self.user).update(role="ADMIN_STAFF", is_verified=True)
        User.objects.filter(pk=self.user.pk).update(is_staff=True, is_superuser=True)
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        session = self.client.session
        session[WORKSPACE_SESSION_KEY] = "ADMIN_STAFF"
        session.save()
        self.assertEqual(actor_role(self.user), "BUYER")
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)
        self.assertEqual(self.client.get(reverse("seller_dashboard")).status_code, 302)
        self.assertNotContains(self.client.get(reverse("home")), reverse("admin_dashboard"))
        self.assertEqual(self.client.post(reverse("switch_workspace"), {"role":"ADMIN_STAFF"}).status_code, 302)
        self.assertEqual(workspace_roles(self.user), {"BUYER"})
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_switch_requires_active_grant_post_and_csrf(self):
        seller_grant = self.grant("SELLER")
        self.grant("DRIVER")
        DriverProfile.objects.create(user=self.user)
        self.client.force_login(self.user)
        route = reverse("switch_workspace")
        self.assertEqual(self.client.get(route).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(route, {"role": "DRIVER"}).status_code, 403)
        self.client.post(route, {"role":"DRIVER"})
        self.assertEqual(self.client.session[WORKSPACE_SESSION_KEY], "DRIVER")
        self.assertEqual(self.client.get(reverse("driver_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("seller_dashboard")).status_code, 302)
        self.assertEqual(self.client.get(reverse("buyer_dashboard")).status_code, 200)
        self.assertContains(self.client.get(reverse("profile")), "Switch workspace")
        self.client.post(route, {"role":"SELLER"})
        self.assertEqual(self.client.get(reverse("seller_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("driver_dashboard")).status_code, 302)
        # A stale selected role never recreates access; a remaining valid grant can be selected.
        change_grant(seller_grant.pk, "REVOKED", development=True)
        self.assertEqual(self.client.get(reverse("seller_dashboard")).status_code, 302)
        self.assertEqual(self.client.get(reverse("driver_dashboard")).status_code, 200)

    def test_revoke_and_suspend_are_live_across_sessions(self):
        grant = self.grant("SELLER")
        seller = SellerProfile.objects.create(user=self.user)
        offer = Product.objects.create(seller=seller, name="Tomato", price=12)
        self.client.force_login(self.user)
        peer_session = Client()
        peer_session.force_login(self.user)
        self.assertTrue(seller_products(self.user).exists())
        change_grant(grant.pk, "SUSPENDED", development=True)
        for client in (self.client, peer_session):
            self.assertEqual(client.get(reverse("seller_dashboard")).status_code, 302)
            self.assertEqual(client.get(reverse("buyer_dashboard")).status_code, 200)
        self.assertFalse(seller_products(self.user).exists())
        change_grant(grant.pk, "ACTIVE", development=True)
        set_seller_price(self.user, offer.pk, "11.00", expected_revision=0)
        change_grant(grant.pk, "REVOKED", development=True)
        self.assertFalse(seller_products(self.user).exists())
        self.assertEqual(self.client.get(reverse("seller_dashboard")).status_code, 302)
        with self.assertRaises(ValidationError):
            change_grant(grant.pk, "ACTIVE", development=True)
        self.assertTrue(AuditEvent.objects.filter(action="identity.grant.revoked", target_id=str(grant.pk)).exists())
        offer.refresh_from_db()
        self.assertEqual(str(offer.price), "11.00")

    def test_expiration_and_disabled_account_deny_even_stale_user(self):
        grant = self.grant("DRIVER")
        profile = DriverProfile.objects.create(user=self.user)
        order = Order.objects.create(buyer=self.peer, market=self.market)
        DeliveryAssignment.objects.create(order=order, driver=self.user)
        self.assertTrue(driver_assignments(self.user).exists())
        self.assertTrue(available_drivers().filter(pk=self.user.pk).exists())
        RoleGrant.objects.filter(pk=grant.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertFalse(driver_assignments(self.user).exists())
        self.assertFalse(available_drivers().filter(pk=self.user.pk).exists())
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertFalse(workspace_roles(self.user))
        self.assertFalse(buyer_orders(self.user).exists())

    def test_qa_market_is_exact_and_profile_cannot_expand_it(self):
        self.grant("QA", market=self.market)
        QAProfile.objects.create(user=self.user, region="Greater Accra")
        own = Order.objects.create(buyer=self.peer, market=self.market, status="QA_PENDING")
        outside = Order.objects.create(buyer=self.peer, market=self.other_market, status="QA_PENDING")
        self.assertEqual(list(qa_orders(self.user)), [own])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("qa_order_review", args=[outside.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("qa_order_review", args=[outside.pk]), {"action":"pack"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("qa_inspection_photo", args=[outside.pk])).status_code, 404)
        QAProfile.objects.filter(user=self.user).update(region="Ashanti")
        self.assertEqual(list(qa_orders(self.user)), [own])
        QAProfile.objects.filter(user=self.user).update(active=False)
        self.assertFalse(qa_orders(self.user).exists())

    def test_legacy_qa_region_and_country_limits(self):
        self.grant("QA", region="Greater Accra")
        QAProfile.objects.create(user=self.user, region="Greater Accra")
        other_country = Market.objects.create(name="Other country", city="Elsewhere", region="Greater Accra", country="NG")
        permitted = Order.objects.create(buyer=self.peer, market=self.market, status="QA_PENDING")
        Order.objects.create(buyer=self.peer, market=other_country, status="QA_PENDING")
        self.assertEqual(list(qa_orders(self.user)), [permitted])
        QAProfile.objects.filter(user=self.user).update(region="Ashanti")
        self.assertFalse(qa_orders(self.user).exists())

    def test_buyer_revocation_denies_shopping_and_direct_query(self):
        Order.objects.create(buyer=self.user)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("buyer_dashboard")).status_code, 200)
        grant = RoleGrant.objects.get(user=self.user, role="BUYER")
        change_grant(grant.pk, "REVOKED", development=True)
        self.assertFalse(buyer_orders(self.user).exists())
        self.assertEqual(self.client.get(reverse("buyer_dashboard")).status_code, 302)
        self.assertNotContains(self.client.get(reverse("home")), reverse("buyer_cart"))
        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)

    def test_database_constraints_and_provision_guard(self):
        for kwargs in (
            {"role":"ADMIN_STAFF", "scope":"SELF", "source":"MIGRATED"},
            {"role":"QA", "scope":"MARKET", "source":"APPROVED"},
            {"role":"SELLER", "scope":"OWNED", "source":"SELF_SERVICE"},
            {"role":"ADMIN_STAFF", "scope":"LEGACY_OPS", "source":"APPROVED"},
            {"role":"BUYER", "scope":"SELF", "source":"SELF_SERVICE"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(IntegrityError), transaction.atomic():
                RoleGrant.objects.create(user=self.user, **kwargs)
        with self.assertRaises(ValidationError):
            self.grant("QA")
        self.grant("SELLER")
        with override_settings(DJANGO_ENV="production"):
            self.assertEqual(workspace_roles(self.user), {"BUYER"})
            with self.assertRaises(PermissionDenied):
                self.grant("DRIVER")
        with self.assertRaises(PermissionDenied):
            change_grant(RoleGrant.objects.get(user=self.user, role="BUYER").pk,"REVOKED")

    def test_public_registration_cannot_activate_personnel(self):
        url = reverse("register")
        for role in ("SELLER", "DRIVER", "QA", "ADMIN_STAFF", "SUPER_USER", "DJANGO_ADMIN"):
            self.assertEqual(self.client.post(url, registration(role=role)).status_code, 200)
            self.assertFalse(User.objects.filter(username="unique-buyer").exists())
        self.client.post(url, registration())
        new = User.objects.get(username="unique-buyer")
        self.assertEqual(workspace_roles(new), {"BUYER"})

    def test_technical_admin_requires_both_grant_and_django_staff(self):
        grant = self.grant("DJANGO_ADMIN")
        self.client.force_login(self.user)
        url = reverse("admin:index")
        self.assertEqual(self.client.get(url).status_code, 302)
        User.objects.filter(pk=self.user.pk).update(is_staff=True, is_superuser=True)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertFalse(workspace_roles(self.user) - {"BUYER"})
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)
        change_grant(grant.pk, "REVOKED", development=True)
        self.assertEqual(self.client.get(url).status_code, 302)


class GrantMigrationTests(TransactionTestCase):
    def test_legacy_roles_migrate_without_changing_accounts_and_history(self):
        before = ("core_app", "0016_auth_security")
        after = ("core_app", "0017_role_grants")
        MigrationExecutor(connection).migrate([before])
        try:
            old = MigrationExecutor(connection).loader.project_state([before]).apps
            OldUser = old.get_model("auth", "User")
            OldProfile = old.get_model("core_app", "Profile")
            OldOrder = old.get_model("core_app", "Order")
            seller = OldUser.objects.create(username="legacy-seller", password="historical-hash")
            buyer = OldUser.objects.create(username="legacy-buyer")
            qa = OldUser.objects.create(username="legacy-qa")
            unknown = OldUser.objects.create(username="unknown-role")
            staff = OldUser.objects.create(username="legacy-technical", is_staff=True, is_superuser=True)
            for person, role in ((seller,"SELLER"),(buyer,"BUYER"),(qa,"QA"),(unknown,"UNKNOWN"),(staff,"BUYER")):
                OldProfile.objects.create(user_id=person.pk, role=role)
            old.get_model("core_app","QAProfile").objects.create(user_id=qa.pk, region="Greater Accra")
            order = OldOrder.objects.create(buyer_id=buyer.pk, status="CREATED")
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(User.objects.get(pk=seller.pk).password, "historical-hash")
            MigratedOrder = MigrationExecutor(connection).loader.project_state([after]).apps.get_model("core_app", "Order")
            self.assertEqual(MigratedOrder.objects.get(pk=order.pk).buyer_id, buyer.pk)
            self.assertEqual(workspace_roles(User.objects.get(pk=seller.pk)), {"SELLER","BUYER"})
            self.assertEqual(workspace_roles(User.objects.get(pk=staff.pk)), {"BUYER"})
            self.assertTrue(RoleGrant.objects.filter(user_id=staff.pk, role="DJANGO_ADMIN").exists())
            self.assertFalse(RoleGrant.objects.filter(user_id=unknown.pk).exists())
            self.assertEqual(RoleGrant.objects.filter(user_id=qa.pk, role="QA").values_list("region", flat=True).get(),"Greater Accra")
            with self.assertRaisesMessage(RuntimeError, "Role grant rollback blocked"):
                MigrationExecutor(connection).migrate([before])
            self.assertTrue(RoleGrant.objects.filter(user_id=seller.pk, role="SELLER").exists())
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class GrantConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_revocation_serializes_against_protected_actor_mutation(self):
        user = User.objects.create_user("revoke-race")
        grant = provision_development_grant(user, "SELLER", audit=False)
        seller = SellerProfile.objects.create(user=user)
        product = Product.objects.create(seller=seller, name="Tomato", price=12)
        started = Event()

        def mutate():
            try:
                actor = User.objects.get(pk=user.pk)
                started.set()
                from django.http import Http404
                try:
                    set_seller_price(actor, product.pk, "10.00", expected_revision=0)
                    return "updated"
                except Http404:
                    return "denied"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                change_grant(grant.pk, "REVOKED", development=True)
                future = pool.submit(mutate)
                self.assertTrue(started.wait(timeout=10))
            self.assertEqual(future.result(timeout=10), "denied")
        product.refresh_from_db()
        self.assertEqual(str(product.price),"12.00")

    @skipUnlessDBFeature("has_select_for_update")
    def test_parallel_grant_provision_is_idempotent(self):
        from threading import Barrier
        user = User.objects.create_user("provision-race")
        barrier = Barrier(2, timeout=10)

        def provision():
            try:
                actor = User.objects.get(pk=user.pk)
                barrier.wait()
                return provision_development_grant(actor, "SELLER").pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(provision), pool.submit(provision)
            self.assertEqual(a.result(timeout=15), b.result(timeout=15))
        self.assertEqual(RoleGrant.objects.filter(user=user, role="SELLER").count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="identity.grant.provisioned").count(), 1)
