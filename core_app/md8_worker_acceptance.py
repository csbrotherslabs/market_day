"""Explicit loopback Redis/Celery integration test, using a disposable test DB."""
import os
import subprocess
import sys
import tempfile
import time
from unittest import skipUnless
from urllib.parse import urlsplit
from uuid import uuid4

from celery import Celery
from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase, override_settings
from core_app.communications import support
from core_app.models import BusinessNotification, CommunicationOutbox
from core_app.tests.test_md8_gateway import prepared
from core_app.tests.test_md8_support_experience import F_CONFIG,fixture
from core_app.tests.test_procurement_spending import staff


@skipUnless(os.environ.get("MD8_WORKER_ACCEPTANCE")=="1","Explicit isolated loopback Redis acceptance required")
@override_settings(**F_CONFIG)
class CommunicationWorkerAcceptance(TransactionTestCase):
    def test_broker_worker_projects_and_dispatches_only_once(self):
        broker=settings.CELERY_BROKER_URL
        endpoint=urlsplit(broker)
        self.assertEqual(settings.DJANGO_ENV,"test")
        self.assertEqual(connection.vendor,"postgresql")
        self.assertTrue(str(connection.settings_dict["NAME"]).startswith("test_"))
        self.assertEqual(endpoint.scheme,"redis")
        self.assertIn(endpoint.hostname,("localhost","127.0.0.1","::1"))
        self.assertFalse(endpoint.query or endpoint.fragment)
        claim,_,market,order=fixture()
        prepared(claim,code="support_update")
        case,_=support.open_case(claim.user,order.pk,"ORDER","Synthetic question",uuid4())
        reviewer=staff("worker-acceptance-reviewer",market,"CASE_READ","CASE_DECIDE")
        support.change(reviewer,case.pk,"TAKE",revision=0,key=uuid4())
        notice=BusinessNotification.objects.get(kind="support_update")
        queue="md8-qualification-"+uuid4().hex
        db=connection.settings_dict
        env=dict(os.environ,MD11_LUMI_MODE="mock",MD11_LUMI_STOP="0",DJANGO_ENV="test",DJANGO_DEBUG="0",DJANGO_SECRET_KEY=settings.SECRET_KEY,
            DB_ENGINE="postgresql",POSTGRES_DB=str(db["NAME"]),POSTGRES_USER=str(db["USER"]),
            POSTGRES_PASSWORD=str(db["PASSWORD"]),POSTGRES_HOST=str(db["HOST"]),POSTGRES_PORT=str(db["PORT"]),
            MD8_COMMUNICATION_MODE="mock",MD8_DAILY_ATTEMPT_LIMIT=str(settings.MD8_COMMUNICATION.daily_attempt_limit),
            MD8_PHONE_INDEX_KEY=settings.MD8_PHONE_INDEX_KEY,MD8_PHONE_ENCRYPTION_KEY=settings.MD8_PHONE_ENCRYPTION_KEY,
            MD8_OTP_KEY=settings.MD8_OTP_KEY,MD8_WEBHOOK_KEY=settings.MD8_WEBHOOK_KEY,MD8_SUPPORT_KEY=settings.MD8_SUPPORT_KEY,
            CELERY_BROKER_URL=broker,CELERY_RESULT_BACKEND=broker)
        app=Celery("md8_qualification",broker=broker,backend=broker)
        def until(predicate):
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                if predicate():return
                self.assertIsNone(worker.poll(),"Mock worker stopped before observing the expected state")
                time.sleep(.15)
            self.fail("Timed out waiting for synthetic worker evidence")
        with tempfile.TemporaryFile() as log:
            worker=subprocess.Popen([sys.executable,"-m","celery","-A","marketflow_project","worker",
                "--pool=solo","--concurrency=1","--loglevel=WARNING","--without-gossip","--without-mingle",
                "--without-heartbeat","-Q",queue,"-n",queue+"@localhost"],env=env,stdout=log,stderr=log)
            try:
                for _ in range(2):
                    app.send_task("core_app.tasks.project_mock_business_notice",args=[str(notice.pk)],queue=queue,ignore_result=True)
                until(lambda:CommunicationOutbox.objects.filter(event_key=notice.pk,state="queued").count()==1)
                message=CommunicationOutbox.objects.get(event_key=notice.pk)
                for _ in range(2):
                    app.send_task("core_app.tasks.process_communication_outbox",args=[str(message.pk)],queue=queue,ignore_result=True)
                until(lambda:CommunicationOutbox.objects.filter(pk=message.pk,state="accepted").exists())
                # A third queued idempotent invocation cannot create another attempt.
                app.send_task("core_app.tasks.process_communication_outbox",args=[str(message.pk)],queue=queue,ignore_result=True)
                marker=app.send_task("celery.accumulate",args=[10,20,30],queue=queue)
                try:self.assertEqual(marker.get(timeout=20),[10,20,30])
                finally:marker.forget()
                message.refresh_from_db()
                self.assertEqual((message.attempts,message.delivery_attempts.count()),(1,1))
                self.assertEqual(CommunicationOutbox.objects.filter(event_key=notice.pk).count(),1)
                self.assertEqual(message.state,"accepted")
                # Queue the same private request twice, then wait for the solo worker barrier.
                from core_app.lumi.conversations import accept
                from core_app.models import LumiExecution
                with override_settings(MD11_LUMI_MODE="mock", MD11_LUMI_STOP=False):
                    request, created = accept(claim.user, {"key":str(uuid4()),"topic":"guide","channel":"pwa"})
                self.assertTrue(created)
                for _ in range(2):
                    app.send_task("core_app.lumi.jobs.execute", args=[str(request.pk)], queue=queue, ignore_result=True)
                barrier = app.send_task("celery.accumulate", args=[1], queue=queue)
                try:
                    self.assertEqual(barrier.get(timeout=20), [1])
                finally:
                    barrier.forget()
                self.assertEqual(LumiExecution.objects.get(request=request).result,"guide")
                self.verify_task_recovery(claim.user, app, queue)
            finally:
                worker.terminate()
                try:worker.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    worker.kill();worker.wait(timeout=5)
                # Delete only the unique synthetic queue, never flush shared Redis.
                with app.connection_for_write() as conn:
                    conn.default_channel.queue_delete(queue)
                app.close()

    def verify_task_recovery(self, actor, app, queue):
        """Two recovery passes must expire each overdue draft exactly once."""
        from datetime import timedelta
        from django.utils import timezone
        from core_app.lumi import execution
        from core_app.management.commands.check_lumi_tasks import inspect

        now = timezone.now()
        for _ in range(5):
            event = execution.Event(actor=actor, task=uuid4(), conversation=uuid4(),
                action="pwa.SHOPPING_LIST", sequence=0, version=execution._hash(["fixture"]),
                payload_hash=execution._hash(["read","SHOPPING_LIST"]),
                expires_at=now-timedelta(seconds=1))
            execution._append(event, "proposed")
            execution._append(event, "drafted")
        started = time.monotonic()
        for _ in range(2):
            app.send_task("core_app.lumi.execution.expire_tasks", queue=queue, ignore_result=True)
        barrier = app.send_task("celery.accumulate", args=[1], queue=queue)
        try:
            self.assertEqual(barrier.get(timeout=30), [1])
        finally:
            barrier.forget()
        elapsed = time.monotonic()-started
        self.assertEqual(execution.Event.objects.filter(state="expired").count(),5)
        self.assertEqual(inspect(),(5,15,0,0))
        print(f"MD12 recovery 5 drafts, two passes and barrier in {elapsed:.3f}s")
