"""MD2.A: shared identity index, atomic account writes, and legacy migration."""
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.management import call_command, CommandError
from django.db import IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from core_app.models import IdentityKey, Profile, EmailChallenge
from django.utils import timezone


PASSWORD = "Synthetic!Test-2026-xQ"
def registration(**overrides):
    data = {"first_name": "Demo", "last_name": "Buyer", "username": "unique-buyer",
            "email": "unique@example.invalid", "password": PASSWORD, "confirm_password": PASSWORD,
            "role": "BUYER", "phone": "0123456789"}
    return dict(data, **overrides)


class IdentityFoundationTests(TestCase):
    def test_shared_namespace_and_nullable_email(self):
        user = User.objects.create_user("Name", email="Mailbox@Example.invalid")
        User.objects.create_user("other")
        User.objects.create_user("another")
        for username, email in (("NAME", ""), ("new", "mailbox@example.invalid"),
                                ("Mailbox@example.invalid", ""), ("new", " name ")):
            with self.subTest(username=username, email=email), self.assertRaises(IntegrityError), transaction.atomic():
                User.objects.create_user(username, email=email)
        self.assertEqual(set(IdentityKey.objects.filter(user=user).values_list("key", flat=True)),
                         {"name", "mailbox@example.invalid"})
        same = User.objects.create_user("same@example.invalid", email="SAME@example.invalid")
        self.assertEqual(IdentityKey.objects.filter(user=same).count(), 1)

    def test_direct_updates_bulk_creates_and_deletes(self):
        first = User.objects.create_user("first", email="first@example.invalid")
        second = User.objects.create_user("second")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=second.pk).update(email="FIRST@example.invalid")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.bulk_create([User(username="FIRST@EXAMPLE.INVALID")])
        User.objects.filter(pk=first.pk).update(email="changed@example.invalid")
        self.assertFalse(IdentityKey.objects.filter(key="first@example.invalid").exists())
        self.assertTrue(IdentityKey.objects.filter(key="changed@example.invalid", user=first).exists())
        first.delete()
        self.assertFalse(IdentityKey.objects.filter(key="changed@example.invalid").exists())

    def test_login_exact_owner_case_insensitive_and_inactive(self):
        user = User.objects.create_user("MixedName", email="Mixed@Example.invalid", password=PASSWORD)
        for login_value in ("MIXEDNAME", "mixed@example.invalid", " MixedName "):
            self.assertEqual(authenticate(username=login_value, password=PASSWORD), user)
        self.assertIsNone(authenticate(username="mixedname", password="wrong"))
        self.assertIsNone(authenticate(username="unknown", password=PASSWORD))
        self.assertIsNone(authenticate(username="bad\x00identifier", password=PASSWORD))
        User.objects.filter(pk=user.pk).update(is_active=False)
        self.assertIsNone(authenticate(username="mixedname", password=PASSWORD))

    def test_registration_validation_and_staff_denial(self):
        url = reverse("register")
        for overrides in (
            {"email": "not-an-email"}, {"first_name": "a" * 151}, {"username": "bad name"},
            {"username": "x" * 151}, {"phone": "1" * 31}, {"confirm_password": "wrong"},
            {"role": "ADMIN_STAFF"}, {"role": "QA"}, {"role": "SELLER"}, {"role": "DRIVER"}, {"password": "123", "confirm_password": "123"},
        ):
            with self.subTest(overrides=overrides):
                response = self.client.post(url, registration(**overrides))
                self.assertEqual(response.status_code, 200)
                self.assertFalse(User.objects.exists())
        response = self.client.post(url, registration(email="UNIQUE@EXAMPLE.INVALID"))
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        user = User.objects.get()
        self.assertEqual(user.email, "unique@example.invalid")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.profile.role, "BUYER")

    def test_registration_rollback_and_conflict_response(self):
        with patch.object(Profile, "save", side_effect=IntegrityError("synthetic")):
            response = self.client.post(reverse("register"), registration())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.exists())
        self.assertFalse(IdentityKey.objects.exists())
        self.assertNotIn("_auth_user_id", self.client.session)
        other = User.objects.create_user("unique-buyer")
        response = self.client.post(reverse("register"), registration(username="UNIQUE-BUYER"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(other.profile.role, "BUYER")

    def test_account_change_rejects_cross_identifier_and_rolls_back(self):
        actor = User.objects.create_user("buyer", email="old@example.invalid", password=PASSWORD)
        User.objects.create_user("claimed@example.invalid")
        self.client.force_login(actor)
        data = {"email": "CLAIMED@example.invalid", "current_password": PASSWORD,
                "first_name": "Changed", "theme_preference": "light"}
        self.client.post(reverse("profile"), data)
        actor.refresh_from_db()
        self.assertEqual(actor.email, "old@example.invalid")
        self.assertEqual(actor.first_name, "")
        data["email"] = "new@example.invalid"
        self.client.post(reverse("profile"), data)
        actor.refresh_from_db()
        self.assertEqual(actor.email, "old@example.invalid")
        self.assertTrue(EmailChallenge.objects.filter(user=actor, target_email="new@example.invalid").exists())
        self.assertEqual(authenticate(username="old@example.invalid", password=PASSWORD), actor)
        self.assertIsNone(authenticate(username="new@example.invalid", password=PASSWORD))

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_reset_does_not_use_username_as_email(self):
        from django.core import mail
        user = User.objects.create_user("not-mailbox@example.invalid", email="actual@example.invalid", password=PASSWORD)
        Profile.objects.filter(user=user).update(verified_email=user.email, email_verified_at=timezone.now())
        self.client.post(reverse("password_reset"), {"email": "not-mailbox@example.invalid"})
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(reverse("password_reset"), {"email": "ACTUAL@example.invalid"})
        self.assertEqual(len(mail.outbox), 1)

    def test_standard_admin_forms_validate_cross_identifier(self):
        from core_app.account_forms import IdentityAdminCreationForm, IdentityAdminChangeForm
        owner = User.objects.create_user("existing", email="owned@example.invalid")
        other = User.objects.create_user("other")
        create = IdentityAdminCreationForm(data={"username": "OWNED@example.invalid",
            "password1": PASSWORD, "password2": PASSWORD, "usable_password": "true"})
        self.assertFalse(create.is_valid())
        self.assertIn("username", create.errors)
        change = IdentityAdminChangeForm(instance=other, data={"username": "other",
            "email": owner.email, "is_active": True})
        self.assertFalse(change.is_valid())
        self.assertIn("email", change.errors)

    def test_bulk_ignore_conflicts_cannot_bypass_shared_namespace(self):
        User.objects.create_user("owner", email="claim@example.invalid")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.bulk_create([User(username="CLAIM@example.invalid")], ignore_conflicts=True)
        self.assertFalse(User.objects.filter(username="CLAIM@example.invalid").exists())

    def test_privacy_safe_preflight(self):
        User.objects.create_user("private-identifier", email="private@example.invalid")
        output = StringIO()
        call_command("check_identity_integrity", stdout=output)
        self.assertIn("Identity preflight passed", output.getvalue())
        self.assertNotIn("private", output.getvalue())


class IdentityMigrationTests(TransactionTestCase):
    def test_legacy_conflicts_block_without_rewriting_accounts(self):
        before = ("core_app", "0014_driver_workspace")
        after = ("core_app", "0015_identity_key")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        old_apps = executor.loader.project_state([before]).apps
        old_user = old_apps.get_model("auth", "User")
        try:
            first = old_user.objects.create(username="Legacy", email="older@example.invalid", password="historical-hash")
            second = old_user.objects.create(username="legacy", email="OLDER@example.invalid", password="other-hash")
            third = old_user.objects.create(username="older@example.invalid")
            old_order = old_apps.get_model("core_app", "Order")
            order = old_order.objects.create(buyer_id=first.pk, status="CREATED")
            output = StringIO()
            with self.assertRaises(CommandError):
                call_command("check_identity_integrity", stdout=output)
            self.assertIn("Conflicting identity keys: 2", output.getvalue())
            self.assertNotIn("older@example", output.getvalue().lower())
            local_output = StringIO()
            with self.assertRaises(CommandError):
                call_command("check_identity_integrity", show_account_ids=True, stdout=local_output)
            self.assertIn(f"account IDs {first.pk}, {second.pk}", local_output.getvalue())
            self.assertNotIn("older@example", local_output.getvalue().lower())
            with self.assertRaisesMessage(RuntimeError, "Identity migration blocked"):
                MigrationExecutor(connection).migrate([after])
            self.assertEqual(old_user.objects.get(pk=first.pk).password, "historical-hash")
            self.assertEqual(old_user.objects.get(pk=second.pk).username, "legacy")
            # Explicit remediation of synthetic fixtures only; no automatic production policy.
            old_user.objects.filter(pk=second.pk).update(username="legacy-resolved", email="")
            old_user.objects.filter(pk=third.pk).update(username="third-resolved")
            MigrationExecutor(connection).migrate([after])
            self.assertEqual(IdentityKey.objects.get(key="legacy").user_id, first.pk)
            self.assertEqual(IdentityKey.objects.get(key="older@example.invalid").user_id, first.pk)
            self.assertEqual(User.objects.get(pk=first.pk).password, "historical-hash")
            self.assertEqual(User.objects.count(), 3)
            self.assertEqual(old_order.objects.get(pk=order.pk).buyer_id, first.pk)
        finally:
            # Restore schema for TransactionTestCase flush even if an assertion failed.
            current = MigrationExecutor(connection)
            if after not in current.loader.applied_migrations:
                old_user.objects.all().delete()
                current.migrate([after])
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


@skipUnless(connection.vendor == "postgresql", "PostgreSQL concurrent uniqueness qualification")
class IdentityConcurrencyTests(TransactionTestCase):
    def test_cross_identifier_concurrent_insert_has_one_winner(self):
        barrier = Barrier(2, timeout=10)

        def create(username, email):
            try:
                with transaction.atomic():
                    barrier.wait()
                    User.objects.create_user(username, email=email)
                return "created"
            except IntegrityError:
                return "conflict"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(create, "actor-a", "shared@example.invalid")
            b = pool.submit(create, "SHARED@example.invalid", "actor-b@example.invalid")
            self.assertCountEqual([a.result(timeout=20), b.result(timeout=20)], ["created", "conflict"])
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(Profile.objects.count(), 1)
        self.assertEqual(IdentityKey.objects.filter(key="shared@example.invalid").count(), 1)


    def test_concurrent_public_registration_handles_database_conflict(self):
        from core_app.account_forms import RegistrationForm
        barrier = Barrier(2, timeout=10)
        original = RegistrationForm.clean

        def synchronized_clean(form):
            result = original(form)
            barrier.wait()
            return result

        def register(username):
            try:
                return Client().post(reverse("register"), registration(username=username)).status_code
            finally:
                connections.close_all()

        with patch.object(RegistrationForm, "clean", synchronized_clean):
            with ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(register, "concurrent-one")
                b = pool.submit(register, "concurrent-two")
                self.assertCountEqual([a.result(timeout=20), b.result(timeout=20)], [302, 200])
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(Profile.objects.count(), 1)
        self.assertEqual(IdentityKey.objects.filter(key="unique@example.invalid").count(), 1)
