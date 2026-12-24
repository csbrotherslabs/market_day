from uuid import uuid4
from unittest.mock import Mock
from django.test import TestCase,SimpleTestCase
from django.core.exceptions import ValidationError,PermissionDenied
from django.urls import reverse
from django.db import connection, IntegrityError, transaction
from core_app import custody, packaging, dispatch_capacity as capacity, dispatch_routes as routes
from core_app.geo import Coordinate
from core_app.geocoding import GeocodingUnavailable
from core_app.route_provider import MapboxRouteAdapter, synthetic_preview
from core_app.models import GeoLocation,DispatchRun,DispatchRouteRevision,StockMovement
from core_app.tests.test_md6_inspection import fixture
from core_app.tests.test_md6_packaging import approve,exact,seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login


class DispatchTests(TestCase):
    def setUp(self):
        self.order,plan,ops,qa=fixture(geographic=True)
        approve(self.order,plan,ops,qa)
        manifest,_=packaging.draft(qa,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        seal(qa,plan,manifest,manifest.packages.get())
        self.release,_=packaging.release(qa,plan.pk,revision=1,confirmed=True,key=uuid4())
        self.qa=qa;self.qa_ops=ops
        self.ops=staff("dispatch-d-ops",self.order.market,"ORDER_READ","ORDER_DISPATCH")
        self.driver=driver("dispatch-d-driver",self.order.market,self.ops)
        self.other=driver("dispatch-d-other",self.order.market,self.ops)
        from django.utils import timezone
        self.pickup=GeoLocation.objects.create(kind="QA",market=self.order.market,country_id="GH",
            label="Test QA site",latitude="5.71",longitude="-0.1",source="PIN",confirmed_at=timezone.now())
        capacity.configure(self.driver,max_orders=2,max_packages=4,revision=0,available=True)
        self.order.refresh_from_db()
        self.args=dict(market_id=self.order.market_id,driver_id=self.driver.pk,pickup_id=self.pickup.pk,
            pickup_revision=1,orders={self.order.pk:self.order.lifecycle_revision},key=uuid4(),confirmed=True)

    def test_create_replay_custody_and_replan(self):
        total=self.order.total;stock=StockMovement.objects.count()
        run,created=routes.create_run(self.ops,**self.args)
        self.assertTrue(created)
        self.assertEqual(routes.create_run(self.ops,**self.args),(run,False))
        job=run.jobs.get();d=job.dispatch
        self.assertEqual(d.release_id,self.release.pk)
        self.assertEqual(run.routes.get().job_sequence,[job.pk])
        self.assertEqual(capacity.load(self.driver.pk),(1,1,True))
        self.assertEqual(routes.recommendations(self.ops,self.order.market_id)[0][0].driver_id,self.driver.pk)
        key=uuid4();row,_=routes.replan(self.ops,run.pk,revision=1,key=key,reason="RECALCULATE")
        self.assertEqual(routes.replan(self.ops,run.pk,revision=1,key=key,reason="RECALCULATE"),(row,False))
        with self.assertRaises(ValidationError):routes.replan(self.ops,run.pk,revision=1,key=uuid4(),reason="RECALCULATE")
        custody.decide(self.driver,d.pk,version=d.version,accepted=True,key=uuid4())
        with self.assertRaises(ValidationError):custody.handoff(self.driver,d.pk,version=d.version,rows=custody.expected_rows(self.release),key=uuid4(),receive=True)
        custody.handoff(self.qa,d.pk,version=d.version,rows=custody.expected_rows(self.release),key=uuid4())
        with self.assertRaises(ValidationError):routes.replan(self.ops,run.pk,revision=2,key=uuid4(),reason="RECALCULATE")
        self.order.refresh_from_db();self.assertEqual(self.order.total,total);self.assertEqual(StockMovement.objects.count(),stock)
        if connection.vendor=="postgresql":
            with self.assertRaises(IntegrityError),transaction.atomic():DispatchRouteRevision.objects.filter(pk=row.pk).update(distance_m=0)

    def test_no_capacity_scope_and_driver_private_view(self):
        with self.assertRaises(ValidationError):routes.create_run(self.ops,**(self.args|{"driver_id":self.other.pk}))
        with self.assertRaises(PermissionDenied):routes.create_run(self.other,**self.args)
        self.assertFalse(DispatchRun.objects.exists())
        run,_=routes.create_run(self.ops,**self.args)
        login(self.client,self.other);self.assertEqual(self.client.get(reverse("driver_dispatch_run",args=[run.pk])).status_code,403)
        login(self.client,self.driver);r=self.client.get(reverse("driver_dispatch_run",args=[run.pk]))
        self.assertEqual(r.status_code,200);self.assertNotContains(r,"Secret address");self.assertIn("no-store",r["Cache-Control"])
        login(self.client,self.ops);self.assertEqual(self.client.get(reverse("dispatch_run",args=[run.pk])).status_code,200)

    def test_two_order_atomic_group_and_recovery(self):
        from django.contrib.auth.models import User
        from core_app.models import ProcurementTask
        from core_app.ordering import cart_lines,prepare_quote,place_order
        from core_app.quotations import quote_token
        from core_app.tests.test_procurement_foundation import ready,run as command
        from core_app.tests.test_procurement_handoff import verified,values
        from core_app import procurement_handoff as handoff
        first=self.order
        buyer=first.buyer;product=first.items.first().product
        cart={str(product.pk):"0.75"};items,_,_,total=cart_lines(cart)
        loc=GeoLocation.objects.get(pk=first.destination_snapshot["location_id"])
        token=quote_token(prepare_quote(buyer,items,total,destination_id=loc.pk))
        second,_=place_order(buyer,cart,token,"Secret address","","123",procurement_version=1,fulfillment_version=1,destination_id=loc.pk)
        # Reuse the independently approved personnel for a second full workflow.
        # Test fixtures attach a satisfied MFA context to staff; use fresh fixture helpers for each role.
        from core_app.tests.test_procurement_foundation import worker,dispatcher
        collector=worker("dispatch-d-collector2",second.market)
        dispatcher2=dispatcher("dispatch-d-proc2",second.market)
        authorizer=staff("dispatch-d-spend2",second.market,"PROCUREMENT_AUTHORIZE")
        reviewer=staff("dispatch-d-verify2",second.market,"PROCUREMENT_VERIFY")
        receiver=staff("dispatch-d-receiver2",second.market,handoff.RECEIVE)
        ready(second,product.seller);task=ProcurementTask.objects.get(seller_order__order=second)
        command(dispatcher2,task,"ASSIGN",worker_id=collector.pk);command(collector,task,"ACCEPT");task.refresh_from_db()
        verified(collector,task,authorizer,reviewer,color="blue")
        handoff.submit(collector,task.pk,values=values(task),key=uuid4());handoff.accept(receiver,task.pk,values=values(task),key=uuid4())
        second.refresh_from_db();plan=second.inspection_plan
        approve(second,plan,self.qa_ops,self.qa)
        manifest,_=packaging.draft(self.qa,plan.pk,revision=0,packages=exact(plan),key=uuid4())
        seal(self.qa,plan,manifest,manifest.packages.get(),code="SEAL-002")
        packaging.release(self.qa,plan.pk,revision=1,confirmed=True,key=uuid4());second.refresh_from_db()
        args=self.args|{"orders":{first.pk:first.lifecycle_revision,second.pk:second.lifecycle_revision}}
        capacity.configure(self.driver,max_orders=1,max_packages=4,revision=1,available=True)
        with self.assertRaises(ValidationError):routes.create_run(self.ops,**args)
        self.assertFalse(DispatchRun.objects.exists());first.refresh_from_db()
        self.assertEqual(first.status,"DRIVER_PENDING_ASSIGNMENT")
        capacity.configure(self.driver,max_orders=2,max_packages=4,revision=2,available=True)
        group,_=routes.create_run(self.ops,**args)
        self.assertEqual(group.jobs.count(),2)
        self.assertEqual(capacity.load(self.driver.pk),(2,2,True))
        job=group.jobs.order_by("pk").first()
        custody.decide(self.driver,job.dispatch_id,version=job.dispatch.version,accepted=False,reason="UNAVAILABLE",key=uuid4())
        row,_=routes.replan(self.ops,group.pk,revision=1,key=uuid4(),reason="RECOVERY")
        self.assertEqual(len(row.job_sequence),1);self.assertNotIn(job.pk,row.job_sequence)

    def test_decline_capacity_released_and_no_empty_recovery(self):
        run,_=routes.create_run(self.ops,**self.args);d=run.jobs.get().dispatch
        custody.decide(self.driver,d.pk,version=d.version,accepted=False,reason="UNAVAILABLE",key=uuid4())
        self.assertEqual(capacity.load(self.driver.pk),(0,0,True))
        self.assertEqual(routes.job_state(run.jobs.get()),"DECLINED")
        with self.assertRaises(ValidationError):routes.replan(self.ops,run.pk,revision=1,key=uuid4(),reason="RECOVERY")


class RouteContractTests(SimpleTestCase):
    def test_deterministic_local_sequence(self):
        origin=Coordinate(5,-1);points={1:Coordinate(5.01,-1),2:Coordinate(5.04,-1),3:Coordinate(5.02,-1)}
        seq,distance=routes._sequence(origin,points)
        self.assertEqual(seq,[1,3,2]);self.assertGreater(distance,0)

    def test_mock_matrix_optimization_directions(self):
        points=(Coordinate(5,-1),Coordinate(5.01,-1),Coordinate(5.02,-1))
        transport=Mock(side_effect=[{"code":"Ok","durations":[[0,1,3],[2,0,1],[3,1,0]],"distances":[[0,10,30],[20,0,10],[30,10,0]]},
            {"code":"Ok","trips":[{"distance":20,"duration":2}],"waypoints":[{"waypoint_index":i,"trips_index":0} for i in range(3)]},
            {"code":"Ok","routes":[{"distance":22,"duration":3}]}])
        seq,estimate=synthetic_preview(MapboxRouteAdapter(transport),points)
        self.assertEqual(seq,(0,1,2));self.assertEqual(estimate.distance_m,22)
        self.assertEqual(transport.call_count,3)
        transport=Mock(return_value={"code":"Ok","trips":[{"distance":20,"duration":2}],"waypoints":[{"waypoint_index":i,"trips_index":0} for i in (1,0,2)]})
        with self.assertRaises(GeocodingUnavailable):MapboxRouteAdapter(transport).optimize(points)
