from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection, close_old_connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from core_app.auth_security import revoke_sessions
from core_app.communications import otp
from core_app.communications.contracts import SubmissionOutcome
from core_app.communications.phone_identity import stage, cancel, complete_synthetic_for_test
from core_app.models import PhoneIdentity, PhoneIdentityRequest, PhoneOTPChallenge, RoleGrant, AuditEvent
from core_app.tests.test_md8_phone_identity import MOCK, P1, P2, PW

CONFIG = dict(MOCK, MD8_OTP_KEY=Fernet.generate_key().decode())
# Fixed fixture codes in tests only, never a runtime override.
CODE = "047193"
OTHER = "628510"


@override_settings(**CONFIG)
class PhoneOTPTests(TestCase):
    def setUp(self):
        self.now = timezone.now()

    def stage(self, purpose="REGISTER", phone=P1, session="fixture", user=None):
        return stage(session_id=session, phone=phone, purpose=purpose,
                     first_name="Synthetic" if purpose == "REGISTER" else "", user_id=user.pk if user else None,
                     password=PW if user else "")

    def issue(self, request_id, session="fixture", user=None, code=CODE, outcome=SubmissionOutcome.ACCEPTED, sms=False, now=None):
        def transport(intent, credential, timestamp):
            self.assertEqual(credential, code)
            return outcome
        with patch("core_app.communications.otp.secrets.randbelow", return_value=int(code)), patch(
                "core_app.communications.otp.mock_submit", side_effect=transport):
            if now:
                with patch("core_app.communications.otp.timezone.now", return_value=now):
                    return otp.issue(request_id=request_id, session_id=session, user_id=user.pk if user else None, sms=sms)
            return otp.issue(request_id=request_id, session_id=session, user_id=user.pk if user else None, sms=sms)

    def verify(self, request_id, code=CODE, session="fixture", user=None):
        return otp.verify(request_id=request_id, session_id=session, user_id=user.pk if user else None, code=code)

    def registered(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        return self.verify(req).user

    def test_real_mock_boundary_and_proof_not_plaintext(self):
        req = self.stage()
        captured = []
        real = otp.mock_submit
        def capture(intent, code, now):
            captured.append(code)
            return real(intent, code, now)
        with patch("core_app.communications.otp.mock_submit", side_effect=capture):
            self.assertTrue(otp.issue(request_id=req, session_id="fixture"))
        row = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertEqual(len(captured[0]), 6)
        self.assertEqual(row.outcome, "accepted")
        self.assertNotEqual(row.digest, captured[0])
        self.assertNotIn(captured[0], str(list(AuditEvent.objects.values_list("reason", flat=True))))
        result = self.verify(req, captured[0])
        row.refresh_from_db()
        self.assertEqual((row.state,row.digest), ("CONSUMED",""))
        self.assertEqual(result.user.email, "")
        self.assertFalse(result.user.has_usable_password())
        self.assertEqual(PhoneIdentity.objects.get(user=result.user).method, "MOCK_OTP")
        self.assertEqual(RoleGrant.objects.filter(user=result.user).values_list("role", flat=True).get(), "BUYER")
        self.assertIsNone(self.verify(req, captured[0]))

    def test_bound_to_session_and_purpose_and_expiry(self):
        req = self.stage()
        self.assertFalse(self.issue(req, session="wrong"))
        self.assertTrue(self.issue(req))
        row = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertIsNone(self.verify(req, session="wrong"))
        with patch("core_app.communications.otp.timezone.now", return_value=row.expires_at):
            self.assertIsNone(self.verify(req))
        row.refresh_from_db()
        self.assertEqual(row.state, "EXPIRED")
        self.assertFalse(User.objects.exists())

    def test_resend_delay_and_old_code(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        first = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertFalse(self.issue(req, code=OTHER))
        self.assertTrue(self.issue(req, code=OTHER, now=first.created_at+timedelta(seconds=61)))
        first.refresh_from_db()
        self.assertEqual((first.state, first.digest), ("SUPERSEDED",""))
        with patch("core_app.communications.otp.timezone.now", return_value=first.created_at+timedelta(seconds=62)):
            self.assertIsNone(self.verify(req))
            self.assertIsNotNone(self.verify(req, OTHER))

    def test_no_reissue_of_previous_code_on_random_collision(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        first = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertFalse(self.issue(req, code=CODE, now=first.created_at+timedelta(seconds=61)))
        self.assertEqual(PhoneOTPChallenge.objects.count(),1)
        self.assertTrue(self.issue(req, code=OTHER, now=first.created_at+timedelta(seconds=61)))
        self.assertEqual(PhoneOTPChallenge.objects.count(),2)

    def test_five_failures_across_resends(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        for _ in range(3):
            self.assertIsNone(self.verify(req, OTHER))
        first = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertTrue(self.issue(req, code=OTHER, now=first.created_at+timedelta(seconds=61)))
        with patch("core_app.communications.otp.timezone.now", return_value=first.created_at+timedelta(seconds=62)):
            for _ in range(2):
                self.assertIsNone(self.verify(req, CODE))
        self.assertEqual(PhoneOTPChallenge.objects.filter(request_id=req).latest("sequence").state, "LOCKED")
        self.assertIsNone(self.verify(req, OTHER))
        self.assertFalse(User.objects.exists())

    def test_sms_only_explicit_known_rejection(self):
        req = self.stage()
        self.assertFalse(self.issue(req, sms=True))
        self.assertTrue(self.issue(req, outcome=SubmissionOutcome.PERMANENT_REJECTION))
        first = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertIsNone(self.verify(req))
        self.assertFalse(self.issue(req, sms=True))
        self.assertTrue(self.issue(req, sms=True, code=OTHER, now=first.created_at+timedelta(seconds=61)))
        self.assertEqual(PhoneOTPChallenge.objects.filter(request_id=req).latest("sequence").channel, "sms")
        with patch("core_app.communications.otp.timezone.now", return_value=first.created_at+timedelta(seconds=62)):
            self.assertIsNotNone(self.verify(req, OTHER))

    def test_unknown_blocks_retry_and_fallback(self):
        req = self.stage()
        self.assertTrue(self.issue(req, outcome=SubmissionOutcome.UNKNOWN))
        first = PhoneOTPChallenge.objects.get(request_id=req)
        now = first.created_at+timedelta(seconds=61)
        self.assertFalse(self.issue(req, now=now))
        self.assertFalse(self.issue(req, sms=True, now=now))
        self.assertIsNone(self.verify(req))
        self.assertEqual(PhoneOTPChallenge.objects.count(), 1)

    def test_accepted_whatsapp_does_not_fallback(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        first = PhoneOTPChallenge.objects.get(request_id=req)
        self.assertFalse(self.issue(req, sms=True, now=first.created_at+timedelta(seconds=61)))
        self.assertEqual(PhoneOTPChallenge.objects.count(), 1)

    def test_daily_budget_and_recovery(self):
        from core_app.communications.config import CommunicationConfig
        req = self.stage()
        with override_settings(MD8_COMMUNICATION=CommunicationConfig("test","mock",1)):
            self.assertTrue(self.issue(req))
            req2 = self.stage(phone=P2, session="two")
            self.assertFalse(self.issue(req2, session="two"))
        recovery = self.stage(purpose="RECOVER", session="recover")
        self.assertFalse(self.issue(recovery, session="recover"))

    def test_login_only_mock_claim_and_generation(self):
        user = self.registered()
        req = self.stage("LOGIN", session="login")
        self.assertTrue(self.issue(req, session="login"))
        revoke_sessions(user)
        self.assertIsNone(self.verify(req, session="login"))
        req = self.stage("LOGIN", session="fresh")
        self.assertTrue(self.issue(req, session="fresh"))
        result = self.verify(req, session="fresh")
        self.assertEqual(result.user.pk, user.pk)
        self.assertEqual(User.objects.count(), 1)
        out = StringIO()
        call_command("check_phone_identity_integrity", stdout=out)
        self.assertIn("passed", out.getvalue())
        call_command("check_phone_otp_integrity", stdout=out)
        self.assertIn("Mock OTP structural integrity passed", out.getvalue())

    def test_unknown_and_legacy_phone_do_not_authenticate(self):
        user = User.objects.create_user("legacy", password=PW)
        user.profile.phone = P1
        user.profile.save(update_fields=["phone"])
        req = self.stage("LOGIN")
        self.assertTrue(self.issue(req))
        self.assertIsNone(self.verify(req))
        req = self.stage("REGISTER", session="synthetic", phone=P2)
        complete_synthetic_for_test(request_id=req, session_id="synthetic")
        req = self.stage("LOGIN", session="login", phone=P2)
        self.assertTrue(self.issue(req, session="login"))
        self.assertIsNone(self.verify(req, session="login"))

    def test_occupied_phone_and_email_no_merge(self):
        user = self.registered()
        req = self.stage("REGISTER", session="duplicate")
        self.assertTrue(self.issue(req, session="duplicate"))
        self.assertIsNone(self.verify(req, session="duplicate"))
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(PhoneIdentity.objects.get().user_id, user.pk)
        self.assertEqual(PhoneOTPChallenge.objects.filter(request_id=req).get().state, "CONSUMED")

    def test_link_change_revoke_and_staff_deny(self):
        user = User.objects.create_user("legacy", password=PW)
        req = self.stage("LINK", user=user)
        self.assertTrue(self.issue(req, user=user))
        self.assertIsNotNone(self.verify(req, user=user))
        req = self.stage("CHANGE", phone=P2, user=user)
        self.assertTrue(self.issue(req, user=user))
        self.assertIsNotNone(self.verify(req, user=user))
        self.assertEqual(PhoneIdentity.objects.filter(user=user, revoked_at__isnull=True).get().revision, 2)
        req = self.stage("LOGIN", phone=P2, session="login")
        self.assertTrue(self.issue(req, session="login"))
        User.objects.filter(pk=user.pk).update(is_staff=True)
        self.assertIsNone(self.verify(req, session="login"))
        self.assertIsNone(otp.PhoneOTPBackend().get_user(user.pk))

    def test_cancel_closes_code_and_no_live_mode(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        cancel(request_id=req, session_id="fixture")
        self.assertEqual(PhoneOTPChallenge.objects.get(request_id=req).state,"SUPERSEDED")
        self.assertIsNone(self.verify(req))
        with override_settings(MD8_OTP_KEY=""):
            self.assertFalse(otp.otp_enabled())
            self.assertEqual(self.client.get(reverse("phone_login")).status_code, 404)
        with override_settings(DJANGO_ENV="production"):
            self.assertFalse(otp.otp_enabled())

    def test_http_csrf_private_login_and_session_rotation(self):
        client = Client(enforce_csrf_checks=True)
        url = reverse("phone_register")
        page = client.get(url)
        self.assertEqual(page.status_code,200)
        self.assertEqual(client.post(url, {"phone":P1,"first_name":"Synthetic"}).status_code,403)
        def post(data):
            return client.post(url,data,HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)
        self.assertEqual(post({"phone":P1,"first_name":"Synthetic"}).status_code,302)
        old_session = client.session.session_key
        with patch("core_app.communications.otp.secrets.randbelow", return_value=int(CODE)):
            self.assertEqual(post({"action":"whatsapp"}).status_code,302)
        page = client.get(url)
        self.assertNotContains(page,CODE)
        self.assertIn("no-store",page.headers["Cache-Control"])
        self.assertEqual(post({"action":"verify","code":CODE}).status_code,302)
        self.assertNotEqual(client.session.session_key,old_session)
        self.assertEqual(client.session["_auth_user_backend"],otp.BACKEND)
        user_id = int(client.session["_auth_user_id"])
        self.assertEqual(client.get(reverse("profile")).status_code,200)
        User.objects.filter(pk=user_id).update(is_staff=True)
        self.assertEqual(client.get(reverse("profile")).status_code,302)
        # Legacy registration/login still works independently of OTP backend.

    @skipUnless(connection.vendor=="postgresql","PostgreSQL guard")
    def test_database_evidence_guard(self):
        req = self.stage()
        self.assertTrue(self.issue(req))
        row = PhoneOTPChallenge.objects.get(request_id=req)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PhoneOTPChallenge.objects.filter(pk=row.pk).update(digest="forged")
        self.assertIsNotNone(self.verify(req))
        with self.assertRaises(IntegrityError), transaction.atomic():
            PhoneOTPChallenge.objects.filter(pk=row.pk).update(state="OPEN",digest="forged",closed_at=None)


@override_settings(**CONFIG)
@skipUnless(connection.vendor=="postgresql","PostgreSQL concurrency")
class OTPConcurrency(TransactionTestCase):
    def test_same_code_is_consumed_once(self):
        req = stage(session_id="race", phone=P1, purpose="REGISTER", first_name="Synthetic")
        with patch("core_app.communications.otp.secrets.randbelow",return_value=int(CODE)):
            self.assertTrue(otp.issue(request_id=req,session_id="race"))
        barrier = Barrier(2)
        def worker(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return bool(otp.verify(request_id=req, session_id="race",code=CODE))
            finally:
                close_old_connections()
        with ThreadPoolExecutor(2) as executor:
            results=list(executor.map(worker,range(2)))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(User.objects.count(),1)


@override_settings(**CONFIG)
class OTPMigration(TransactionTestCase):
    def test_upgrade_and_evidence_downgrade_refusal(self):
        from django.db.migrations.executor import MigrationExecutor
        target=("core_app","0040_phone_identity")
        after=("core_app","0041_phone_otp")
        executor=MigrationExecutor(connection)
        executor.migrate([target])
        try:
            user=User.objects.create_user("legacy-c",password=PW)
            req=stage(session_id="old",phone=P1,purpose="LINK",user_id=user.pk,password=PW)
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(PhoneIdentityRequest.objects.get(pk=req).user_id,user.pk)
            with patch("core_app.communications.otp.secrets.randbelow",return_value=int(CODE)):
                self.assertTrue(otp.issue(request_id=req,session_id="old",user_id=user.pk))
            with self.assertRaisesMessage(RuntimeError,"Refuse downgrade with retained OTP evidence"):
                MigrationExecutor(connection).migrate([target])
        finally:
            executor=MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
