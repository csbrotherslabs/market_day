from datetime import timedelta
from io import StringIO
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction, close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core_app.communications.config import CommunicationConfig
from core_app.communications.phone_crypto import normalize_phone, validate_keys
from core_app.communications.phone_identity import (
    stage, cancel, complete_synthetic_for_test, masked, SESSION_REQUEST,
)
from core_app.models import PhoneIdentity, PhoneIdentityRequest, Profile, RoleGrant

# Explicit fixture-only test environment: Django test does not change the project
# DJANGO_ENV setting when invoked from a development shell. Keep the runtime
# synthetic-activation guard unchanged and never use real contacts or keys.
MOCK = dict(DJANGO_ENV="test", MD8_COMMUNICATION=CommunicationConfig("test", "mock", 100),
            MD8_PHONE_INDEX_KEY=Fernet.generate_key().decode(),
            MD8_PHONE_ENCRYPTION_KEY=Fernet.generate_key().decode())
P1, P2 = "0200000001", "0500000002"
PW = "Test-confidential-passphrase-8"


@override_settings(**MOCK)
class PhoneIdentityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("existing", email="existing@example.test", password=PW)

    def register(self, session="anonymous", phone=P1, email=""):
        return stage(session_id=session, phone=phone, purpose="REGISTER", first_name="Synthetic", email=email)

    def link(self, session="existing-session", phone=P1, purpose="LINK"):
        return stage(session_id=session, phone=phone, purpose=purpose, user_id=self.user.pk, password=PW)

    def test_normalize_and_keys(self):
        for value in (P1, "+233 20-000-0001", "00233 20 000 0001"):
            self.assertEqual(normalize_phone(value), "+233200000001")
        for value in ("+2330200000001", "+13215551234", "0300000001", "０２０００００００１", "0200000001 ext 3", "020000000"):
            with self.assertRaises(ValueError):
                normalize_phone(value)
        with self.assertRaises(ValueError):
            validate_keys(MOCK["MD8_PHONE_INDEX_KEY"], MOCK["MD8_PHONE_INDEX_KEY"])
        with self.assertRaises(ValueError):
            validate_keys("!", "")

    def test_registration_is_pending_and_email_optional(self):
        self.user.profile.phone = P1
        self.user.profile.save(update_fields=["phone"])
        req = self.register()
        row = PhoneIdentityRequest.objects.get(pk=req)
        self.assertEqual(User.objects.count(), 1)
        self.assertNotIn(P1, row.payload)
        self.assertNotIn("+233200000001", row.payload)
        self.assertNotIn("anonymous", row.session_key)
        self.assertFalse(PhoneIdentity.objects.exists())
        claim = complete_synthetic_for_test(request_id=req, session_id="anonymous")
        self.assertNotEqual(claim.user_id, self.user.pk)
        self.assertEqual(claim.user.email, "")
        self.assertFalse(claim.user.has_usable_password())
        self.assertEqual(list(RoleGrant.objects.filter(user=claim.user).values_list("role", flat=True)), ["BUYER"])
        self.assertEqual(Profile.objects.get(user=self.user).phone, P1)
        row.refresh_from_db()
        self.assertEqual((row.state, row.payload), ("COMPLETED", ""))
        self.assertEqual(masked(claim), "+233 ••• ••• 001")

    def test_duplicate_claim_and_email_never_merge(self):
        complete_synthetic_for_test(request_id=self.link(), session_id="existing-session", user_id=self.user.pk)
        for phone, email in ((P1, ""), (P2, self.user.email)):
            req = self.register(phone=phone, email=email)
            with self.assertRaises(PermissionDenied):
                complete_synthetic_for_test(request_id=req, session_id="anonymous")
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(PhoneIdentity.objects.count(), 1)

    def test_change_revokes_old_claim_and_sessions_and_holds_number(self):
        initial = complete_synthetic_for_test(request_id=self.link(), session_id="existing-session", user_id=self.user.pk)
        generation = Profile.objects.get(user=self.user).session_generation
        self.client.force_login(self.user)
        req = self.link(phone=P2, purpose="CHANGE")
        replacement = complete_synthetic_for_test(request_id=req, session_id="existing-session", user_id=self.user.pk)
        initial.refresh_from_db()
        self.assertIsNotNone(initial.revoked_at)
        self.assertEqual(replacement.revision, 2)
        self.assertEqual(Profile.objects.get(user=self.user).session_generation, generation+1)
        self.client.get(reverse("profile"))
        self.assertNotIn("_auth_user_id", self.client.session)
        req = self.register(phone=P1)
        with self.assertRaises(PermissionDenied):
            complete_synthetic_for_test(request_id=req, session_id="anonymous")

    def test_wrong_session_cancel_and_generation(self):
        req = self.link()
        with self.assertRaises(PermissionDenied):
            complete_synthetic_for_test(request_id=req, session_id="wrong", user_id=self.user.pk)
        cancel(request_id=req, session_id="wrong", user_id=self.user.pk)
        self.assertEqual(PhoneIdentityRequest.objects.get(pk=req).state, "PENDING")
        self.user.set_password("Changed-test-only-password-9")
        self.user.save(update_fields=["password"])
        with self.assertRaises(PermissionDenied):
            complete_synthetic_for_test(request_id=req, session_id="existing-session", user_id=self.user.pk)
        cancel(request_id=req, session_id="existing-session", user_id=self.user.pk)
        self.assertEqual(PhoneIdentityRequest.objects.get(pk=req).payload, "")

    def test_expiry_resend_and_replay(self):
        first = self.register()
        req = self.register(phone=P2)
        self.assertEqual(PhoneIdentityRequest.objects.get(pk=first).state, "CANCELLED")
        # Move service clock forward; do not mutate retained timestamps.
        from unittest.mock import patch
        with patch("core_app.communications.phone_identity.timezone.now", return_value=timezone.now()+timedelta(minutes=16)):
            with self.assertRaises(PermissionDenied):
                complete_synthetic_for_test(request_id=req, session_id="anonymous")
        complete_synthetic_for_test(request_id=req, session_id="anonymous")
        with self.assertRaises(PermissionDenied):
            complete_synthetic_for_test(request_id=req, session_id="anonymous")

    def test_privileged_and_recovery_fail_closed(self):
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        with self.assertRaises(PermissionDenied):
            self.link()
        req = stage(session_id="anonymous", purpose="RECOVER", phone=P1)
        with self.assertRaises(PermissionDenied):
            complete_synthetic_for_test(request_id=req, session_id="anonymous")
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(PhoneIdentity.objects.exists())

    def test_http_preview_does_not_activate_or_expose_claim(self):
        url = reverse("phone_register")
        response = self.client.post(url, {"phone": P1, "first_name":"Synthetic", "role":"ADMIN_STAFF"})
        self.assertEqual(response.status_code, 302)
        self.assertIn(SESSION_REQUEST, self.client.session)
        response = self.client.get(url)
        self.assertContains(response, "Request prepared")
        self.assertNotContains(response, P1)
        self.assertFalse(PhoneIdentity.objects.exists())
        self.assertEqual(User.objects.count(), 1)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(self.client.post(url, {"action":"cancel"}).status_code, 302)
        with override_settings(MD8_COMMUNICATION=CommunicationConfig("test")):
            self.assertEqual(self.client.get(url).status_code, 404)
        req = self.register()
        for environment in ("development", "production"):
            with self.subTest(environment=environment), override_settings(DJANGO_ENV=environment):
                with self.assertRaisesMessage(PermissionDenied, "Synthetic activation is unavailable."):
                    complete_synthetic_for_test(request_id=req, session_id="anonymous")
                self.assertEqual(PhoneIdentityRequest.objects.get(pk=req).state, "PENDING")
                self.assertFalse(PhoneIdentity.objects.exists())

    def test_profile_contact_is_not_claim_and_numeric_username_unchanged(self):
        numeric = User.objects.create_user(P1, password=PW)
        self.assertTrue(self.client.login(username=P1, password=PW))
        self.assertEqual(int(self.client.session["_auth_user_id"]), numeric.pk)
        self.assertFalse(PhoneIdentity.objects.exists())
        self.user.profile.phone = P1
        self.user.profile.save(update_fields=["phone"])
        numeric.profile.phone = P1
        numeric.profile.save(update_fields=["phone"])
        out = StringIO()
        call_command("check_phone_identity_integrity", stdout=out)
        self.assertIn("duplicate number groups 1", out.getvalue())
        self.assertNotIn(P1, out.getvalue())

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL retained evidence guards")
    def test_postgres_history_guard(self):
        claim = complete_synthetic_for_test(request_id=self.link(), session_id="existing-session", user_id=self.user.pk)
        for mutation in (
            lambda: PhoneIdentity.objects.filter(pk=claim.pk).update(revision=9),
            lambda: PhoneIdentityRequest.objects.filter(pk=claim.request_id).update(state="PENDING", closed_at=None, payload="forged"),
            lambda: PhoneIdentity.objects.filter(pk=claim.pk).delete(),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutation()


@override_settings(**MOCK)
@skipUnless(connection.vendor == "postgresql", "PostgreSQL concurrent uniqueness")
class PhoneIdentityConcurrency(TransactionTestCase):
    def test_simultaneous_verified_registration_one_owner(self):
        requests = [stage(session_id=s, purpose="REGISTER", phone=P1, first_name="Synthetic") for s in ("one", "two")]
        barrier = Barrier(2)
        def worker(pair):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                complete_synthetic_for_test(request_id=pair[0], session_id=pair[1])
                return True
            except PermissionDenied:
                return False
            finally:
                close_old_connections()
        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(worker, zip(requests, ("one","two"))))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(PhoneIdentity.objects.count(), 1)
        self.assertEqual(User.objects.count(), 1)


@override_settings(**MOCK)
class PhoneIdentityMigration(TransactionTestCase):
    def test_upgrade_preserves_legacy_and_refuses_retained_downgrade(self):
        from django.db.migrations.executor import MigrationExecutor
        before = ("core_app", "0039_delivery_communication")
        after = ("core_app", "0040_phone_identity")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        try:
            user = User.objects.create_user("legacy", email="legacy@example.test", password=PW)
            Profile.objects.filter(user=user).update(phone=P1)
            self.assertFalse("core_app_phoneidentity" in connection.introspection.table_names())
            output = StringIO()
            call_command("check_phone_identity_integrity", stdout=output)
            self.assertIn("migration not yet applied", output.getvalue())
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(User.objects.get(pk=user.pk).password, user.password)
            self.assertEqual(Profile.objects.get(user=user).phone, P1)
            self.assertEqual(RoleGrant.objects.filter(user=user, role="BUYER").count(), 1)
            self.assertFalse(PhoneIdentity.objects.exists())
            stage(session_id="migration", purpose="LINK", user_id=user.pk, password=PW, phone=P1)
            with self.assertRaisesMessage(RuntimeError, "Refuse downgrade"):
                MigrationExecutor(connection).migrate([before])
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


@override_settings(**MOCK)
class PhoneRequestExpiry(TestCase):
    def test_expire_payload_requires_confirmation_and_retains_metadata(self):
        from unittest.mock import patch
        from django.core.management.base import CommandError
        req = stage(session_id="expired", purpose="REGISTER", phone=P1, first_name="Synthetic")
        with self.assertRaises(CommandError):
            call_command("expire_phone_requests")
        with patch("core_app.management.commands.expire_phone_requests.timezone.now",
                   return_value=timezone.now()+timedelta(minutes=16)):
            call_command("expire_phone_requests", confirm_synthetic=True, stdout=StringIO())
        row = PhoneIdentityRequest.objects.get(pk=req)
        self.assertEqual((row.state, row.payload), ("CANCELLED", ""))
        self.assertTrue(row.phone_key)
        self.assertFalse(User.objects.exists())
