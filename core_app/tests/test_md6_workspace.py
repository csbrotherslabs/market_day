"""MD6.F scoped read-only merchandising of retained fulfillment evidence."""
from uuid import uuid4
from django.test import TestCase, override_settings
from django.urls import reverse
from core_app import custody, packaging
from core_app.models import Market, CustodyDispatch, CustodyReceipt
from core_app.tests.test_md6_packaging import single, exact, seal
from core_app.tests.test_md6_custody import driver
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login
from core_app.tests.test_md6_quality_exceptions import make_reviewer


def released_fixture():
    order,plan,qaops,qa=single()
    ops=staff("fulfillment-ops",order.market,"ORDER_READ","ORDER_DISPATCH","QA_READ")
    worker=driver("fulfillment-driver",order.market,ops)
    manifest,_=packaging.draft(qa,plan.pk,revision=0,packages=exact(plan),key=uuid4())
    seal(qa,plan,manifest,manifest.packages.get())
    release,_=packaging.release(qa,plan.pk,revision=1,confirmed=True,key=uuid4())
    order.refresh_from_db()
    return order,plan,qa,ops,worker,release


class FulfillmentWorkspaceTests(TestCase):
    def test_scoped_queues_search_and_custody_stages(self):
        order,plan,qa,ops,worker,release=released_fixture()
        login(self.client,qa)
        self.assertRedirects(self.client.get(reverse("qa_dashboard")),reverse("qa_inspection_queue"))
        for route in ("qa_inspection_queue","qa_package_queue","qa_exception_queue"):
            response=self.client.get(reverse(route))
            self.assertEqual(response.status_code,200)
            self.assertIn("no-store",response["Cache-Control"])
        queue=reverse("qa_inspection_queue")
        self.assertContains(self.client.get(queue,{"q":f"#{order.pk}","stage":"handoff"}),f"Order #{order.pk}")
        self.assertContains(self.client.get(queue,{"stage":"pack"}),"No inspections in your scope")
        self.assertContains(self.client.get(queue,{"q":"no-match-market"}),"No inspections in your scope")
        login(self.client,ops)
        url=reverse("custody_ops_queue")
        self.assertContains(self.client.get(url,{"stage":"assign"}),f"Order #{order.pk}")
        self.assertContains(self.client.get(reverse("qa_inspection_ops_queue")),"Custody dispatch")
        self.assertNotContains(self.client.get(url),"Secret address")
        d,_=custody.dispatch(ops,order.pk,driver_id=worker.pk,revision=order.lifecycle_revision,key=uuid4())
        self.assertContains(self.client.get(url,{"stage":"decision"}),f"Order #{order.pk}")
        custody.decide(worker,d.pk,version=d.version,accepted=True,key=uuid4())
        login(self.client,qa)
        self.assertContains(self.client.get(reverse("custody_qa_queue"),{"stage":"offer"}),f"Order #{order.pk}")
        custody.handoff(qa,d.pk,version=d.version,rows=custody.expected_rows(release),key=uuid4())
        login(self.client,worker)
        self.assertContains(self.client.get(reverse("custody_driver_queue"),{"stage":"receipt"}),f"Order #{order.pk}")
        detail=self.client.get(reverse("custody_driver",args=[order.pk]))
        self.assertContains(detail,"Verify physical receipt")
        self.assertNotContains(detail,release.manifest.packages.get().identifier)
        self.assertNotContains(detail,"SEAL-001")
        custody.handoff(worker,d.pk,version=d.version,rows=custody.expected_rows(release),key=uuid4(),receive=True)
        self.assertContains(self.client.get(reverse("custody_driver_queue"),{"stage":"verified"}),f"Order #{order.pk}")
        self.assertEqual(CustodyDispatch.objects.count(),1)
        self.assertEqual(CustodyReceipt.objects.count(),1)

    def test_other_market_and_driver_scope(self):
        order,plan,qa,ops,worker,release=released_fixture()
        market=Market.objects.create(name="Outside",city="Outside",region="Outside",country="Ghana")
        foreign=staff("fulfillment-foreign",market,"ORDER_READ","ORDER_DISPATCH","QA_READ")
        other=driver("fulfillment-other",order.market,ops)
        custody.dispatch(ops,order.pk,driver_id=worker.pk,revision=order.lifecycle_revision,key=uuid4())
        login(self.client,foreign)
        self.assertNotContains(self.client.get(reverse("custody_ops_queue")),f"Order #{order.pk}")
        self.assertNotContains(self.client.get(reverse("qa_inspection_ops_queue")),f"Order #{order.pk}")
        login(self.client,other)
        self.assertNotContains(self.client.get(reverse("custody_driver_queue")),f"Order #{order.pk}")
        self.assertEqual(self.client.get(reverse("custody_driver",args=[order.pk])).status_code,403)
        login(self.client,order.buyer)
        self.assertEqual(self.client.get(reverse("custody_ops_queue")).status_code,403)
        self.assertEqual(self.client.get(reverse("custody_driver_queue")).status_code,403)

    def test_party_progress_is_redacted_and_legacy_unchanged(self):
        order,plan,qa,ops,worker,release=released_fixture()
        seller=order.items.get().seller.user
        d,_=custody.dispatch(ops,order.pk,driver_id=worker.pk,revision=order.lifecycle_revision,key=uuid4())
        for actor,route in [(order.buyer,"buyer_order_detail"),(seller,"seller_order_detail")]:
            login(self.client,actor)
            response=self.client.get(reverse(route,args=[order.pk]))
            self.assertContains(response,"Preparing driver handoff")
            self.assertNotContains(response,str(release.manifest.packages.get().identifier))
            self.assertNotContains(response,"SEAL-001")
            if actor==order.buyer:self.assertContains(response,"1 released package")
            else:self.assertNotContains(response,"1 released package")
        custody.decide(worker,d.pk,version=d.version,accepted=True,key=uuid4())
        custody.handoff(qa,d.pk,version=d.version,rows=custody.expected_rows(release),key=uuid4())
        custody.handoff(worker,d.pk,version=d.version,rows=custody.expected_rows(release),key=uuid4(),receive=True)
        login(self.client,order.buyer)
        self.assertContains(self.client.get(reverse("buyer_order_detail",args=[order.pk])),"Pickup verified")
        custody.issue(worker,d.pk,version=d.version,reason="DAMAGED",notes="Private custody note",key=uuid4())
        response=self.client.get(reverse("buyer_order_detail",args=[order.pk]))
        self.assertContains(response,"Fulfillment on hold");self.assertNotContains(response,"Private custody note")
        from core_app.fulfillment_workspace import party_progress
        order.fulfillment_version=0
        self.assertIsNone(party_progress(order))

    def test_hold_queue_does_not_show_packaging_or_release(self):
        order,plan,ops,actor=single(approved=False)
        reviewer=make_reviewer(order)
        login(self.client,reviewer)
        response=self.client.get(reverse("qa_exception_ops_queue"),{"stage":"review"})
        self.assertContains(response,f"Order #{order.pk}")
        self.assertContains(response,"Hold remains")
        self.assertNotContains(self.client.get(reverse("qa_package_ops_queue")),f"Order #{order.pk}")
        login(self.client,actor)
        self.assertContains(self.client.get(reverse("qa_inspection_queue"),{"stage":"hold"}),f"Order #{order.pk}")
