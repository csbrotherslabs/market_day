"""Integrated MD8 qualification on synthetic retained evidence; no live transport."""
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from unittest import skipUnless
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.management import call_command, CommandError
from django.db import connection, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from core_app.communications import gateway as g, notifications as n, support, qualification as q
from core_app.communications.budget import reserve_daily_attempt, current_usage
from core_app.communications.config import CommunicationConfig
from core_app.models import BusinessNotification, CommunicationOutbox, SupportCaseEvent, CommunicationConsent
from core_app.tests.test_md8_gateway import prepared, callback
from core_app.tests.test_md8_support_experience import F_CONFIG,fixture
from core_app.tests.test_procurement_spending import staff

@override_settings(**F_CONFIG)
class IntegratedCommunicationReadiness(TestCase):
    def setUp(self):
        self.claim,self.product,self.market,self.order=fixture()

    def test_nonempty_readiness_with_order_support_and_callback(self):
        prepared(self.claim,code="order_update")
        prepared(self.claim,code="support_update")
        case,_=support.open_case(self.claim.user,self.order.pk,"ORDER","Synthetic order question",uuid4())
        reviewer=staff("readiness-support",self.market,"CASE_READ","CASE_DECIDE")
        support.change(reviewer, case.pk,"TAKE",revision=0,key=uuid4())
        support.change(reviewer, case.pk,"RESOLVE",revision=1,key=uuid4(),body="Synthetic resolution")
        for pk in n.pending_ids(100):n.project(pk)
        row=CommunicationOutbox.objects.filter(template__code="support_update").first()
        self.assertIsNotNone(row)
        g.process(row.pk)
        attempt=row.delivery_attempts.get()
        self.assertEqual(callback(self.client,attempt,"delivered").status_code,204)
        self.assertEqual(callback(self.client,attempt,"read").status_code,204)
        self.assertEqual(callback(self.client,attempt,"accepted").status_code,204)
        fields=["state","attempts","updated_at"]
        before=list(CommunicationOutbox.objects.order_by("pk").values_list(*fields))
        out=StringIO()
        call_command("check_communication_integrity",require_postgresql=connection.vendor=="postgresql",
                     require_mock_config=True,stdout=out)
        report=out.getvalue()
        for label in ("phone revision chain","OTP chain","consent chain","delivery projection","support chain/ciphertext","Lumi metadata"):
            self.assertIn(label+" inconsistencies: 0",report)
        if connection.vendor=="postgresql":self.assertIn("18/18",report)
        self.assertNotIn("Synthetic order question",report)
        self.assertNotIn("Synthetic resolution",report)
        self.assertNotIn(str(self.claim.pk),report)
        self.assertEqual(before,list(CommunicationOutbox.objects.order_by("pk").values_list(*fields)))

    def test_integrated_fails_closed_if_mock_config_absent(self):
        with self.settings(MD8_SUPPORT_KEY=""):
            with self.assertRaisesMessage(CommandError,"explicit mock configuration"):
                call_command("check_communication_integrity",require_mock_config=True,stdout=StringIO())

    def test_default_disabled_routes(self):
        with self.settings(MD8_COMMUNICATION=CommunicationConfig("test","disabled")):
            self.client.force_login(self.claim.user)
            for url,args in (("phone_login",[]),("communication_preferences",[]),("support_center",[]),
                             ("mock_communication_webhook",["mock_meta"]),("mock_lumi_inbound",[])):
                response=(self.client.post(reverse(url,args=args)) if url.startswith("mock_")
                          else self.client.get(reverse(url,args=args)))
                self.assertEqual(response.status_code,404,url)

    @skipUnless(connection.vendor=="postgresql","Exact PostgreSQL guard contracts")
    def test_reconciliation_detects_disabled_guard_and_tampered_retained_evidence(self):
        case,_=support.open_case(self.claim.user,self.order.pk,"ORDER","Synthetic private detail",uuid4())
        # Simulate a privileged database bypass in a savepoint, never in real data.
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                cursor.execute("ALTER TABLE core_app_supportcaseevent DISABLE TRIGGER md8_support_event_guard")
            SupportCaseEvent.objects.filter(case=case).update(ciphertext="invalid")
            self.assertEqual(q.support_errors(),1)
            with self.assertRaisesMessage(CommandError,"MD8 PostgreSQL guard contract"):
                call_command("check_communication_integrity",stdout=StringIO())
            transaction.set_rollback(True)
        self.assertEqual(q.support_errors(),0)
        self.assertEqual(q.enabled_guards() & q.GUARDS,q.GUARDS)

    @skipUnless(connection.vendor=="postgresql","PostgreSQL retained consent contract")
    def test_consent_revision_gap_detected_even_if_insert_constraint_allows(self):
        _,consent=prepared(self.claim)
        # A historical row inserted outside the service can be structurally valid
        # but leave a gap. The release check must detect and surface it.
        CommunicationConsent.objects.create(claim=self.claim,channel=consent.channel,purpose=consent.purpose,
            decision="opt_out",revision=3,policy_version=consent.policy_version)
        self.assertEqual(q.consent_errors(),1)
        with self.assertRaisesMessage(CommandError,"consent chain"):
            call_command("check_communication_integrity",stdout=StringIO())


@override_settings(**F_CONFIG)
@skipUnless(connection.vendor=="postgresql","PostgreSQL concurrency")
class CommunicationCrossBoundaryConcurrency(TransactionTestCase):
    def test_shared_cap_concurrent_reservations(self):
        # All OTP and gateway workers share the same DB counter; no paid sends.
        with self.settings(MD8_COMMUNICATION=CommunicationConfig("test","mock",3,80)):
            barrier=Barrier(8)
            def reserve(_):
                close_old_connections()
                try:
                    barrier.wait(timeout=15)
                    return reserve_daily_attempt()
                finally:close_old_connections()
            with ThreadPoolExecutor(8) as pool:results=list(pool.map(reserve,range(8)))
            self.assertEqual(sum(results),3)
            self.assertEqual(current_usage()[1:],(3,3,True))

    def test_competing_support_assignment_single_winner(self):
        claim,_,market,order=fixture()
        case,_=support.open_case(claim.user,order.pk,"ORDER","Synthetic concern",uuid4())
        reviewers=[staff("concurrent-support-"+str(i),market,"CASE_READ","CASE_DECIDE") for i in range(2)]
        barrier=Barrier(2)
        def take(user):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                try:return support.change(user,case.pk,"TAKE",revision=0,key=uuid4())[1]
                except ValidationError:return False
            finally:close_old_connections()
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(take,reviewers))
        self.assertEqual(sorted(results),[False,True])
        case.refresh_from_db()
        self.assertEqual((case.revision,case.status,case.events.count()),(1,"IN_REVIEW",2))
        self.assertEqual(BusinessNotification.objects.filter(kind="support_update").count(),1)
        self.assertEqual(q.support_errors(),0)


@override_settings(**F_CONFIG)
class ExperienceMigrationAcceptance(TransactionTestCase):
    def test_empty_upgrade_and_retained_experience_downgrade_refusal(self):
        from django.contrib.auth.models import User
        from django.db.migrations.executor import MigrationExecutor
        from core_app.communications.languages import choose
        previous=("core_app","0043_business_notifications")
        MigrationExecutor(connection).migrate([previous])
        try:
            old=User.objects.create_user("pre-experience-upgrade")
            executor=MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            self.assertTrue(User.objects.filter(pk=old.pk).exists())
            choose(old.pk,"tw",False)
            with self.assertRaisesMessage(RuntimeError,"Retained communication experience evidence prevents downgrade"):
                MigrationExecutor(connection).migrate([previous])
        finally:
            executor=MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
