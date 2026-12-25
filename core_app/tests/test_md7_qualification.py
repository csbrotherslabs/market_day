"""Nonempty retained evidence, negative cases and concurrent budget acceptance."""
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
from django.core.management import call_command, CommandError
from django.db import connection, connections, close_old_connections, transaction
from django.test import TestCase, SimpleTestCase, TransactionTestCase
from core_app import custody, dispatch_routes, logistics, delivery_tracking
from core_app.mapbox_adapter import reserve_usage
from core_app.geocoding import GeocodingUnavailable
from core_app.models import MapUsageDay, DispatchRouteRevision, GeoLocation
from core_app.order_tracking import set_order_status
from core_app.tests import test_md7_dispatch as d


class RetainedLogisticsTests(TestCase):
    def setUp(self):
        d.DispatchTests.setUp(self)

    def audit(self,name,**kwargs):
        out=StringIO()
        call_command(name,stdout=out,**kwargs)
        self.assertNotIn("Secret address",out.getvalue())
        return out.getvalue()

    def test_nonempty_route_delivery_and_geographic_audit(self):
        run,_=dispatch_routes.create_run(self.ops,**self.args)
        dispatch_routes.replan(self.ops,run.pk,revision=1,key=uuid4(),reason="RECALCULATE")
        job=run.jobs.get();dispatch=job.dispatch
        custody.decide(self.driver,dispatch.pk,version=dispatch.version,accepted=True,key=uuid4())
        rows=custody.expected_rows(self.release)
        custody.handoff(self.qa,dispatch.pk,version=dispatch.version,rows=rows,key=uuid4())
        custody.handoff(self.driver,dispatch.pk,version=dispatch.version,rows=rows,receive=True,key=uuid4())
        self.order.refresh_from_db()
        with transaction.atomic():
            set_order_status(self.order,"OUT_FOR_DELIVERY",action="DRIVER_OUT",actor=self.driver)
        logistics.send_message(self.order.buyer,self.order.pk,role="BUYER",code="READY",key=uuid4(),
                               version=dispatch.version,dispatch_id=dispatch.pk)
        self.assertIn("geographic orders: 1",self.audit("check_geospatial_integrity"))
        self.assertIn("route revisions: 2; communications: 1",self.audit("check_delivery_integrity"))
        # Address edits must not invalidate historical terms.
        GeoLocation.objects.filter(owner=self.order.buyer).update(revision=2,address="Changed address")
        self.assertIn("historical order reference drift: 1",self.audit("check_geospatial_integrity"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.delivery_address,"Secret address")

    def test_bad_scope_counter_guard_and_route_detected(self):
        run,_=dispatch_routes.create_run(self.ops,**self.args)
        # Independently detectable same-version reference drift.
        GeoLocation.objects.filter(owner=self.order.buyer).update(address="Unexpected drift")
        with self.assertRaises(CommandError):
            self.audit("check_geospatial_integrity")
        GeoLocation.objects.filter(owner=self.order.buyer).update(address="Secret address")
        reserve_usage("directions",10)
        MapUsageDay.objects.filter(endpoint="all").update(attempts=7)
        with self.assertRaises(CommandError):
            self.audit("check_geospatial_integrity")
        if connection.vendor=="postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                cursor.execute("ALTER TABLE core_app_dispatchrouterevision DISABLE TRIGGER md7_revision_immutable")
            with self.assertRaises(CommandError):
                self.audit("check_delivery_integrity",require_postgresql=True)
        DispatchRouteRevision.objects.filter(run=run).update(distance_m=999999)
        if connection.vendor=="postgresql":
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE core_app_dispatchrouterevision ENABLE TRIGGER md7_revision_immutable")
        out=StringIO()
        with self.assertRaises(CommandError):
            call_command("check_delivery_integrity",stdout=out)
        self.assertIn("invalid route sequence or distance: 1",out.getvalue())

    def test_required_postgis_fails_closed(self):
        with patch("core_app.management.commands.check_geospatial_integrity.spatial_index",return_value=(False,False)):
            with self.assertRaises(CommandError):
                self.audit("check_geospatial_integrity",require_postgis=True)


class FreshnessTests(SimpleTestCase):
    def test_observation_age_not_only_receive_age(self):
        sample={"received":99,"observed":70000,"accuracy":10,"distance":100,"eta":None,"lat":5.7,"lng":-0.1}
        self.assertEqual(delivery_tracking.projection(sample,now=100)["age_seconds"],30)
        state=delivery_tracking.projection(sample,now=106)
        self.assertEqual(state,{"state":"STALE","age_seconds":36})


class BudgetConcurrencyTests(TransactionTestCase):
    def test_concurrent_shared_budget_never_overshoots(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL locking qualification")
        gate=Barrier(4)
        def attempt(endpoint):
            close_old_connections()
            try:
                gate.wait(timeout=10)
                try:
                    reserve_usage(endpoint,2)
                    return True
                except GeocodingUnavailable:
                    return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(attempt,["directions","geocoding"]*2))
        self.assertEqual(sum(results),2)
        self.assertEqual(MapUsageDay.objects.get(endpoint="all").attempts,2)
        call_command("check_geospatial_integrity",stdout=StringIO(),require_postgresql=True)

    def test_concurrent_dispatch_replay_single_run(self):
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL locking qualification")
        from django.contrib.auth.models import User
        from core_app.models import DispatchRun, DispatchJob
        d.DispatchTests.setUp(self)
        gate=Barrier(2)
        def attempt():
            close_old_connections()
            try:
                actor=User.objects.get(pk=self.ops.pk)
                actor._workspace_context=getattr(self.ops,"_workspace_context",None)
                actor._staff_mfa=getattr(self.ops,"_staff_mfa",None)
                gate.wait(timeout=10)
                run,created=dispatch_routes.create_run(actor,**self.args)
                return run.pk,created
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[future.result(timeout=45) for future in [pool.submit(attempt),pool.submit(attempt)]]
        self.assertEqual(len({pk for pk,_ in results}),1)
        self.assertEqual(sum(created for _,created in results),1)
        self.assertEqual(DispatchRun.objects.count(),1)
        self.assertEqual(DispatchJob.objects.count(),1)
        call_command("check_delivery_integrity",stdout=StringIO(),require_postgresql=True)
