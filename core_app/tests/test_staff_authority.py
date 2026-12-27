"""MD2.E scope, MFA and independently approved authority."""
import base64
import time
from unittest.mock import patch
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app import staff_mfa, staff_authority, personnel
from core_app.auth_security import SESSION_KEY
from core_app.models import (RoleGrant, OperationalCapability, Profile, StaffMFA,
                             Market, Country, Order, Dispute, QAProfile, StaffAuthorityChange)
from core_app.grants import provision_development_grant, grants_for

PASSWORD="Test-only-Passphrase-2026!"


def account(name):
    u=User.objects.create_user(name,email=name+"@example.test",password=PASSWORD)
    Profile.objects.filter(user=u).update(verified_email=u.email,email_verified_at=timezone.now())
    return User.objects.get(pk=u.pk)


def proof(user):
    secret=staff_mfa.enroll(user.pk,PASSWORD)
    p,codes=staff_mfa.confirm(user.pk,PASSWORD,staff_mfa.otp(secret,int(time.time())//30))
    user.refresh_from_db()
    user._staff_mfa=p
    return secret,codes


class StaffSecurityTests(TestCase):
    def setUp(self):
        self.market=Market.objects.create(name="A",city="Accra",region="Accra",country_ref_id="GH")
        self.other=Market.objects.create(name="B",city="Tema",region="Accra")
        self.staff=account("scope-staff")
        self.grant=RoleGrant.objects.create(user=self.staff,role="ADMIN_STAFF",scope="MARKET",market=self.market,source="APPROVED")
        OperationalCapability.objects.create(grant=self.grant,code="ORDER_READ")

    def login(self, user):
        self.client.force_login(user)
        if hasattr(user,"_staff_mfa"):
            session=self.client.session
            session[staff_mfa.SESSION]=user._staff_mfa
            session.save()

    def test_totp_rfc_vector_replay_encryption_and_recovery(self):
        self.assertEqual(staff_mfa.otp(base64.b32encode(b"12345678901234567890").decode(),1),"287082")
        secret,codes=proof(self.staff)
        factor=StaffMFA.objects.get(user=self.staff)
        self.assertNotIn(secret,factor.secret)
        self.assertNotIn(codes[0],factor.recovery_digests)
        with self.assertRaises(ValidationError):
            staff_mfa.verify(self.staff.pk,PASSWORD,staff_mfa.otp(secret,int(time.time())//30))
        self.assertTrue(staff_mfa.mfa_satisfied(self.staff))
        staff_mfa.recover(self.staff.pk,PASSWORD,codes[0])
        self.assertFalse(staff_mfa.mfa_satisfied(self.staff))
        with self.assertRaises(ValidationError):
            staff_mfa.recover(self.staff.pk,PASSWORD,codes[0])

    def test_http_enroll_confirmation_no_cache_csrf_and_session_invalidation(self):
        from django.test import Client
        self.login(self.staff)
        other = Client()
        other.force_login(self.staff)
        url=reverse("staff_mfa")
        csrf=Client(enforce_csrf_checks=True)
        csrf.force_login(self.staff)
        self.assertEqual(csrf.post(url,{"action":"enroll","password":PASSWORD}).status_code,403)
        response=self.client.post(url,{"action":"enroll","password":PASSWORD})
        self.assertEqual(response.status_code,200)
        self.assertIn("no-store",response.headers["Cache-Control"])
        secret=response.context["secret"]
        response=self.client.post(url,{"action":"confirm","password":PASSWORD,
           "code":staff_mfa.otp(secret,int(time.time())//30)})
        self.assertEqual(len(response.context["recovery_codes"]),8)
        self.assertEqual(self.client.get(reverse("admin_order_list")).status_code,200)
        self.assertEqual(other.get(reverse("admin_order_list")).status_code,302)
        self.assertNotContains(self.client.get(url),response.context["recovery_codes"][0])

    def test_current_password_and_production_key_required(self):
        with self.assertRaises(ValidationError):
            staff_mfa.enroll(self.staff.pk,"wrong")
        with override_settings(DJANGO_ENV="production",STAFF_MFA_KEY=""):
            with self.assertRaises(ValidationError):
                staff_mfa.enroll(self.staff.pk,PASSWORD)

    def test_scoped_order_reads_actions_and_evidence(self):
        buyer=account("scope-buyer")
        order=Order.objects.create(buyer=buyer,market=self.market)
        outside=Order.objects.create(buyer=buyer,market=self.other)
        case=Dispute.objects.create(order=order,opened_by=buyer,category="Private case",details="confidential")
        self.login(self.staff)
        self.assertRedirects(self.client.get(reverse("admin_order_list")),reverse("staff_mfa"),fetch_redirect_response=False)
        proof(self.staff)
        self.login(self.staff)
        response=self.client.get(reverse("admin_order_list"))
        self.assertEqual(list(response.context["page"]),[order])
        self.assertEqual(self.client.get(reverse("admin_order_detail",args=[outside.pk])).status_code,404)
        self.assertEqual(self.client.get(reverse("admin_qa_photo",args=[order.pk])).status_code,403)
        self.assertEqual(self.client.get(reverse("admin_dispute_detail",args=[case.pk])).status_code,403)
        self.assertEqual(self.client.post(reverse("admin_order_detail",args=[order.pk]),{"action":"cancel_order"}).status_code,403)
        order.refresh_from_db()
        self.assertNotEqual(order.status,"CANCELLED")
        self.assertEqual(self.client.get(reverse("admin_audit")).status_code,403)
        self.assertEqual(self.client.get(reverse("admin_user_list")).status_code,403)
        self.assertNotContains(self.client.get(reverse("admin_order_detail",args=[order.pk])),"Private case")
        self.assertEqual(self.client.get(reverse("admin_dashboard")).context["metrics"]["orders"],1)

    def test_country_scope_uses_fk_never_location_text(self):
        self.grant.status="REVOKED"; self.grant.revoked_at=timezone.now(); self.grant.save()
        grant=RoleGrant.objects.create(user=self.staff,role="ADMIN_STAFF",scope="COUNTRY",country_id="GH",source="APPROVED")
        OperationalCapability.objects.create(grant=grant,code="ORDER_READ")
        buyer=account("country-buyer")
        inside=Order.objects.create(buyer=buyer,market=self.market)
        self.other.country="Ghana"; self.other.save()
        Order.objects.create(buyer=buyer,market=self.other)
        proof(self.staff); self.login(self.staff)
        self.assertEqual(list(self.client.get(reverse("admin_order_list")).context["page"]),[inside])

    def test_production_approved_scope_requires_current_mfa(self):
        from cryptography.fernet import Fernet
        with override_settings(DJANGO_ENV="production",STAFF_MFA_KEY=Fernet.generate_key().decode()):
            self.assertFalse(staff_mfa.staff_gate(self.staff,"ADMIN_STAFF"))
            proof(self.staff)
            self.assertTrue(staff_mfa.staff_gate(self.staff,"ADMIN_STAFF"))
            self.login(self.staff)
            self.assertEqual(self.client.get(reverse("admin_order_list")).status_code,200)
            with patch("core_app.staff_mfa.time.time",return_value=time.time()+staff_mfa.MAX_AGE+1):
                self.assertFalse(staff_mfa.staff_gate(self.staff,"ADMIN_STAFF"))
            with override_settings(STAFF_MFA_KEY=""):
                self.assertFalse(staff_mfa.staff_gate(self.staff,"ADMIN_STAFF"))

    def test_production_legacy_source_denial(self):
        legacy=account("legacy-staff")
        RoleGrant.objects.create(user=legacy,role="ADMIN_STAFF",scope="LEGACY_OPS",source="MIGRATED")
        provision_development_grant(legacy,"DJANGO_ADMIN")
        with override_settings(DJANGO_ENV="production"):
            self.assertFalse(grants_for(legacy,"ADMIN_STAFF").exists())
            self.assertFalse(grants_for(legacy,"DJANGO_ADMIN").exists())

    def test_technical_admin_requires_mfa_flags_and_is_readonly(self):
        self.staff.is_staff=True; self.staff.save(update_fields=["is_staff"])
        from django.contrib.auth.models import Permission
        self.staff.user_permissions.add(Permission.objects.get(codename="view_market"),Permission.objects.get(codename="change_market"))
        RoleGrant.objects.create(user=self.staff,role="DJANGO_ADMIN",scope="TECHNICAL",source="APPROVED")
        self.login(self.staff)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code,302)
        proof(self.staff); self.login(self.staff)
        self.assertEqual(self.client.get(reverse("admin:core_app_market_changelist")).status_code,200)
        self.assertEqual(self.client.post(reverse("admin:core_app_market_change",args=[self.market.pk]),{"name":"forged"}).status_code,403)


class StaffGovernanceTests(TestCase):
    def setUp(self):
        self.market=Market.objects.create(name="Review",city="Accra",region="Accra",country_ref_id="GH")
        self.a,self.b=account("governor-a"),account("governor-b")
        staff_authority.bootstrap(self.a.pk,self.b.pk)
        proof(self.a); proof(self.b)

    def issue(self, user, role, scope, **kwargs):
        proposal={"action":"issue","role":role,"scope":scope,"codes":[],**kwargs}
        change=staff_authority.propose(self.a,user.pk,proposal)
        with self.assertRaises(PermissionDenied):
            staff_authority.approve(self.a,change.pk)
        return staff_authority.approve(self.b,change.pk)

    def test_independent_governors_reviewers_and_staff_activation(self):
        r1,r2,staff=account("approved-r1"),account("approved-r2"),account("approved-staff")
        self.issue(r1,"PERSONNEL_REVIEWER","MARKET",market=self.market.pk)
        self.issue(r2,"PERSONNEL_REVIEWER","MARKET",market=self.market.pk)
        self.assertFalse(personnel.reviewer_markets(r1).exists())
        proof(r1); proof(r2)
        app=personnel.invite(r1,staff.pk,"ADMIN_STAFF",self.market.pk)
        personnel.candidate_action(staff,app.pk,"accept")
        app=personnel.review(r2,app.pk,"approve","CHECKS_PASSED")
        self.assertIsNone(app.grant_id)
        change=self.issue(staff,"ADMIN_STAFF","MARKET",market=self.market.pk,codes=["ORDER_READ"],application=app.pk)
        app.refresh_from_db()
        self.assertEqual(app.grant,change.grant)
        self.assertEqual(change.grant.source,"APPROVED")
        with self.assertRaises(ValidationError):
            staff_authority.approve(self.b,change.pk)
        self.assertFalse(staff_mfa.staff_gate(staff,"ADMIN_STAFF"))
        proof(staff)
        self.assertTrue(staff_mfa.staff_gate(staff,"ADMIN_STAFF"))
        suspend=staff_authority.propose(self.a,staff.pk,{"action":"suspend","grant":change.grant_id})
        staff_authority.approve(self.b,suspend.pk)
        self.assertFalse(staff_mfa.staff_gate(staff,"ADMIN_STAFF"))

    def test_no_self_change_and_bootstrap_once(self):
        with self.assertRaises(ValidationError):
            staff_authority.bootstrap(self.a.pk,self.b.pk)
        with self.assertRaises(PermissionDenied):
            staff_authority.propose(self.a,self.a.pk,{"action":"reset_mfa"})


from django.test import TransactionTestCase, skipUnlessDBFeature
from django.db import connections
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


class StaffMFAConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_totp_concurrent_verification_has_one_winner(self):
        user=account("mfa-race")
        RoleGrant.objects.create(user=user,role="STAFF_GOVERNOR",scope="GLOBAL",source="APPROVED")
        secret=staff_mfa.enroll(user.pk,PASSWORD)
        counter=int(time.time())//30
        with patch("core_app.staff_mfa.time.time",return_value=counter*30):
            staff_mfa.confirm(user.pk,PASSWORD,staff_mfa.otp(secret,counter))
        barrier=Barrier(2,timeout=10)

        def verify():
            try:
                barrier.wait()
                try:
                    staff_mfa.verify(user.pk,PASSWORD,staff_mfa.otp(secret,counter+1))
                    return "accepted"
                except ValidationError:
                    return "rejected"
            finally:
                connections.close_all()

        with patch("core_app.staff_mfa.time.time",return_value=(counter+1)*30):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda _:verify(),range(2)))
        self.assertCountEqual(results,["accepted","rejected"])
