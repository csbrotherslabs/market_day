"""MD8.F targeted support, communication preferences and mock intent acceptance."""
import json
from datetime import timedelta
from io import StringIO
from unittest import skipUnless
from uuid import uuid4

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection, IntegrityError, transaction
from django.test import TestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone

from core_app.communications import support, notifications as n, gateway as g, languages
from core_app.communications.webhook import _signature
from core_app.models import (BusinessNotification, CommunicationOutbox, NotificationRead,
    SupportCase, SupportCaseEvent, LumiInboundIntent, Order, Market)
from core_app.ordering import place_order
from core_app.tests.test_md8_gateway import D_CONFIG, make_claim, prepared, enqueue
from core_app.tests.test_seller_orders import multi_fixture, quote_order
from core_app.tests.test_procurement_spending import staff
from core_app.tests.test_procurement_workspace import login

F_CONFIG=dict(D_CONFIG,MD8_SUPPORT_KEY=Fernet.generate_key().decode())

def fixture():
    claim=make_claim()
    _,first,second,_=multi_fixture()
    market=first.store.market
    cart,token=quote_order(claim.user,[first,second])
    order,_=place_order(claim.user,cart,token,"Synthetic address","","123")
    return claim,first,market,order


@override_settings(**F_CONFIG)
class SupportExperienceTests(TestCase):
    def setUp(self):
        self.claim,self.first,self.market,self.order=fixture()
        self.buyer=self.claim.user
        self.reviewer=staff("support-reviewer",self.market,"CASE_READ","CASE_DECIDE")
        self.second=staff("support-second",self.market,"CASE_READ","CASE_DECIDE")

    def open(self):
        return support.open_case(self.buyer,self.order.pk,"DELIVERY","Private synthetic concern",uuid4())[0]

    def step(self,actor,case,action,body=""):
        case.refresh_from_db()
        return support.change(actor,case.pk,action,revision=case.revision,key=uuid4(),body=body)[0]

    def test_order_ownership_encryption_idempotency_and_csrf(self):
        key=uuid4()
        case,created=support.open_case(self.buyer,self.order.pk,"DELIVERY","Private synthetic concern",key)
        self.assertTrue(created)
        self.assertEqual(support.open_case(self.buyer,self.order.pk,"DELIVERY","Private synthetic concern",key),(case,False))
        self.assertNotIn("Private synthetic",case.events.get().ciphertext)
        with self.assertRaises(ValidationError):
            support.open_case(self.buyer,self.order.pk,"DELIVERY","Changed",key)
        other=User.objects.create_user("unrelated-support")
        with self.assertRaises(PermissionDenied):
            support.open_case(other,self.order.pk,"DELIVERY","Unrelated",uuid4())
        with self.assertRaises(PermissionDenied):
            self.step(self.buyer,case,"TAKE")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("support_case",args=[case.pk])).status_code,404)
        self.client.force_login(self.buyer)
        response=self.client.get(reverse("support_case",args=[case.pk]))
        self.assertContains(response,"Private synthetic concern")
        self.assertIn("no-store",response["Cache-Control"])
        csrf=Client(enforce_csrf_checks=True);csrf.force_login(self.buyer)
        self.assertEqual(csrf.post(reverse("support_case",args=[case.pk]),{}).status_code,403)

    def test_scope_mfa_and_full_lifecycle_without_order_mutations(self):
        prepared(self.claim,code="support_update")
        case=self.open()
        before=Order.objects.values().get(pk=self.order.pk)
        elsewhere=Market.objects.create(name="Other support market",city="Accra",region="Accra")
        foreign=staff("support-foreign",elsewhere,"CASE_READ","CASE_DECIDE")
        readonly=staff("support-readonly",self.market,"CASE_READ")
        with self.assertRaises(PermissionDenied):self.step(foreign,case,"TAKE")
        with self.assertRaises(PermissionDenied):self.step(readonly,case,"TAKE")
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(reverse("communication_command")).status_code,403)
        login(self.client,readonly)
        self.assertContains(self.client.get(reverse("communication_command")),"Communication command center")
        self.assertContains(self.client.get(reverse("support_case",args=[case.pk])),"Private synthetic concern")
        self.step(self.reviewer,case,"TAKE")
        self.step(self.reviewer,case,"STAFF_REPLY","Private response")
        with self.assertRaises(ValidationError):
            support.change(self.reviewer,case.pk,"RESOLVE",revision=0,key=uuid4(),body="Stale")
        self.step(self.reviewer,case,"ESCALATE","Independent review")
        with self.assertRaises(PermissionDenied):self.step(self.reviewer,case,"TAKE")
        self.step(self.second,case,"TAKE")
        self.step(self.second,case,"RESOLVE","Resolution")
        self.step(self.buyer,case,"REOPEN","Further question")
        case.refresh_from_db()
        self.assertEqual((case.status,case.revision,case.assignee_id),("OPEN",6,None))
        self.assertEqual(Order.objects.values().get(pk=self.order.pk),before)
        notices=BusinessNotification.objects.filter(kind="support_update")
        self.assertEqual(notices.count(),5)
        for notice in notices:n.project(notice.pk)
        messages=CommunicationOutbox.objects.filter(event_key__in=notices.values("pk"))
        self.assertEqual(messages.count(),5)
        self.assertNotIn("Private",str(list(messages.values())))
        login(self.client,self.second)
        self.assertContains(self.client.get(reverse("communication_command")),"Communication command center")
        login(self.client,foreign)
        self.assertNotContains(self.client.get(reverse("communication_command")),"Order #"+str(self.order.pk))
        self.assertEqual(self.client.get(reverse("support_case",args=[case.pk])).status_code,404)

    def test_role_inbox_read_and_language(self):
        notice=BusinessNotification.objects.get(recipient=self.buyer,kind="buyer_order")
        url=reverse("communication_preferences")
        self.client.force_login(self.first.seller.user)
        self.assertContains(self.client.get(url),"Seller notifications")
        self.assertEqual(self.client.post(url,{"action":"read","notice":notice.pk}).status_code,403)
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(url),"Buyer notifications")
        self.assertEqual(self.client.post(url,{"action":"read","notice":notice.pk}).status_code,302)
        self.assertEqual(self.client.post(url,{"action":"read","notice":notice.pk}).status_code,302)
        self.assertEqual(NotificationRead.objects.filter(notice=notice).count(),1)
        self.assertNotContains(self.client.get(url+"?filter=unread"),"Your order has an update")
        template,_=prepared(self.claim)
        msg=enqueue(self.claim,template)
        self.assertEqual(self.client.post(url,{"action":"language","locale":"tw"}).status_code,302)
        self.assertIsNone(languages.selected_locale(self.buyer))
        g.process(msg.pk);msg.refresh_from_db()
        self.assertEqual(msg.state,"cancelled")
        self.assertEqual(self.client.post(url,{"action":"language","locale":"tw","fallback":"yes"}).status_code,302)
        self.assertEqual(languages.selected_locale(self.buyer),"en")
        fresh=enqueue(self.claim,template)
        g.process(fresh.pk);fresh.refresh_from_db()
        self.assertEqual(fresh.state,"accepted")

    def test_signed_lumi_boundary(self):
        url=reverse("mock_lumi_inbound")
        event=str(uuid4())
        payload={"event_key":event,"claim_id":str(self.claim.pk),"intent":"ORDER_STATUS"}
        def send(p,stamp=None,bad=False):
            raw=json.dumps(p).encode()
            stamp=str(stamp if stamp is not None else int(timezone.now().timestamp()))
            sig="0"*64 if bad else _signature("mock_lumi_inbound",stamp,raw)
            return self.client.post(url,raw,content_type="application/json",HTTP_X_MD8_TIMESTAMP=stamp,HTTP_X_MD8_SIGNATURE=sig)
        before=Order.objects.values().get(pk=self.order.pk)
        self.assertEqual(send(payload,bad=True).status_code,403)
        self.assertEqual(send(payload,stamp=int(timezone.now().timestamp())-600).status_code,403)
        self.assertEqual(send(dict(payload,text="raw content")).status_code,400)
        self.assertEqual(send(payload).status_code,204)
        self.assertEqual(send(payload).status_code,204)
        self.assertEqual(send(dict(payload,intent="SUPPORT")).status_code,400)
        self.assertEqual(LumiInboundIntent.objects.count(),1)
        self.assertEqual(LumiInboundIntent.objects.get().disposition,"PWA_REQUIRED")
        self.assertEqual(Order.objects.values().get(pk=self.order.pk),before)
        self.assertFalse(CommunicationOutbox.objects.exists())
        self.assertNotIn("_auth_user_id",self.client.session)

    @skipUnless(connection.vendor=="postgresql","PostgreSQL retained evidence")
    def test_retained_guard_and_integrity_report(self):
        case=self.open()
        for fn in (lambda:SupportCase.objects.filter(pk=case.pk).update(revision=2),
                   lambda:SupportCaseEvent.objects.filter(case=case).update(ciphertext="changed"),
                   lambda:SupportCaseEvent.objects.filter(case=case).delete()):
            with self.assertRaises(IntegrityError),transaction.atomic():fn()
        out=StringIO();call_command("check_communication_experience",stdout=out)
        self.assertIn("inconsistent cases: 0",out.getvalue())

    @override_settings(MD8_SUPPORT_KEY="")
    def test_support_disabled_without_independent_key(self):
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse("support_center")).status_code,404)
