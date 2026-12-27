"""MD2.G release boundary regressions; synthetic identities only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier

from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command, CommandError
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from core_app import staff_authority, staff_mfa
from core_app.checks import staff_authenticator_configuration
from core_app.models import Country, Currency, IdentityKey, Market, RoleGrant, StaffAuthorityChange
from core_app.tests.test_staff_authority import account, proof


def reference():
    currency, _ = Currency.objects.get_or_create(code="GHS")
    Country.objects.get_or_create(code="GH", defaults={"name":"Ghana","currency":currency,"timezone":"Africa/Accra"})


class IdentityQualificationTests(TestCase):
    def test_mfa_key_missing_malformed_or_replaced_invalidates_existing_proof(self):
        user = account("qualification-key")
        RoleGrant.objects.create(user=user, role="STAFF_GOVERNOR", scope="GLOBAL", source="APPROVED")
        with override_settings(DJANGO_ENV="production", STAFF_MFA_KEY=Fernet.generate_key().decode()):
            proof(user)
            self.assertTrue(staff_mfa.mfa_satisfied(user))
            self.assertEqual(staff_authenticator_configuration(None), [])
            for key in ("", "invalid", Fernet.generate_key().decode()):
                with self.subTest(key_configured=bool(key)), override_settings(STAFF_MFA_KEY=key):
                    self.assertFalse(staff_mfa.mfa_satisfied(user))
                    self.assertFalse(staff_mfa.staff_gate(user,"STAFF_GOVERNOR"))
            with override_settings(STAFF_MFA_KEY="invalid"):
                self.assertEqual(staff_authenticator_configuration(None)[0].id,"core_app.E002")

    def test_aggregate_data_readiness_fails_on_missing_claim_without_disclosure(self):
        user = account("qualification-private")
        out = StringIO()
        call_command("check_identity_readiness", stdout=out)
        self.assertIn("Identity data integrity passed", out.getvalue())
        self.assertNotIn(user.email, out.getvalue())
        IdentityKey.objects.filter(user=user,key=user.email).delete()
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_identity_readiness", stdout=out)
        self.assertIn("missing identity claims: 1", out.getvalue())
        self.assertNotIn(user.email, out.getvalue())
        self.assertFalse(IdentityKey.objects.filter(user=user,key=user.email).exists())

    def test_production_readiness_requires_recoverable_governor_quorum(self):
        reference()
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_identity_readiness",require_production=True,stdout=out)
        with override_settings(DJANGO_ENV="production",STAFF_MFA_KEY=Fernet.generate_key().decode()):
            first,second,third = [account("qualification-governor-"+str(i)) for i in range(3)]
            staff_authority.bootstrap(first.pk,second.pk)
            proof(first); proof(second)
            with self.assertRaises(CommandError):
                call_command("check_identity_readiness",require_production=True,stdout=StringIO())
            change = staff_authority.propose(first,third.pk,{"action":"issue","role":"STAFF_GOVERNOR","scope":"GLOBAL","codes":[]})
            staff_authority.approve(second,change.pk)
            proof(third)
            if connections["default"].vendor == "postgresql":
                call_command("check_identity_readiness",require_production=True,stdout=out)
                self.assertIn("Production identity data prerequisites passed",out.getvalue())
            else:
                with self.assertRaises(CommandError):
                    call_command("check_identity_readiness",require_production=True,stdout=out)

    def test_expired_and_revoked_proposer_cannot_create_authority(self):
        reference()
        first,second,target = [account("qualification-expiry-"+str(i)) for i in range(3)]
        staff_authority.bootstrap(first.pk,second.pk)
        proof(first); proof(second)
        proposal = {"action":"issue","role":"STAFF_GOVERNOR","scope":"GLOBAL","codes":[]}
        change = staff_authority.propose(first,target.pk,proposal)
        StaffAuthorityChange.objects.filter(pk=change.pk).update(created_at=timezone.now()-timedelta(hours=25))
        with self.assertRaises(ValidationError):
            staff_authority.approve(second,change.pk)
        fresh = staff_authority.propose(first,target.pk,proposal)
        RoleGrant.objects.filter(user=first,role="STAFF_GOVERNOR").update(status="REVOKED",revoked_at=timezone.now())
        with self.assertRaises(PermissionDenied):
            staff_authority.approve(second,fresh.pk)
        self.assertFalse(RoleGrant.objects.filter(user=target,role="STAFF_GOVERNOR").exists())


class AuthorityConcurrencyQualificationTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_same_proposal_concurrent_approval_has_one_winner(self):
        reference()
        first,second,target = [account("qualification-race-"+str(i)) for i in range(3)]
        staff_authority.bootstrap(first.pk,second.pk)
        proof(first); proof(second)
        market = Market.objects.create(name="Synthetic qualification market",city="Accra",region="Accra")
        change = staff_authority.propose(first,target.pk,{"action":"issue","role":"PERSONNEL_REVIEWER","scope":"MARKET","market":market.pk,"codes":[]})
        barrier = Barrier(2,timeout=10)
        def approve():
            try:
                barrier.wait()
                try:
                    staff_authority.approve(second,change.pk)
                    return "approved"
                except ValidationError:
                    return "rejected"
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(lambda _:approve(),range(2))),["approved","rejected"])
        self.assertEqual(RoleGrant.objects.filter(user=target,role="PERSONNEL_REVIEWER").count(),1)
        change.refresh_from_db()
        self.assertEqual(change.approved_by_id,second.pk)


class MD2MigrationQualificationTests(TransactionTestCase):
    def test_full_md1_upgrade_preserves_fractional_order_and_denies_legacy_authority(self):
        from decimal import Decimal
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        from django.contrib.auth.models import User
        from core_app.models import Order, OrderItem, Product, Profile
        from core_app.grants import grants_for
        before = ("core_app","0014_driver_workspace")
        after = ("core_app","0022_stock_movements")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old = executor.loader.project_state([before]).apps
        try:
            buyer = old.get_model("auth","User").objects.create(username="historical-buyer",email="buyer@example.invalid",password="historical-hash")
            seller = old.get_model("auth","User").objects.create(username="historical-seller")
            ops = old.get_model("auth","User").objects.create(username="historical-ops",is_staff=True)
            for user, role in ((buyer,"BUYER"),(seller,"SELLER"),(ops,"ADMIN_STAFF")):
                old.get_model("core_app","Profile").objects.create(user_id=user.pk,role=role)
            seller_profile = old.get_model("core_app","SellerProfile").objects.create(user_id=seller.pk)
            product = old.get_model("core_app","Product").objects.create(seller_id=seller_profile.pk,name="Synthetic tomato",price=Decimal("12.34"),unit="kg",available_qty=Decimal("8.125"))
            order = old.get_model("core_app","Order").objects.create(buyer_id=buyer.pk,status="DELIVERED",subtotal=Decimal("6.17"),delivery_fee=Decimal("2.00"),total=Decimal("8.17"))
            item = old.get_model("core_app","OrderItem").objects.create(order_id=order.pk,product_id=product.pk,seller_id=seller_profile.pk,qty_requested=Decimal("0.500"),unit_price=Decimal("12.34"),line_total=Decimal("6.17"),unit_snapshot="kg")
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(User.objects.get(pk=buyer.pk).password,"historical-hash")
            self.assertEqual(Profile.objects.get(user_id=buyer.pk).verified_email,"")
            MigratedOrder = MigrationExecutor(connection).loader.project_state([after]).apps.get_model("core_app", "Order")
            self.assertEqual(MigratedOrder.objects.get(pk=order.pk).total,Decimal("8.17"))
            self.assertEqual(MigratedOrder.objects.get(pk=order.pk).status,"DELIVERED")
            MigratedItem = MigrationExecutor(connection).loader.project_state([after]).apps.get_model("core_app", "OrderItem")
            self.assertEqual(MigratedItem.objects.get(pk=item.pk).qty_requested,Decimal("0.500"))
            self.assertEqual(Product.objects.get(pk=product.pk).price,Decimal("12.34"))
            self.assertEqual(Product.objects.get(pk=product.pk).available_qty,Decimal("8.125"))
            self.assertTrue(IdentityKey.objects.filter(user_id=buyer.pk,key="buyer@example.invalid").exists())
            with override_settings(DJANGO_ENV="production"):
                self.assertTrue(grants_for(User.objects.get(pk=seller.pk),"SELLER").exists())
                self.assertFalse(grants_for(User.objects.get(pk=ops.pk),"ADMIN_STAFF").exists())
                self.assertFalse(grants_for(User.objects.get(pk=ops.pk),"DJANGO_ADMIN").exists())
            with self.assertRaisesMessage(RuntimeError,"Role grant rollback blocked"):
                MigrationExecutor(connection).migrate([("core_app","0016_auth_security")])
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
