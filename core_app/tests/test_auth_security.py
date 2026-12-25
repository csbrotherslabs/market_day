from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core_app.auth_security import allowed, email_verified, LIMITS
from core_app.models import AuthThrottle, EmailChallenge, Profile, RecoveryRequest, AuditEvent

PASSWORD = "Strong!Synthetic-secret-2026"


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AuthSecurityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("security-user", email="security@example.invalid", password=PASSWORD)
        self.peer = User.objects.create_user("security-peer", email="peer@example.invalid", password=PASSWORD)
        self.client.force_login(self.user)

    def request_link(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("email_verify"))
        return urlsplit(next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("http"))).path

    def confirm(self, link, client=None):
        client = client or self.client
        self.assertRedirects(client.get(link), reverse("email_challenge_confirm"), fetch_redirect_response=False)
        return client.post(reverse("email_challenge_confirm"))

    def fresh(self):
        return User.objects.get(pk=self.user.pk)

    def test_verified_email_only_after_csrf_confirmation_and_no_replay(self):
        link = self.request_link()
        self.assertFalse(email_verified(self.fresh()))
        self.assertNotIn(link.split("/")[-2], EmailChallenge.objects.get().digest)
        self.client.get(link)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        csrf.get(link)
        self.assertEqual(csrf.post(reverse("email_challenge_confirm")).status_code, 403)
        self.assertFalse(email_verified(self.fresh()))
        self.confirm(link)
        self.assertTrue(email_verified(self.fresh()))
        self.assertIsNotNone(EmailChallenge.objects.get().consumed_at)
        stamp = self.fresh().profile.email_verified_at
        self.confirm(link)
        self.assertEqual(self.fresh().profile.email_verified_at, stamp)

    def test_wrong_account_and_expired_or_superseded_links(self):
        old = self.request_link()
        new = self.request_link()
        self.confirm(old)
        self.assertFalse(email_verified(self.fresh()))
        other = Client()
        other.force_login(self.peer)
        self.confirm(new, other)
        self.assertFalse(email_verified(self.fresh()))
        EmailChallenge.objects.filter(consumed_at__isnull=True).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.confirm(new)
        self.assertFalse(email_verified(self.fresh()))

    def test_email_change_staged_conflict_and_session_revocation(self):
        self.confirm(self.request_link())
        other = Client()
        other.force_login(self.user)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("profile"), {"email":"new@example.invalid", "current_password":PASSWORD,
                "theme_preference":"light", "first_name":"Changed"})
        self.assertEqual(self.fresh().email, "security@example.invalid")
        target_mail = next(m for m in mail.outbox if m.to == ["new@example.invalid"])
        link = urlsplit(next(line for line in target_mail.body.splitlines() if line.startswith("http"))).path
        self.assertTrue(any(m.to == ["security@example.invalid"] and "requested" in m.subject for m in mail.outbox))
        self.confirm(link)
        self.assertEqual(self.fresh().email, "new@example.invalid")
        self.assertTrue(email_verified(self.fresh()))
        self.assertRedirects(other.get(reverse("profile")), reverse("login") + "?next=/accounts/profile/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse("profile")), reverse("login") + "?next=/accounts/profile/", fetch_redirect_response=False)

    def test_email_claimed_during_pending_change(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("profile"), {"email":"pending@example.invalid", "current_password":PASSWORD,
                "theme_preference":"light"})
        link = urlsplit(next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("http"))).path
        User.objects.create_user("new-claim", email="pending@example.invalid")
        self.confirm(link)
        self.assertEqual(self.fresh().email, "security@example.invalid")

    def test_direct_email_updates_clear_trust_even_when_restored(self):
        self.confirm(self.request_link())
        User.objects.filter(pk=self.user.pk).update(email="modified@example.invalid")
        User.objects.filter(pk=self.user.pk).update(email="security@example.invalid")
        self.assertFalse(email_verified(self.fresh()))
        self.assertRedirects(self.client.get(reverse("profile")), reverse("login") + "?next=/accounts/profile/", fetch_redirect_response=False)

    def test_unverified_recovery_and_unknown_have_same_response(self):
        guest = Client()
        for email in (self.user.email, "unknown@example.invalid", self.peer.email):
            response = guest.post(reverse("password_reset"), {"email":email})
            self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(RecoveryRequest.objects.exists())
        self.confirm(self.request_link())
        guest.post(reverse("password_reset"), {"email": self.user.email})
        self.assertEqual(len(mail.outbox), 2)

    def test_revocation_requires_password_and_csrf_and_invalidates_links(self):
        link = self.request_link()
        second = Client()
        second.force_login(self.user)
        self.client.post(reverse("signout_everywhere"), {"current_password":"wrong"})
        self.assertIn("_auth_user_id", self.client.session)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(reverse("signout_everywhere"), {"current_password":PASSWORD}).status_code, 403)
        self.client.post(reverse("signout_everywhere"), {"current_password":PASSWORD})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(second.get(reverse("profile")).status_code, 302)
        self.client.force_login(self.user)
        self.confirm(link)
        self.assertFalse(email_verified(self.fresh()))

    def test_login_limits_apply_across_username_and_email_aliases(self):
        with patch.dict(LIMITS, {"login": (300, 100, 2)}):
            self.assertIsNone(authenticate(username=self.user.username, password="wrong"))
            self.assertIsNone(authenticate(username=self.user.email.upper(), password="wrong"))
            self.assertIsNone(authenticate(username=self.user.username, password=PASSWORD))
        self.assertEqual(AuditEvent.objects.filter(action="auth.login.failed", actor=self.user).count(), 2)
        self.assertFalse(AuthThrottle.objects.filter(key__contains=self.user.username).exists())

    def test_reset_throttle_generic_and_no_request_residue(self):
        self.confirm(self.request_link())
        guest = Client()
        with patch.dict(LIMITS, {"reset": (900, 100, 1)}):
            for _ in range(2):
                self.assertRedirects(guest.post(reverse("password_reset"), {"email": self.user.email}), reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 2)
        self.assertFalse(RecoveryRequest.objects.exists())

    def test_production_recovery_publishes_request_id_only_for_known_and_unknown(self):
        guest = Client()
        with override_settings(DJANGO_ENV="production", ACCOUNT_PUBLIC_ORIGIN="https://testserver"):
            with patch("core_app.tasks.process_recovery_request.apply_async") as enqueue:
                for addr in (self.user.email, "unknown@example.invalid"):
                    self.assertRedirects(guest.post(reverse("password_reset"), {"email":addr}), reverse("password_reset_done"))
                self.assertEqual(enqueue.call_count, 2)
                for call in enqueue.call_args_list:
                    self.assertIsInstance(call.kwargs["args"][0], int)
                    self.assertEqual(call.kwargs["args"][1], "https://testserver")
                    self.assertFalse(call.kwargs["retry"])
                self.assertEqual(RecoveryRequest.objects.count(), 2)

    def test_pruning_keeps_current_records(self):
        from core_app.models import RecoveryRequest
        current = RecoveryRequest.objects.create(email="current@example.invalid")
        stale = RecoveryRequest.objects.create(email="stale@example.invalid")
        RecoveryRequest.objects.filter(pk=stale.pk).update(created_at=timezone.now()-timedelta(minutes=11))
        call_command("prune_auth_security", stdout=StringIO())
        self.assertTrue(RecoveryRequest.objects.filter(pk=current.pk).exists())
        self.assertFalse(RecoveryRequest.objects.filter(pk=stale.pk).exists())


@skipUnless(connection.vendor == "postgresql", "PostgreSQL rate-limit concurrency")
class AuthSecurityConcurrencyTests(TransactionTestCase):
    def test_concurrent_rate_limit_one_winner(self):
        barrier = Barrier(2, timeout=10)
        def attempt():
            try:
                barrier.wait()
                return allowed(None, "login", "concurrent-identity")
            finally:
                connections.close_all()
        with patch.dict(LIMITS, {"login":(300, 100, 1)}):
            with ThreadPoolExecutor(max_workers=2) as pool:
                a, b = pool.submit(attempt), pool.submit(attempt)
                self.assertCountEqual([a.result(timeout=20), b.result(timeout=20)], [True, False])


    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_concurrent_password_reset_token_has_one_winner(self):
        user = User.objects.create_user("recovery-race", email="race@example.invalid", password=PASSWORD)
        Profile.objects.filter(user=user).update(verified_email=user.email, email_verified_at=timezone.now())
        Client().post(reverse("password_reset"), {"email":user.email})
        path = urlsplit(next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("http"))).path
        barrier = Barrier(2, timeout=10)
        def reset(password):
            try:
                client = Client()
                form_url = client.get(path).url
                barrier.wait()
                response = client.post(form_url, {"new_password1":password,"new_password2":password})
                return response.status_code
            finally:
                connections.close_all()
        passwords = ["Synthetic-recovered!2026-A", "Synthetic-recovered!2026-B"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b = (pool.submit(reset, p) for p in passwords)
            self.assertCountEqual([a.result(timeout=20), b.result(timeout=20)], [200,302])
        current = User.objects.get(pk=user.pk)
        self.assertEqual(sum(current.check_password(p) for p in passwords), 1)
        self.assertEqual(AuditEvent.objects.filter(actor=user, action="auth.password.recovered").count(), 1)
