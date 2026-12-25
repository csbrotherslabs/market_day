"""MD2.F presentation isolation and scoped read-only governance regression."""
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from core_app.models import RoleGrant, Market, OperationalCapability, StaffAuthorityChange, AuditEvent, StaffMFA
from core_app.grants import provision_development_grant
from core_app import staff_authority, staff_mfa, personnel
from core_app.services import record_audit
from core_app.tests.test_staff_authority import account, proof
from uuid import uuid4


class IdentityExperienceTests(TestCase):
    def setUp(self):
        self.market=Market.objects.create(name="Own market",city="Accra",region="Accra")
        self.other=Market.objects.create(name="Other market",city="Tema",region="Accra")
        self.buyer=account("identity-buyer")
        self.staff=account("identity-staff")
        self.governor=account("identity-governor")
        self.second=account("identity-second")
        self.grant=RoleGrant.objects.create(user=self.staff,role="ADMIN_STAFF",scope="MARKET",market=self.market,source="APPROVED")
        OperationalCapability.objects.create(grant=self.grant,code="ORDER_READ")

    def login(self,user):
        self.client.force_login(user)
        if hasattr(user,"_staff_mfa"):
            session=self.client.session
            session[staff_mfa.SESSION]=user._staff_mfa
            session.save()

    def test_personal_access_is_own_only_and_readonly(self):
        self.login(self.buyer)
        url=reverse("account_access")
        response=self.client.get(url,{"user":self.staff.pk})
        self.assertEqual({grant.user_id for grant in response.context["page"]},{self.buyer.pk})
        self.assertNotContains(response,"Own market")
        self.assertNotContains(response,"Staff access governance")
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertEqual(self.client.post(url,{"role":"ADMIN_STAFF"}).status_code,405)

    def test_staff_access_displays_mfa_requirement_and_current_scope(self):
        self.login(self.staff)
        response=self.client.get(reverse("account_access"))
        self.assertContains(response,"Staff verification required")
        self.assertContains(response,"Own market")
        self.assertContains(response,"Order Read")
        proof(self.staff); self.login(self.staff)
        self.assertNotContains(self.client.get(reverse("account_access")),"Staff verification required")

    def test_governance_requires_approved_governor_and_mfa(self):
        url=reverse("staff_governance")
        self.login(self.buyer)
        self.assertEqual(self.client.get(url).status_code,403)
        self.login(self.staff)
        self.assertEqual(self.client.get(url).status_code,403)
        staff_authority.bootstrap(self.governor.pk,self.second.pk)
        self.login(self.governor)
        self.assertRedirects(self.client.get(url),reverse("staff_mfa"),fetch_redirect_response=False)
        proof(self.governor); self.login(self.governor)
        self.assertContains(self.client.get(url),"Staff access directory")
        self.assertEqual(self.client.post(url,{"action":"approve"}).status_code,405)
        # Fresh revocation removes read-only directory access.
        grant=RoleGrant.objects.get(user=self.governor,role="STAFF_GOVERNOR")
        from django.utils import timezone
        RoleGrant.objects.filter(pk=grant.pk).update(status="REVOKED",revoked_at=timezone.now())
        self.assertEqual(self.client.get(url).status_code,403)

    def test_governance_filters_and_audit_does_not_expose_other_events(self):
        staff_authority.bootstrap(self.governor.pk,self.second.pk)
        raw,codes=proof(self.governor); self.login(self.governor)
        proposal=staff_authority.propose(self.governor,self.buyer.pk,{"action":"issue","role":"PERSONNEL_REVIEWER","scope":"MARKET","market":self.market.pk,"codes":[]})
        record_audit(self.staff,"order.private.audit",self.grant,reason="Unrelated private operational detail")
        url=reverse("staff_governance")
        directory=self.client.get(url,{"role":"ADMIN_STAFF","q":"identity-staff"})
        self.assertEqual(list(directory.context["page"]),[self.grant])
        self.assertNotContains(directory,raw)
        self.assertNotContains(directory,codes[0])
        proposals=self.client.get(url,{"section":"proposals"})
        self.assertEqual(list(proposals.context["page"]),[proposal])
        self.assertContains(proposals,"Issue grant")
        audit=self.client.get(url,{"section":"audit"})
        self.assertContains(audit,"Authority proposed")
        self.assertNotContains(audit,"Unrelated private operational detail")

    def test_review_filter_cannot_expand_market_scope(self):
        reviewer=account("identity-reviewer")
        provision_development_grant(reviewer,"PERSONNEL_REVIEWER",market=self.market)
        personnel.submit(self.buyer,"SELLER",self.market.pk)
        personnel.submit(self.staff,"SELLER",self.other.pk)
        self.login(reviewer)
        url=reverse("personnel_review")
        self.assertContains(self.client.get(url),"identity-buyer")
        self.assertNotContains(self.client.get(url),"identity-staff")
        response=self.client.get(url,{"market":self.other.pk,"status":"all"})
        self.assertEqual(response.context["page"].paginator.count,0)
        self.assertNotContains(response,"identity-staff")
