"""Targeted E acceptance on real domain services, with no real notifications."""
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from io import StringIO
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, close_old_connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone

from core_app import custody, logistics, packaging
from core_app.communications import notifications as n, briefings, gateway as g
from core_app.communications.adapters import MockMetaAdapter
from core_app.communications.mock import CommunicationDenied
from core_app.models import (BusinessNotification as Notice, CommunicationOutbox, Market,
    MarketPriceBriefing, MarketBriefingPreference, OfferPriceEvent, Order, RoleGrant, Category, CatalogProduct)
from core_app.ordering import place_order, cancel_locked_order
from core_app.services import set_seller_offer_prices
from core_app.tests.test_md8_gateway import D_CONFIG, make_claim, prepared
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_md6_inspection import fixture
from core_app.tests.test_md6_packaging import approve, exact, seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_foundation import worker
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login

URL = "communication_preferences"


@override_settings(**D_CONFIG)
class NotificationTests(TestCase):
    def setUp(self):
        self.claim = make_claim()
        self.buyer = self.claim.user
        _,self.first,self.second,_ = multi_fixture()
        self.market=self.first.store.market

    def order(self, buyer=None):
        buyer=buyer or self.buyer
        cart,token=quote_order(buyer,[self.first,self.second])
        return place_order(buyer,cart,token,"Secret delivery","Secret landmark","123")

    def project_all(self):
        return sum(n.project(pk) for pk in n.pending_ids(100))

    def test_checkout_captures_exact_buyers_sellers_and_replay(self):
        prepared(self.claim)
        cart,token=quote_order(self.buyer,[self.first,self.second])
        with patch("core_app.ordering.reserve_item",side_effect=ValueError("synthetic rollback")):
            with self.assertRaises(ValueError):
                place_order(self.buyer,cart,token,"Secret delivery","","123")
        self.assertFalse(Notice.objects.exists())
        order,created=place_order(self.buyer,cart,token,"Secret delivery","","123")
        self.assertTrue(created)
        self.assertEqual(set(Notice.objects.values_list("recipient_id","kind")),{
            (self.buyer.pk,"buyer_order"),(self.first.seller.user_id,"seller_order"),
            (self.second.seller.user_id,"seller_order")})
        self.assertFalse(CommunicationOutbox.objects.exists())
        self.assertEqual(place_order(self.buyer,cart,token,"Secret delivery","","123"),(order,False))
        from core_app.tasks import project_mock_business_notice
        notice=Notice.objects.get(recipient=self.buyer)
        project_mock_business_notice(str(notice.pk))
        project_mock_business_notice(str(notice.pk))
        self.assertEqual(self.project_all(),2); self.assertEqual(self.project_all(),0)
        m=CommunicationOutbox.objects.get()
        self.assertEqual(m.claim_id,self.claim.pk)
        self.assertEqual(m.template.code,"order_update")
        g.process(m.pk);m.refresh_from_db()
        self.assertEqual(m.state,"accepted")
        self.assertEqual(order.total,Order.objects.get(pk=order.pk).total)
        out=StringIO(); call_command("check_business_notifications",stdout=out)
        self.assertIn("invalid projections: 0",out.getvalue())

    def test_late_opt_in_is_not_backfill(self):
        self.order(); prepared(self.claim)
        self.project_all()
        self.assertFalse(CommunicationOutbox.objects.exists())
        self.assertEqual(Notice.objects.get(recipient=self.buyer).outcome,"in_app")

    def test_explicit_sms_only_and_no_dual_channel(self):
        prepared(self.claim,channel="sms"); self.order(); self.project_all()
        self.assertEqual(CommunicationOutbox.objects.get().channel,"sms")
        prepared(self.claim,channel="whatsapp")
        order,_=self.order()
        self.project_all()
        notice=Notice.objects.get(source_id=order.lifecycle_events.get().pk,recipient=self.buyer)
        self.assertEqual(CommunicationOutbox.objects.get(event_key=notice.pk).channel,"whatsapp")

    def test_revoke_before_send_and_no_foreign_view(self):
        t,_=prepared(self.claim); self.order(); self.project_all()
        g.record_consent(actor_id=self.buyer.pk,claim_id=self.claim.pk,channel=t.channel,
            purpose=t.purpose,decision="opt_out")
        m=CommunicationOutbox.objects.get();g.process(m.pk);m.refresh_from_db()
        self.assertEqual(m.state,"cancelled")
        other=User.objects.create_user("unrelated")
        self.client.force_login(other)
        response=self.client.get(reverse(URL))
        self.assertContains(response,"No recent updates")
        self.assertNotContains(response,"Your order has an update")
        self.client.force_login(self.buyer)
        response=self.client.get(reverse(URL))
        self.assertContains(response,"Your order has an update")
        self.assertNotContains(response,"Secret delivery")
        self.assertIn("no-store",response["Cache-Control"])

    def test_preferences_post_csrf_and_owner_only(self):
        url=reverse(URL); client=Client(enforce_csrf_checks=True);client.force_login(self.buyer)
        data={"action":"consent","channel":"whatsapp","purpose":"market_briefing","decision":"opt_in"}
        self.assertEqual(client.post(url,data).status_code,403)
        response=client.get(url); self.assertEqual(response.status_code,200)
        data["csrfmiddlewaretoken"]=client.cookies["csrftoken"].value
        self.assertEqual(client.post(url,data).status_code,302)
        self.assertEqual(g._latest(self.claim.pk,"whatsapp","market_briefing").decision,"opt_in")
        self.client.force_login(self.first.seller.user)
        self.assertEqual(self.client.post(url,data).status_code,403)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.post(url,{"action":"market","market":self.market.pk}).status_code,302)
        self.assertEqual(MarketBriefingPreference.objects.get(user=self.buyer).market_id,self.market.pk)
        self.assertEqual(self.client.post(url,{"action":"market","market":""}).status_code,302)
        self.assertIsNone(MarketBriefingPreference.objects.get(user=self.buyer).market_id)

    def test_disabled_and_no_implicit_outbox(self):
        with override_settings(MD8_WEBHOOK_KEY=""):
            self.order()
            self.assertFalse(Notice.objects.exists())
            self.client.force_login(self.buyer)
            self.assertEqual(self.client.get(reverse(URL)).status_code,404)
            with self.assertRaises(CommandError):
                call_command("project_business_notifications",confirm_synthetic=True)
        self.assertFalse(Notice.objects.exists())

    def test_price_sample_and_subscription_recheck(self):
        # Test a fixed Ghana morning, including original price observations and subscription.
        now=timezone.now().replace(hour=8,minute=0,second=0,microsecond=0)+timedelta(days=1)
        cat=Category.objects.create(name="Briefing category")
        catalog=CatalogProduct.objects.create(code="sample-tomato",name="Sample tomato",unit="kg",category=cat,active=True)
        for p in (self.first,self.second):
            p.catalog=catalog;p.category=cat;p.save(update_fields=["catalog","category"])
        prepared(self.claim,code="market_briefing")
        n.choose_market(self.buyer.pk,self.market.pk)
        with patch("django.utils.timezone.now",return_value=now-timedelta(hours=1)):
            set_seller_offer_prices(self.first.seller.user,self.first.pk,"10","8.25",expected_revision=0)
            set_seller_offer_prices(self.second.seller.user,self.second.pk,"12","",expected_revision=0)
        with patch("django.utils.timezone.now",return_value=now):
            b=briefings.generate(self.market.pk)
            self.assertEqual(b.rows,[{"code":"sample-tomato","name":"Sample tomato","unit":"kg",
                "low":"8.25","high":"12.00","offers":2,"sellers":2}])
            self.assertEqual(briefings.generate(self.market.pk).pk,b.pk)
            self.assertEqual(n.fanout_briefing(b.pk),1)
            self.assertEqual(n.fanout_briefing(b.pk),0)
            late=User.objects.create_user("late-subscriber")
            with patch("django.utils.timezone.now",return_value=now+timedelta(seconds=1)):
                n.choose_market(late.pk,self.market.pk)
                self.assertEqual(n.fanout_briefing(b.pk),0)
            self.project_all()
            msg=CommunicationOutbox.objects.get()
            self.assertEqual(msg.template.code,"market_briefing")
            attempt=g.reserve(msg.pk)
            n.choose_market(self.buyer.pk,None)
            with patch.object(MockMetaAdapter,"submit") as adapter:
                g.submit_reserved(attempt)
                adapter.assert_not_called()
            msg.refresh_from_db();self.assertEqual(msg.state,"cancelled")
            self.assertFalse(any(x.kind=="market_briefing" for x in n.visible(self.buyer)))
        self.assertEqual(OfferPriceEvent.objects.count(),2)
        self.assertEqual(Notice.objects.filter(kind="seller_price").count(),2)
        self.assertEqual(MarketPriceBriefing.objects.count(),1)

    def test_no_invented_opening_prices_and_morning_only(self):
        morning=timezone.now().replace(hour=8)
        with patch("django.utils.timezone.now",return_value=morning):
            self.assertIsNone(briefings.generate(self.market.pk))
        with patch("django.utils.timezone.now",return_value=morning.replace(hour=13)):
            with self.assertRaises(CommunicationDenied):
                briefings.generate(self.market.pk)
        self.assertFalse(MarketPriceBriefing.objects.exists())

    @skipUnless(connection.vendor=="postgresql","PostgreSQL retained provenance")
    def test_sql_source_integrity_and_immutable_notice(self):
        order,_=self.order()
        notice=Notice.objects.get(recipient=self.buyer)
        with self.assertRaises(IntegrityError),transaction.atomic():
            Notice.objects.filter(pk=notice.pk).update(recipient_id=self.first.seller.user_id)
        with self.assertRaises(IntegrityError),transaction.atomic():
            Notice.objects.create(recipient=self.first.seller.user,kind="buyer_order",source_id=notice.source_id,
                observed_at=notice.observed_at,expires_at=notice.expires_at)
        with self.assertRaises(IntegrityError),transaction.atomic():
            notice.delete()


@override_settings(**D_CONFIG)
class OperationalNotificationTests(TestCase):
    def test_exact_assignment_and_custody_scope(self):
        order,plan,ops,inspector=fixture(geographic=True)
        collector=order.seller_orders.get().procurement_task.assignments.get().worker
        self.assertEqual(Notice.objects.filter(kind="errand_assignment",recipient=collector).count(),1)
        approve(order,plan,ops,inspector)
        self.assertEqual(Notice.objects.filter(kind="qa_assignment",recipient=inspector).count(),1)
        manifest,_=packaging.draft(inspector,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        seal(inspector,plan,manifest,manifest.packages.get())
        release,_=packaging.release(inspector,plan.pk,revision=1,confirmed=True,key=uuid4())
        self.assertEqual(Notice.objects.filter(kind="package_release",recipient=inspector).count(),1)
        dispatcher=staff("notification-dispatcher",order.market,"ORDER_READ","ORDER_DISPATCH")
        first=driver("notification-driver",order.market,dispatcher)
        second=driver("notification-other",order.market,dispatcher)
        order.refresh_from_db()
        d,_=custody.dispatch(dispatcher,order.pk,driver_id=first.pk,revision=order.lifecycle_revision,key=uuid4())
        self.assertEqual(Notice.objects.filter(kind="driver_dispatch",recipient=first).count(),1)
        self.assertTrue(any(x.kind=="driver_dispatch" for x in n.visible(first)))
        self.assertFalse(n.visible(second))
        custody.decide(first,d.pk,version=d.version,accepted=False,reason="UNAVAILABLE",key=uuid4())
        order.refresh_from_db()
        d2,_=custody.dispatch(dispatcher,order.pk,driver_id=second.pk,revision=order.lifecycle_revision,key=uuid4())
        self.assertFalse(any(x.kind=="driver_dispatch" for x in n.visible(first)))
        self.assertTrue(any(x.kind=="driver_dispatch" for x in n.visible(second)))
        custody.decide(second,d2.pk,version=d2.version,accepted=True,key=uuid4())
        rows=custody.expected_rows(release)
        custody.handoff(inspector,d2.pk,version=d2.version,rows=rows,key=uuid4())
        custody.handoff(second,d2.pk,version=d2.version,rows=rows,receive=True,key=uuid4())
        from core_app.order_tracking import set_order_status
        order.refresh_from_db()
        set_order_status(order,"OUT_FOR_DELIVERY",action="DRIVER_OUT",actor=second)
        key=uuid4()
        msg,_=logistics.send_message(second,order.pk,role="DRIVER",code="ON_WAY",key=key,
            version=d2.version,dispatch_id=d2.pk)
        self.assertEqual(logistics.send_message(second,order.pk,role="DRIVER",code="ON_WAY",key=key,
            version=d2.version,dispatch_id=d2.pk),(msg,False))
        logistics.send_message(order.buyer,order.pk,role="BUYER",code="READY",key=uuid4(),
            version=d2.version,dispatch_id=d2.pk)
        self.assertEqual(Notice.objects.filter(kind="buyer_coordination",recipient=order.buyer).count(),1)
        self.assertEqual(Notice.objects.filter(kind="driver_coordination",recipient=second).count(),1)
        self.assertTrue(any(x.kind=="buyer_coordination" for x in n.visible(order.buyer)))
        self.assertTrue(any(x.kind=="driver_coordination" for x in n.visible(second)))
        for pk in n.pending_ids(100):n.project(pk)
        self.assertFalse(CommunicationOutbox.objects.exists())
        self.assertGreater(Notice.objects.filter(kind="buyer_delivery").count(),0)
        # QA cannot view with no MFA session proof.
        fresh=User.objects.get(pk=inspector.pk)
        self.assertFalse(any(x.kind in ("qa_assignment","package_release") for x in n.visible(fresh)))


@override_settings(**D_CONFIG)
class NotificationMigration(TransactionTestCase):
    def test_empty_upgrade_preserves_accounts_and_retained_downgrade_refused(self):
        from django.db.migrations.executor import MigrationExecutor
        before=("core_app","0042_communication_gateway")
        MigrationExecutor(connection).migrate([before])
        try:
            user=User.objects.create_user("pre-e")
            ex=MigrationExecutor(connection);ex.migrate(ex.loader.graph.leaf_nodes())
            self.assertTrue(User.objects.filter(pk=user.pk).exists())
            market=Market.objects.create(name="Synthetic",city="Accra",region="Accra",country="GH")
            n.choose_market(user.pk,market.pk)
            with self.assertRaisesMessage(RuntimeError,"Retained notification evidence"):
                MigrationExecutor(connection).migrate([before])
        finally:
            ex=MigrationExecutor(connection);ex.migrate(ex.loader.graph.leaf_nodes())


@override_settings(**D_CONFIG)
@skipUnless(connection.vendor=="postgresql","PostgreSQL projection concurrency")
class NotificationConcurrency(TransactionTestCase):
    def test_concurrent_projectors_one_logical_outbox(self):
        claim=make_claim()
        prepared(claim)
        _,product,_,_=multi_fixture()
        cart,token=quote_order(claim.user,[product])
        order,_=place_order(claim.user,cart,token,"Synthetic","","123")
        notice=Notice.objects.get(recipient=claim.user,kind="buyer_order")
        barrier=Barrier(2)
        def run(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return n.project(notice.pk)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(2) as executor:
            self.assertEqual(sorted(executor.map(run,range(2))),[False,True])
        self.assertEqual(CommunicationOutbox.objects.filter(event_key=notice.pk).count(),1)
        self.assertEqual(Notice.objects.get(pk=notice.pk).outcome,"queued")
