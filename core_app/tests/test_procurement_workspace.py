"""MD5.F presentation regressions: scoped read projections and existing service boundaries."""
from uuid import uuid4
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from core_app import procurement_handoff as handoff, procurement_spending as spending
from core_app.models import Market, ProcurementTask, StockMovement
from core_app.staff_mfa import SESSION
from core_app.tests.test_procurement_foundation import worker, dispatcher, order_for, ready, run
from core_app.tests.test_procurement_spending import fixture, staff, authorize
from core_app.tests.test_procurement_handoff import verified, values
from core_app.tests.test_seller_orders import multi_fixture


def login(client,user):
    client.force_login(user)
    if hasattr(user,"_staff_mfa"):
        session=client.session
        session[SESSION]=user._staff_mfa
        session.save()


class ProcurementWorkspaceTests(TestCase):
    def setUp(self):
        self.buyer,self.runner,self.ops,self.approver,self.verifier,self.order,self.task=fixture()

    def test_queue_status_filters_and_foreign_scope(self):
        login(self.client,self.runner)
        url=reverse("procurement_my_tasks")
        response=self.client.get(url)
        self.assertContains(response,"Awaiting authorization")
        self.assertEqual(response.context["total"],1)
        self.assertEqual(response.context["page"].paginator.count,1)
        self.assertEqual(self.client.get(url,{"stage":"received"}).context["page"].paginator.count,0)
        self.assertEqual(self.client.get(url,{"q":str(self.task.pk),"stage":"waiting"}).context["page"].paginator.count,1)
        foreign=Market.objects.create(name="Unrelated foreign market")
        self.assertEqual(self.client.get(url,{"market":foreign.pk}).context["total"],0)
        self.assertNotContains(self.client.get(url),"Unrelated foreign market")
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertNotContains(response,"Secret buyer address")
        login(self.client,dispatcher("foreign-ops-f",foreign))
        self.assertEqual(self.client.get(reverse("procurement_dispatch")).context["total"],0)
        self.assertEqual(self.client.get(reverse("procurement_dispatch_task",args=[self.task.pk])).status_code,404)

    def test_authorization_evidence_and_revocation_queue(self):
        login(self.client,self.runner)
        url=reverse("procurement_my_tasks")
        auth=authorize(self.approver,self.task)
        self.assertContains(self.client.get(url),"Receipt evidence due")
        spending.revoke(self.approver,self.task.pk,auth.pk,key=uuid4())
        self.assertContains(self.client.get(url,{"stage":"attention"}),"Authorization review required")
        self.assertNotContains(self.client.get(url),"Awaiting authorization")

    def test_dispatch_worker_picker_and_authorization_boundaries(self):
        other=worker("eligible-next-f",self.order.market)
        foreign=Market.objects.create(name="Separate market F")
        worker("foreign-runner-f",foreign)
        login(self.client,self.ops)
        url=reverse("procurement_dispatch_task",args=[self.task.pk])
        response=self.client.get(url)
        self.assertContains(response,other.username)
        self.assertNotContains(response,"foreign-runner-f")
        self.assertNotContains(response,"Verified receipt")
        self.assertFalse(response.context["can_spend"])
        self.assertEqual(self.client.get(reverse("procurement_spending_dispatch",args=[self.task.pk])).status_code,404)
        self.assertNotContains(response,"Secret buyer address")

    def test_budget_freeze_and_custody_progress(self):
        receiver=staff("receiver-f",self.order.market,handoff.RECEIVE)
        initial=(self.order.total,StockMovement.objects.count())
        auth,_=verified(self.runner,self.task,self.approver,self.verifier)
        login(self.client,self.runner)
        url=reverse("procurement_spending_worker",args=[self.task.pk])
        response=self.client.get(url)
        self.assertContains(response,"Remaining ceiling")
        self.assertContains(response,"Record commitment")
        handoff.submit(self.runner,self.task.pk,values=values(self.task),key=uuid4())
        response=self.client.get(url)
        self.assertContains(response,"Custody evidence retained")
        self.assertNotContains(response,"Record commitment")
        login(self.client,receiver)
        self.assertContains(self.client.get(reverse("procurement_handoff_dispatch",args=[self.task.pk])),"Confirm independent receipt")
        handoff.accept(receiver,self.task.pk,values=values(self.task),key=uuid4())
        login(self.client,self.runner)
        self.assertContains(self.client.get(reverse("procurement_my_tasks")),"Custody accepted")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status,"QA_PENDING")
        self.assertEqual((self.order.total,StockMovement.objects.count()),initial)

    def test_queue_projection_avoids_evidence_bytes_and_bounded_queries(self):
        login(self.client,self.ops)
        with CaptureQueriesContext(connection) as queries:
            response=self.client.get(reverse("procurement_dispatch"))
        self.assertEqual(response.status_code,200)
        self.assertLessEqual(len(queries),30)
        self.assertFalse(any("image_webp" in row["sql"].lower() for row in queries))

    def test_production_disabled(self):
        login(self.client,self.runner)
        with override_settings(DJANGO_ENV="production"):
            self.assertEqual(self.client.get(reverse("procurement_task",args=[self.task.pk])).status_code,403)


class PartyProjectionTests(TestCase):
    def test_buyer_all_groups_seller_only_own_and_legacy_unchanged(self):
        buyer,first,second,third=multi_fixture()
        order,_,_=order_for(buyer,[first,second,third])
        ready(order,first.seller)
        first_group=order.seller_orders.get(seller=first.seller)
        second_group=order.seller_orders.get(seller=second.seller)
        task=ProcurementTask.objects.get(seller_order=first_group)
        runner=worker("party-runner-f",order.market)
        ops=dispatcher("party-dispatch-f",order.market)
        approver=staff("party-approve-f",order.market,spending.AUTHORIZE)
        verifier=staff("party-verify-f",order.market,spending.VERIFY)
        receiver=staff("party-receiver-f",order.market,handoff.RECEIVE)
        run(ops,task,"ASSIGN",worker_id=runner.pk)
        run(runner,task,"ACCEPT")
        task.refresh_from_db()
        verified(runner,task,approver,verifier)
        handoff.submit(runner,task.pk,values=values(task),key=uuid4())
        handoff.accept(receiver,task.pk,values=values(task),key=uuid4())
        login(self.client,buyer)
        response=self.client.get(reverse("buyer_order_detail",args=[order.pk]))
        self.assertContains(response,"1 of 2 received")
        self.assertContains(response,"Custody recorded")
        self.assertNotContains(response,runner.username)
        self.assertNotContains(response,"Observed receipt cost")
        login(self.client,first.seller.user)
        response=self.client.get(reverse("seller_order_detail",args=[order.pk]))
        self.assertContains(response,"1 of 1 received")
        self.assertContains(response,f"Seller order #{first_group.pk}")
        self.assertNotContains(response,f"Seller order #{second_group.pk}")
        self.assertNotContains(response,second.name)
        self.assertNotContains(response,"Cancel order")
        login(self.client,second.seller.user)
        response=self.client.get(reverse("seller_order_detail",args=[order.pk]))
        self.assertContains(response,"0 of 1 received")
        self.assertNotContains(response,f"<strong>Seller order #{first_group.pk}</strong>",html=True)
        legacy,_,_=order_for(buyer,[first],version=0)
        login(self.client,buyer)
        self.assertNotContains(self.client.get(reverse("buyer_order_detail",args=[legacy.pk])),"Collection progress")
