from types import SimpleNamespace
from uuid import uuid4
from decimal import Decimal
from unittest import skipUnless
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import TestCase, override_settings, Client
from django.utils import timezone
from core_app.lumi import personnel as p
from core_app.test_md12_tasks import LOCAL
from core_app.tests import (
    test_procurement_spending as spend,
    test_procurement_exceptions as exc,
    test_md6_inspection as inspect,
    test_md7_dispatch as dispatch,
)
from core_app import test_md10_collection as observations
from core_app.tests.test_procurement_workspace import login
from core_app.models import (
    Market,
    ProcurementReceipt,
    InspectionSubmission,
    DeliveryEvidence,
    AuditEvent,
)
from core_app import custody, dispatch_routes


def workspace(actor, role, market):
    actor._workspace_context = role
    client = Client()
    login(client, actor)
    request = SimpleNamespace(user=actor, session=client.session)
    return request, p.start(request, market, stopped=role == "DRIVER")


def apply(pair, action, pk, args, **extra):
    review = p.prepare(*pair, action, pk, args, uuid4(), **extra)
    return p.confirm(*pair, review["task"], pk, args, review["approval"], **extra)


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**LOCAL)
class Procurement(TestCase):
    @classmethod
    def setUpTestData(cls):
        (
            _,
            cls.actor,
            cls.ops,
            cls.authorizer,
            _,
            cls.order,
            cls.task,
            _,
            cls.line,
            _,
            cls.offer,
        ) = exc.setup()
        cls.pk = cls.task.assignments.get().pk

    def setUp(self):
        self.pair = workspace(self.actor, "ERRAND", self.order.market_id)

    def expense(self):
        auth = spend.authorize(self.authorizer, self.task)
        commitment = spend.commit(self.actor, self.task, auth)
        return dict(
            commitment=commitment.pk,
            reference="demo-1",
            amount="2.00",
            lines=[(self.line.pk, "kg", "0.5", "4")],
        )

    def test_receipt(self):
        args = self.expense()
        budget = p.purchases(*self.pair, self.pk)["budget"]
        self.assertEqual(budget["remaining"], 10)
        d = p.prepare(
            *self.pair, "receipt", self.pk, args, uuid4(), upload=spend.photo()
        )

        def submit(color):
            p.confirm(
                *self.pair,
                d["task"],
                self.pk,
                args,
                d["approval"],
                upload=spend.photo(color)
            )

        with self.assertRaises(PermissionDenied):
            submit("blue")
        submit("red")
        with self.assertRaises(PermissionDenied):
            submit("red")
        self.assertEqual(ProcurementReceipt.objects.count(), 1)

    def test_cost(self):
        args = self.expense()
        for amount, unit in [("11", "kg"), ("2", "litre")]:
            with self.assertRaises((PermissionDenied, ValidationError)):
                p.prepare(
                    *self.pair,
                    "receipt",
                    self.pk,
                    args
                    | dict(amount=amount, lines=[(self.line.pk, unit, "0.5", "22")]),
                    uuid4(),
                    upload=spend.photo()
                )

    def test_mfa(self):
        self.actor._staff_mfa = [self.actor.pk, 0, 0]
        with self.assertRaises(PermissionDenied):
            p.queue(*self.pair)

    def test_market(self):
        with self.assertRaises(PermissionDenied):
            p.start(self.pair[0], Market.objects.create(name="Other").pk)

    def test_queue(self):
        self.assertEqual(p.queue(*self.pair)[0]["id"], self.pk)
        self.assertNotIn("buyer", str(p.purchases(*self.pair, self.pk)))

    def test_withdrawal(self):
        from core_app.tests.test_procurement_foundation import run

        run(self.ops, self.task, "WITHDRAW", reason="SAFETY")
        self.assertFalse(p.queue(*self.pair))
        with self.assertRaises(PermissionDenied):
            p.purchases(*self.pair, self.pk)

    def test_revoke_commitment_review(self):
        args = self.expense()
        d = p.prepare(
            *self.pair, "receipt", self.pk, args, uuid4(), upload=spend.photo()
        )
        self.assertEqual(p.discard(*self.pair, d["task"]), "cancelled")
        with self.assertRaises(PermissionDenied):
            p.confirm(
                *self.pair,
                d["task"],
                self.pk,
                args,
                d["approval"],
                upload=spend.photo()
            )

    def test_revocation(self):
        self.actor.role_grants.filter(role="ERRAND").update(status="SUSPENDED")
        with self.assertRaises(PermissionDenied):
            p.purchases(*self.pair, self.pk)

    def test_exception(self):
        args = dict(
            kind="SHORTAGE",
            line_id=self.line.pk,
            observed_quantity="0",
            observed_unit="kg",
            observed_amount=None,
        )
        apply(self.pair, "discrepancy", self.pk, args)
        case = self.task.exceptions.get()
        draft = p.alternatives(*self.pair, self.pk, case.pk)
        self.assertEqual(draft["options"][0]["offer"], self.offer.pk)
        self.assertFalse(hasattr(case, "proposal"))
        with self.assertRaises(PermissionDenied):
            p.prepare(*self.pair, "substitute", self.pk, {}, uuid4())


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**LOCAL)
class Inspection(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.order, cls.plan, cls.ops, cls.actor = inspect.fixture()
        p.qa.command(
            cls.ops,
            cls.plan.pk,
            "ASSIGN",
            revision=0,
            key=uuid4(),
            worker_id=cls.actor.pk,
        )
        p.qa.command(cls.actor, cls.plan.pk, "ACCEPT", revision=1, key=uuid4())

    def setUp(self):
        self.pair = workspace(self.actor, "QA", self.order.market_id)

    def test_preview(self):
        self.assertEqual(p.queue(*self.pair)[0]["id"], self.plan.pk)
        result = p.inspection(*self.pair, self.plan.pk, inspect.measured(self.plan))
        self.assertEqual(result["preview"], "APPROVED")
        self.assertFalse(InspectionSubmission.objects.exists())
        with self.assertRaises(PermissionDenied):
            p.prepare(*self.pair, "approve", self.plan.pk, {}, uuid4())

    def test_damage(self):
        line = self.plan.lines.get()
        rows = [(line.pk, line.unit, "0.75", "0", "FAIL", True, False)]
        result = p.inspection(
            *self.pair,
            self.plan.pk,
            rows,
            reasons={line.pk: "DAMAGE"},
            photos={line.pk: spend.photo()}
        )
        self.assertTrue(result["exceptions"][0]["photo"])
        self.assertFalse(InspectionSubmission.objects.exists())

    def test_missing(self):
        line = self.plan.lines.get()
        rows = [(line.pk, line.unit, "0", "0", "MISSING", False, False)]
        self.assertEqual(
            p.inspection(*self.pair, self.plan.pk, rows)["missing"], [line.pk]
        )
        with self.assertRaises(PermissionDenied):
            p.packing(*self.pair, self.plan.pk)


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**LOCAL)
class Field(TestCase):
    def test_observe(self):
        fixture = observations.CollectionTests()
        fixture.setUp()
        pair = workspace(fixture.collector, "ADMIN_STAFF", fixture.mid)
        pk = fixture.task.pk
        args = dict(
            count=500, unit="g", total="5.50", observed_at=fixture.clock, attested=True
        )
        self.assertEqual(
            p.observation(*pair, pk, 500, "g", "5.50")["unit_price"], Decimal("11")
        )
        apply(pair, "observe", pk, args)
        self.assertTrue(p.observation(*pair, pk, 500, "g", "5.50")["duplicate"])
        with self.assertRaises(PermissionDenied):
            p.prepare(*pair, "observe", pk, args, uuid4())


@skipUnless(connection.vendor == "postgresql", "Row locks")
@override_settings(**LOCAL)
class Driver(TestCase):
    @classmethod
    def setUpTestData(cls):
        f = dispatch.DispatchTests()
        f.setUp()
        run, _ = dispatch_routes.create_run(f.ops, **f.args)
        cls.d = run.jobs.get().dispatch
        cls.order = f.order
        cls.actor = f.driver
        cls.qa = f.qa
        cls.pk = cls.d.assignment_id
        cls.plan = f.order.inspection_plan
        cls.rows = dict(rows=custody.expected_rows(f.release))
        custody.decide(
            f.driver, cls.d.pk, version=cls.d.version, accepted=True, key=uuid4()
        )

    def setUp(self):
        self.pair = workspace(self.actor, "DRIVER", self.order.market_id)
        self.inspector = workspace(self.qa, "QA", self.order.market_id)

    def pickup(self):
        apply(self.inspector, "offer", self.plan.pk, self.rows)
        apply(self.pair, "receive", self.pk, self.rows, stopped=True)

    def test_safety(self):
        with self.assertRaises(PermissionDenied):
            p.delivery(*self.pair, self.pk)
        info = p.delivery(*self.pair, self.pk, stopped=True)
        self.assertNotIn("address", info)
        self.assertNotIn("phone", str(info))
        with self.assertRaises(PermissionDenied):
            p.directions(*self.pair, self.pk, stopped=True)

    def test_invalid_handoff(self):
        with self.assertRaises(PermissionDenied):
            apply(self.pair, "receive", self.pk, self.rows, stopped=True)
        with self.assertRaises(ValidationError):
            apply(self.inspector, "offer", self.plan.pk, dict(rows=[]))
        self.assertFalse(hasattr(self.d, "receipt"))

    def test_packing(self):
        view = p.packing(*self.inspector, self.plan.pk)
        self.assertTrue(view["consistent"])
        self.assertTrue(view["packages"][0]["sealed"])

    def test_package_issue(self):
        args = dict(reason="DAMAGED", identifier=self.rows["rows"][0][0])
        apply(self.pair, "package_issue", self.pk, args, stopped=True)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "DISPUTED")
        self.assertFalse(DeliveryEvidence.objects.exists())

    def test_seal(self):
        apply(self.inspector, "offer", self.plan.pk, self.rows)
        wrong = dict(rows=[[self.rows["rows"][0][0], "INVALID", True]])
        with self.assertRaises(ValidationError):
            apply(self.pair, "receive", self.pk, wrong, stopped=True)

    def test_discrepancies(self):
        result = p.packing(*self.inspector, self.plan.pk, observed={})
        self.assertEqual(result["discrepancies"][0]["issue"], "missing")

    def test_stop_at_confirmation(self):
        args = dict(reason="delay")
        d = p.prepare(*self.pair, "incident", self.pk, args, uuid4(), stopped=True)
        with self.assertRaises(PermissionDenied):
            p.confirm(
                *self.pair, d["task"], self.pk, args, d["approval"], stopped=False
            )

    def test_incident(self):
        apply(
            self.pair,
            "incident",
            self.pk,
            dict(reason="recipient_unavailable"),
            stopped=True,
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="lumi.driver.incident").exists()
        )
        self.assertFalse(p.earnings(*self.pair, stopped=True)["statements"])

    def test_delivery(self):
        self.pickup()
        apply(self.pair, "out_for_delivery", self.pk, {}, stopped=True)
        self.assertEqual(
            p.directions(*self.pair, self.pk, stopped=True)["mode"], "mock"
        )
        info = p.delivery(*self.pair, self.pk, stopped=True, code="ON_WAY")
        self.assertTrue(info["notification"])
        self.assertNotIn("phone", info)
        args = dict(handoff_confirmed=True, recipient="BUYER")
        review = p.prepare(
            *self.pair,
            "delivered",
            self.pk,
            args,
            uuid4(),
            upload=spend.photo(),
            stopped=True
        )

        def submit():
            p.confirm(
                *self.pair,
                review["task"],
                self.pk,
                args,
                review["approval"],
                upload=spend.photo(),
                stopped=True
            )

        submit()
        with self.assertRaises(PermissionDenied):
            submit()
        self.assertEqual(DeliveryEvidence.objects.count(), 1)
