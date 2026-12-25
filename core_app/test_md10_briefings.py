from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core_app import test_md10_references as d
from core_app.communications import gateway, notifications as inbox, phone_identity, otp
from core_app.communications.config import CommunicationConfig
from core_app.intelligence.collection import ACCRA
from core_app.intelligence.jobs import morning_tick
from core_app.intelligence.notifications import (
    watch,
    fanout,
    run_page,
    digest_lines,
    seller_insights,
)
from core_app.intelligence.publication import decide
from core_app.models import (
    PhoneIdentity,
    BusinessNotification,
    CommunicationOutbox,
    MorningDigest,
    MorningEdition,
    PriceWatch,
    OperationalCapability,
    RoleGrant,
    Product,
    SellerStore,
    BriefingPage,
)

MOCK_SETTINGS = dict(
    DJANGO_ENV="test",
    DEBUG=False,
    STAFF_MFA_KEY="",
    MD10_MOCK_BRIEFINGS=True,
    MD8_COMMUNICATION=CommunicationConfig("test", "mock", 50),
    MD8_OTP_KEY=Fernet.generate_key().decode(),
    MD8_PHONE_INDEX_KEY=Fernet.generate_key().decode(),
    MD8_PHONE_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    MD8_WEBHOOK_KEY=Fernet.generate_key().decode(),
    MD8_SUPPORT_KEY="",
)


class EditionMixin:
    staff = d.ReferenceTests.staff
    seller_for = d.ReferenceTests.seller_for
    allocate = d.ReferenceTests.allocate
    send = d.ReferenceTests.send
    another = d.ReferenceTests.another
    decide = d.ReferenceTests.decide
    seed = d.ReferenceTests.seed
    create = d.ReferenceTests.create
    approve = d.ReferenceTests.approve
    login = d.ReferenceTests.login

    def setUp(self):
        self.now = timezone.now().astimezone(ACCRA).replace(
            hour=6, minute=30, second=0, microsecond=0
        ) + timedelta(days=1)
        self.clock_patch = patch(
            "django.utils.timezone.now", side_effect=lambda: self.now
        )
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)
        d.ReferenceTests.setUp(self)
        self.buyer = User.objects.create_user(username="test-watch")
        self.opt_in(self.buyer)
        self.seed()
        self.snap = self.create()
        self.approve(self.snap)
        self.now += timedelta(minutes=1)

    def opt_in(self, user):
        inbox.choose_market(user.pk, self.mid)
        watch(user, self.mid, self.catalog.pk)

    def issue(self):
        edition = fanout(self.publisher, self.mid)
        run_page(edition)
        return BusinessNotification.objects.get(
            kind="price_digest", recipient=self.buyer
        )

    def channel(self, channel="whatsapp"):
        password = Fernet.generate_key().decode()
        self.buyer.set_password(password)
        self.buyer.save()
        session = "synthetic-session"
        pk = phone_identity.stage(
            session_id=session,
            user_id=self.buyer.pk,
            phone="0200000000",
            password=password,
            purpose="LINK",
        )
        kwargs = dict(request_id=pk, session_id=session, user_id=self.buyer.pk)
        with patch.object(otp, "mock_submit", wraps=otp.mock_submit) as submit:
            self.assertTrue(otp.issue(**kwargs))
            self.assertIsNotNone(otp.verify(code=submit.call_args.args[1], **kwargs))
        self.claim = PhoneIdentity.objects.get(user=self.buyer)
        self.template = gateway.publish_template(
            code="market_briefing", version=1, channel=channel
        )
        gateway.record_consent(
            actor_id=self.buyer.pk,
            claim_id=self.claim.pk,
            channel=channel,
            purpose="market_briefing",
            decision="opt_in",
        )
        self.now += timedelta(seconds=1)

    def session_for(self, user, role):
        self.client.force_login(user)
        session = self.client.session
        session["md2_auth_generation"] = user.profile.session_generation
        session["md2_workspace_role"] = role
        session.save()


@override_settings(**MOCK_SETTINGS)
class EditionFixture(EditionMixin, TestCase):
    pass


class Briefings(EditionFixture):
    def test_inbox_and_dedupe(self):
        notice = self.issue()
        self.assertEqual(
            fanout(self.publisher, self.mid), MorningEdition.objects.get().pk
        )
        morning_tick.run()
        self.assertTrue(inbox.project(notice.pk))
        self.assertFalse(inbox.project(notice.pk))
        self.assertEqual(len(inbox.visible(self.buyer)), 1)
        self.assertEqual(
            digest_lines(notice, self.buyer)[0]["point"].ghs, Decimal("11.40")
        )
        self.assertEqual(digest_lines(notice, self.admin), [])
        self.assertFalse(CommunicationOutbox.objects.exists())
        self.assertEqual(MorningDigest.objects.count(), 1)

    def test_whatsapp(self):
        self.channel()
        notice = self.issue()
        self.assertTrue(inbox.project(notice.pk))
        msg = CommunicationOutbox.objects.get()
        self.assertEqual(msg.channel, "whatsapp")
        gateway.process(msg.pk)
        msg.refresh_from_db()
        self.assertEqual(msg.state, "accepted")
        self.assertEqual(msg.attempts, 1)

    def test_withdraw_before_submit(self):
        self.channel()
        notice = self.issue()
        inbox.project(notice.pk)
        msg = CommunicationOutbox.objects.get()
        attempt = gateway.reserve(msg.pk)
        self.assertIsNotNone(attempt)
        decide(self.publisher, self.mid, self.snap, "withdraw")
        gateway.submit_reserved(attempt)
        msg.refresh_from_db()
        self.assertEqual(msg.state, "cancelled")
        self.assertEqual(inbox.visible(self.buyer), [])

    def test_sms_only(self):
        self.channel("sms")
        inbox.project(self.issue().pk)
        self.assertFalse(CommunicationOutbox.objects.exists())

    def test_paused(self):
        self.channel()
        gateway.pause_template(self.template.pk)
        inbox.project(self.issue().pk)
        self.assertFalse(CommunicationOutbox.objects.exists())

    def test_opt_out(self):
        self.channel()
        notice = self.issue()
        inbox.project(notice.pk)
        msg = CommunicationOutbox.objects.get()
        gateway.record_consent(
            actor_id=self.buyer.pk,
            claim_id=self.claim.pk,
            channel="whatsapp",
            purpose="market_briefing",
            decision="opt_out",
        )
        gateway.process(msg.pk)
        msg.refresh_from_db()
        self.assertEqual(msg.state, "cancelled")

    def test_watch_revoked(self):
        notice = self.issue()
        self.now += timedelta(minutes=1)
        watch(self.buyer, self.mid, self.catalog.pk, active=False)
        self.assertFalse(inbox.source_allowed(notice, self.buyer))
        watch(self.buyer, self.mid, self.catalog.pk)
        self.assertFalse(inbox.source_allowed(notice, self.buyer))

    def test_time_window(self):
        pk = fanout(self.publisher, self.mid, hour=8)
        self.assertFalse(run_page(pk))
        self.assertFalse(MorningDigest.objects.exists())
        self.now = self.now.replace(hour=8)
        morning_tick.run()
        self.assertEqual(MorningDigest.objects.count(), 1)
        self.now = self.now.replace(hour=12)
        self.assertFalse(run_page(pk))
        self.assertTrue(inbox.visible(self.buyer))
        self.now += timedelta(days=1)
        self.assertFalse(inbox.visible(self.buyer))

    def test_missing_history(self):
        watch(self.buyer, self.mid, self.catalog.pk, alerts_only=True)
        run_page(fanout(self.publisher, self.mid))
        self.assertFalse(MorningDigest.objects.exists())

    def test_permissions(self):
        with self.assertRaises(PermissionDenied):
            fanout(self.admin, self.mid)
        with self.assertRaises(PermissionDenied):
            watch(self.collector, self.mid, self.catalog.pk)
        with self.settings(MD10_MOCK_BRIEFINGS="1"), self.assertRaises(
            PermissionDenied
        ):
            fanout(self.publisher, self.mid)
        with self.settings(DJANGO_ENV="production"), self.assertRaises(
            PermissionDenied
        ):
            fanout(self.publisher, self.mid)

    def test_immutable(self):
        self.issue()
        with self.assertRaises(DatabaseError), transaction.atomic():
            MorningDigest.objects.all().delete()

    def test_alert_movement(self):
        watch(self.buyer, self.mid, self.catalog.pk, threshold=10, alerts_only=True)
        self.now += timedelta(days=1)
        self.clock = self.now
        for pk in self.groups:
            self.seller = type(self.seller).objects.get(pk=pk)
            self.task = self.allocate()
            self.decide(self.send(total="6.27").observation)
        self.approve(self.create())
        self.now += timedelta(minutes=1)
        line = digest_lines(self.issue(), self.buyer)[0]
        self.assertEqual(line["change"], Decimal("10.00"))
        self.assertTrue(line["alert"])

    def test_cancelled_market(self):
        notice = self.issue()
        inbox.choose_market(self.buyer.pk, None)
        self.assertFalse(inbox.source_allowed(notice, self.buyer))
        inbox.project(notice.pk)
        notice.refresh_from_db()
        self.assertEqual(notice.outcome, "suppressed")

    def test_paging_and_recovery(self):
        for i in range(10):
            self.opt_in(User.objects.create(username=f"watch{i}"))
        pk = fanout(self.publisher, self.mid)
        with patch.object(inbox, "_capture", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                run_page(pk)
        self.assertFalse(MorningDigest.objects.exists())
        self.assertFalse(BriefingPage.objects.exists())
        self.assertTrue(run_page(pk))
        self.assertEqual(MorningDigest.objects.count(), 10)
        self.assertFalse(run_page(pk))
        self.assertFalse(run_page(pk))
        self.assertEqual(
            BusinessNotification.objects.filter(kind="price_digest").count(), 11
        )

    def test_publisher_revoked(self):
        pk = fanout(self.publisher, self.mid)
        RoleGrant.objects.filter(user=self.publisher, role="ADMIN_STAFF").update(
            status="SUSPENDED"
        )
        self.assertFalse(run_page(pk))
        self.assertFalse(MorningDigest.objects.exists())

    def test_pre_event_consent(self):
        notice = self.issue()
        self.now += timedelta(seconds=3)
        self.channel()
        inbox.project(notice.pk)
        self.assertFalse(CommunicationOutbox.objects.exists())

    def test_noon_cutoff(self):
        self.channel()
        notice = self.issue()
        inbox.project(notice.pk)
        msg = CommunicationOutbox.objects.get()
        self.now = self.now.replace(hour=12)
        gateway.process(msg.pk)
        msg.refresh_from_db()
        self.assertEqual(msg.state, "cancelled")

    def test_budget(self):
        self.channel()
        inbox.project(self.issue().pk)
        msg = CommunicationOutbox.objects.get()
        with self.settings(MD8_COMMUNICATION=CommunicationConfig("test", "mock", 1)):
            gateway.process(msg.pk)
        msg.refresh_from_db()
        self.assertEqual(msg.attempts, 0)

    def test_seller(self):
        user = self.seller.user
        RoleGrant.objects.create(
            user=user, role="SELLER", scope="OWNED", source="APPROVED"
        )
        store = SellerStore.objects.create(
            seller=self.seller, market=self.market, name="Test"
        )
        product = Product.objects.create(
            store=store,
            seller=self.seller,
            category=self.catalog.category,
            catalog=self.catalog,
            price=10,
            unit="kg",
            available_qty=2,
            name="Test",
        )
        self.issue()
        self.assertEqual(len(seller_insights(user)), 1)
        self.assertEqual(seller_insights(self.buyer), [])
        self.session_for(user, "SELLER")
        self.assertContains(self.client.get(reverse("price_watches")), "GHS 11.40")
        product.refresh_from_db()
        self.assertEqual(product.price, 10)
        self.assertFalse(
            BusinessNotification.objects.filter(
                recipient=user, kind="price_digest"
            ).exists()
        )

    def test_inbox_flow(self):
        self.session_for(self.buyer, "BUYER")
        watches = reverse("price_watches")
        self.assertContains(self.client.get(watches), "Watching")
        notice = self.issue()
        inbox.project(notice.pk)
        url = reverse("communication_preferences")
        page = self.client.get(url)
        self.assertContains(page, "GHS 11.40")
        self.assertIn("no-store", page["Cache-Control"])
        self.assertEqual(
            self.client.post(url, {"action": "read", "notice": notice.pk}).status_code,
            302,
        )
        self.assertNotContains(self.client.get(url, {"filter": "unread"}), "GHS 11.40")
        self.assertEqual(
            self.client.post(
                watches,
                {"action": "stop", "market": self.mid, "product": self.catalog.pk},
            ).status_code,
            302,
        )
        self.assertNotContains(self.client.get(url), "GHS 11.40")

    def test_schedule_view(self):
        self.login(self.publisher)
        url = reverse("price_schedule", args=[self.mid])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(
            self.client.post(url, {"hour": "7", "confirmed": "yes"}).status_code, 302
        )
        self.assertEqual(MorningEdition.objects.get().scheduled_at.hour, 7)

    def test_watch_range(self):
        for threshold in (0, 101, True):
            with self.assertRaises(ValueError):
                watch(self.buyer, self.mid, self.catalog.pk, threshold=threshold)
