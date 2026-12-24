"""MD2.D approval, invitation, lifecycle and scoped review regression coverage."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature, Client
from django.urls import reverse
from django.utils import timezone

from core_app import personnel
from core_app.grants import provision_development_grant, workspace_roles
from core_app.models import (AuditEvent, Market, PersonnelApplication, Profile, RoleGrant,
                             Product, SellerProfile, Order, DriverProfile)
from core_app.policies import available_drivers, seller_products


def candidate(name):
    user = User.objects.create_user(name, email=name + "@example.test")
    Profile.objects.filter(user=user).update(verified_email=user.email, email_verified_at=timezone.now())
    return user


class PersonnelTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(name="Market A", city="Accra", region="Accra")
        self.other = Market.objects.create(name="Market B", city="Tema", region="Accra")
        self.user = candidate("applicant")
        self.reviewer = candidate("reviewer")
        self.second = candidate("second")
        self.outside = candidate("outside")
        for user, market in ((self.reviewer, self.market), (self.second, self.market), (self.outside, self.other)):
            provision_development_grant(user, "PERSONNEL_REVIEWER", market=market)

    def submit(self, role="SELLER"):
        return personnel.submit(self.user, role, self.market.pk)

    def approve(self, app):
        return personnel.review(self.reviewer, app.pk, "approve", "CHECKS_PASSED")

    def test_seller_approval_has_one_grant_and_preserves_existing_data(self):
        seller = SellerProfile.objects.create(user=self.user, stall_name="Existing")
        product = Product.objects.create(seller=seller, name="Tomato", price="12.50")
        order = Order.objects.create(buyer=self.user)
        app = self.submit()
        self.assertEqual(workspace_roles(self.user), {"BUYER"})
        with self.assertRaises(ValidationError):
            self.submit()
        self.approve(app)
        app.refresh_from_db()
        self.assertEqual(app.grant.scope, "OWNED")
        self.assertEqual(workspace_roles(self.user), {"BUYER", "SELLER"})
        self.assertEqual(seller_products(self.user).get().pk, product.pk)
        with self.assertRaises(PermissionDenied):
            self.approve(app)
        self.assertEqual(RoleGrant.objects.filter(user=self.user, role="SELLER").count(), 1)
        product.refresh_from_db()
        self.assertEqual(str(product.price), "12.50")
        self.assertTrue(Order.objects.filter(pk=order.pk, buyer=self.user).exists())
        self.assertEqual(SellerProfile.objects.get(user=self.user).stall_name, "Existing")

    def test_verification_change_and_inactive_fail_closed(self):
        app = self.submit()
        User.objects.filter(pk=self.user.pk).update(email="changed@example.test")
        with self.assertRaises(ValidationError):
            self.approve(app)
        self.assertEqual(workspace_roles(self.user), {"BUYER"})
        with self.assertRaises(ValidationError):
            personnel.submit(self.user, "DRIVER", self.market.pk)

    def test_scope_flags_and_self_approval_denied(self):
        app = self.submit()
        for user in (self.outside, self.user):
            with self.assertRaises(PermissionDenied):
                personnel.review(user, app.pk, "approve", "CHECKS_PASSED")
        provision_development_grant(self.user, "PERSONNEL_REVIEWER", market=self.market)
        with self.assertRaises(PermissionDenied):
            personnel.review(self.user, app.pk, "approve", "CHECKS_PASSED")
        with self.assertRaises(PermissionDenied):
            personnel.submit(self.user, "QA", self.market.pk)
        with self.assertRaises(PermissionDenied):
            personnel.invite(self.reviewer, self.reviewer.pk, "QA", self.market.pk)
        with self.assertRaises(PermissionDenied):
            personnel.invite(self.outside, self.user.pk, "QA", self.market.pk)

    def test_qa_invitation_acceptance_and_independent_review(self):
        app = personnel.invite(self.reviewer, self.user.pk, "QA", self.market.pk)
        with self.assertRaises(PermissionDenied):
            personnel.review(self.second, app.pk, "approve", "CHECKS_PASSED")
        with self.assertRaises(PermissionDenied):
            personnel.candidate_action(self.outside, app.pk, "accept")
        personnel.candidate_action(self.user, app.pk, "accept")
        with self.assertRaises(PermissionDenied):
            self.approve(app)
        app = personnel.review(self.second, app.pk, "approve", "CHECKS_PASSED")
        self.assertEqual(app.grant.market_id, self.market.pk)
        self.assertEqual(app.grant.scope, "MARKET")

    def test_staff_approval_no_ops_grant(self):
        app = personnel.invite(self.reviewer, self.user.pk, "ADMIN_STAFF", self.market.pk)
        personnel.candidate_action(self.user, app.pk, "accept")
        app = personnel.review(self.second, app.pk, "approve", "CHECKS_PASSED")
        self.assertEqual(app.status, "APPROVED")
        self.assertIsNone(app.grant_id)
        self.assertEqual(workspace_roles(self.user), {"BUYER"})
        self.assertFalse(self.user.is_staff)

    def test_driver_activation_and_terminal_revocation(self):
        app = self.approve(self.submit("DRIVER"))
        self.assertFalse(DriverProfile.objects.get(user=self.user).available)
        DriverProfile.objects.filter(user=self.user).update(available=True)
        self.assertTrue(available_drivers().filter(pk=self.user.pk).exists())
        personnel.lifecycle(self.reviewer, app.pk, "suspend", "SAFETY")
        self.assertFalse(available_drivers().filter(pk=self.user.pk).exists())
        with self.assertRaises(PermissionDenied):
            personnel.lifecycle(self.outside, app.pk, "reactivate", "RESOLVED")
        personnel.lifecycle(self.reviewer, app.pk, "reactivate", "RESOLVED")
        self.assertTrue(available_drivers().filter(pk=self.user.pk).exists())
        personnel.lifecycle(self.reviewer, app.pk, "revoke", "POLICY")
        with self.assertRaises(ValidationError):
            personnel.lifecycle(self.reviewer, app.pk, "reactivate", "RESOLVED")
        self.assertFalse(available_drivers().filter(pk=self.user.pk).exists())
        self.assertEqual(AuditEvent.objects.filter(action="personnel.grant.revoke", reason="POLICY").count(), 1)
        self.assertTrue(DriverProfile.objects.filter(user=self.user).exists())

    def test_decline_withdraw_and_retry(self):
        app = self.submit()
        personnel.candidate_action(self.user, app.pk, "withdraw")
        with self.assertRaises(PermissionDenied):
            self.approve(app)
        app = self.submit()
        personnel.review(self.reviewer, app.pk, "reject", "INELIGIBLE")
        self.assertEqual(self.submit().status, "SUBMITTED")
        self.assertEqual(workspace_roles(self.user), {"BUYER"})

    def test_http_permissions_csrf_and_render(self):
        self.client.force_login(self.user)
        url = reverse("personnel_applications")
        self.assertContains(self.client.get(url), "Submit application")
        self.assertEqual(self.client.post(url, {"role":"SELLER", "market":self.market.pk}).status_code, 302)
        app = PersonnelApplication.objects.get(user=self.user)
        self.assertEqual(self.client.get(reverse("personnel_review")).status_code, 403)
        reviewer_url = reverse("personnel_reviewer_action", args=[app.pk])
        self.assertEqual(self.client.post(reviewer_url, {"action":"approve","reason":"CHECKS_PASSED"}).status_code, 403)
        self.client.force_login(self.outside)
        self.assertNotContains(self.client.get(reverse("personnel_review")), self.user.username)
        self.client.force_login(self.reviewer)
        self.assertContains(self.client.get(reverse("personnel_review")), self.user.username)
        self.assertEqual(self.client.get(reviewer_url).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.reviewer)
        self.assertEqual(csrf.post(reviewer_url, {"action":"approve","reason":"CHECKS_PASSED"}).status_code, 403)

    @override_settings(DJANGO_ENV="production")
    def test_production_reviewer_disabled(self):
        self.assertFalse(personnel.reviewer_markets(self.reviewer).exists())
        app = self.submit()
        with self.assertRaises(PermissionDenied):
            self.approve(app)


class PersonnelConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_approvals_one_winner(self):
        market = Market.objects.create(name="Race", city="Accra", region="Accra")
        user = candidate("candidate-race")
        reviewers = [candidate("reviewer-race-a"), candidate("reviewer-race-b")]
        for reviewer in reviewers:
            provision_development_grant(reviewer, "PERSONNEL_REVIEWER", market=market)
        app = personnel.submit(user, "SELLER", market.pk)
        barrier = Barrier(2, timeout=10)

        def approve(pk):
            try:
                reviewer = User.objects.get(pk=pk)
                barrier.wait()
                try:
                    personnel.review(reviewer, app.pk, "approve", "CHECKS_PASSED")
                    return "approved"
                except PermissionDenied:
                    return "denied"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(approve, [r.pk for r in reviewers])), ["approved", "denied"])
        self.assertEqual(RoleGrant.objects.filter(user=user, role="SELLER").count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="personnel.grant.issued").count(), 1)
