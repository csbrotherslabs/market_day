"""Read-only, aggregate MD6 reconciliation for a quiescent migrated database."""
from collections import Counter
import hashlib
import re

from django.core.exceptions import ValidationError
from django.core.management import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core_app import custody, packaging, qa_inspection as qa, quality_exceptions as exceptions
from core_app.management.commands.check_procurement_integrity import guard
from core_app.models import Order, InspectionPlan, DeliveryIncident, CustodyIssue, OperationalCapability, ProcurementHandoff

GUARDS = [
    guard("order", "md6b_order", "md6b_order_guard", 23),
    guard("order", "md6b_order_projection", "md6b_projection_guard", 21, True),
    guard("inspectionsubmission", "md6b_submission_projection", "md6b_projection_guard", 5, True),
    guard("qareport", "md6b_report", "md6b_report_guard", 31),
    guard("orderitem", "md6b_line", "md6b_line_guard", 19),
    guard("order", "md6c_order_hold", "md6c_hold_guard", 19),
    guard("qareport", "md6c_report_hold", "md6c_hold_guard", 23),
    guard("inspectionsubmission", "md6c_submission_coverage", "md6c_coverage", 5, True),
    guard("packagerelease", "md6d_release_projection", "md6d_release_projection", 5, True),
    guard("deliveryassignment", "md6d_dispatch_block", "md6d_dispatch_block", 23),
    guard("orderlifecycleevent", "md6e_lifecycle", "md6e_lifecycle", 7),
]
for table in ("inspectionplan", "inspectionplanline", "inspectionassignmentevent", "inspectionsubmission", "inspectionobservation"):
    GUARDS.append(guard(table, "md6b_immutable", "md6b_evidence_guard", 31))
for table in ("qualityexception", "qualityexceptionphoto", "qualityexceptionreview", "qualityreinspection"):
    GUARDS.append(guard(table, "md6c_immutable", "md6c_guard", 31))
for table in ("packagemanifest", "fulfillmentpackage", "packageallocation", "packageseal", "packagerelease"):
    GUARDS.append(guard(table, "md6d_immutable", "md6d_guard", 31))
for table in ("packagemanifest", "fulfillmentpackage", "packageallocation"):
    GUARDS.append(guard(table, "md6d_coverage", "md6d_coverage", 5, True))
for table in ("custodydispatch", "custodydecision", "custodyoffer", "custodyreceipt", "custodyissue"):
    GUARDS.extend([guard(table, "md6e_immutable", "md6e_guard", 31),
                   guard(table, "md6e_projection", "md6e_projection", 21, True)])
for table in ("deliveryassignment", "order"):
    GUARDS.append(guard(table, "md6e_projection", "md6e_projection", 21, True))
for table in ("deliveryincident", "deliveryevidence"):
    GUARDS.append(guard(table, "md6e_retained", "md6e_retained", 31))

ERRORS = ("missing fulfillment guards", "invalid inspection plan", "invalid inspection assignment",
          "invalid inspection submission", "invalid quality exception", "invalid package manifest",
          "invalid package release", "invalid custody dispatch", "invalid custody projection", "invalid QA capability scopes")
REVIEW = ("legacy fulfillment orders (not certified)", "pre-exception nonpassing submissions (not certified)",
          "inspection plans without submission", "approved inspections awaiting release", "released orders awaiting dispatch")


def enabled_guards():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT c.relname,t.tgname,p.proname,t.tgtype,t.tgdeferrable AND t.tginitdeferred
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE NOT t.tgisinternal AND t.tgenabled IN ('O','A')
              AND n.nspname=ANY(current_schemas(false)) AND t.tgname LIKE 'md6%%'
        """)
        return set(cursor.fetchall())


def webp(data):
    return 12 <= len(data) <= 1048576 and bytes(data[:4]) == b"RIFF" and bytes(data[8:12]) == b"WEBP"


def ensure(condition):
    if not condition:
        raise ValueError("Invalid retained evidence")


def check_case(case, observation, submission, procurement_actors):
    p = observation.line
    a, q, c, i, k = observation.observed, observation.accepted, observation.condition, observation.identity_ok, observation.packaging_ok
    ensure(c != "PASS" and case.codes == exceptions.codes_for(p, a, q, i, k))
    ensure(exceptions.reason_valid(case.reason, a, q, c) and case.created_at >= submission.created_at)
    photo = getattr(case, "photo", None)
    if photo:
        ensure(webp(photo.image_webp) and hashlib.sha256(photo.image_webp).hexdigest() == photo.sha256)
    review = getattr(case, "review", None)
    if review:
        ensure(review.reviewer_id != submission.inspector_id and review.notes.strip() and review.created_at >= case.created_at)
        ensure((review.decision == "HOLD" and review.inspector_id is None) or
                (review.decision == "REINSPECT" and review.inspector_id not in (None, review.reviewer_id, submission.inspector_id)
                 and review.inspector_id not in procurement_actors))
        r = getattr(review, "reinspection", None)
        if r:
            ensure(review.decision == "REINSPECT" and r.inspector_id == review.inspector_id and r.created_at >= review.created_at and r.notes.strip())
            _, a, q, c, i, k = qa._measure_row({p.pk: p}, (p.pk, p.unit, r.observed, r.accepted, r.condition, r.identity_ok, r.packaging_ok))
            ensure(exceptions.reason_valid(r.reason, a, q, c) and r.codes == exceptions.codes_for(p, a, q, i, k))
            ensure(r.payload_hash == qa._hash([p.pk, format(a, ".3f"), format(q, ".3f"), c, i, k, r.reason, r.notes]))
    return (p.pk, case.codes, case.reason, photo.sha256 if photo else "")


def check_order(order, counts):
    def require(condition, label):
        if not condition:
            counts[label] += 1
    events = list(order.lifecycle_events.all())
    def actors(action):
        return [e.actor_id_snapshot for e in events if e.action == action]
    plan = getattr(order, "inspection_plan", None)
    report = getattr(order, "qareport", None)
    assignment = getattr(order, "deliveryassignment", None)
    if not plan:
        counts["invalid inspection plan"] += 1
        return
    items = {item.pk: item for item in order.items.all()}
    lines = list(plan.lines.all())
    quote = {r["offer_id"]: r for r in order.checkout_quote.snapshot["lines"]}
    require(plan.policy_version == "SYNTHETIC_V1" and 0 < len(lines) <= 100
            and {p.order_item_id for p in lines} == set(items), "invalid inspection plan")
    for p in lines:
        item = items.get(p.order_item_id)
        row = quote.get(item.product_id, {}) if item else {}
        require(item is not None and p.catalog_code == row.get("catalog_code") and p.unit == row.get("unit")
                and p.unit == item.unit_snapshot and p.requested == item.qty_requested
                and p.criteria == qa.criteria_for(p.catalog_code, p.unit)
                and p.policy_hash == qa._hash(p.criteria), "invalid inspection plan")
    procurement_actors = {actor for pair in ProcurementHandoff.objects.filter(task__seller_order__order=order)
                          .values_list("giver_id", "acceptance__receiver_id") for actor in pair if actor is not None}
    admissions = [e for e in events if e.action == "PROCUREMENT_HANDOFF"]
    last = None
    for revision, event in enumerate(plan.events.order_by("revision"), 1):
        valid = (event.revision == revision and (not last or event.created_at >= last.created_at)
                 and len(admissions) == 1 and event.created_at >= admissions[0].created_at
                 and event.worker_id not in procurement_actors)
        if event.action == "ASSIGN":
            valid &= (not last or last.action == "WITHDRAW") and event.actor_id != event.worker_id
        elif event.action == "ACCEPT":
            valid &= bool(last and last.action == "ASSIGN" and last.worker_id == event.worker_id == event.actor_id)
        elif event.action == "WITHDRAW":
            valid &= bool(last and last.action in ("ASSIGN", "ACCEPT") and last.worker_id == event.worker_id)
        else:
            valid = False
        require(valid, "invalid inspection assignment")
        last = event
    s = getattr(plan, "submission", None)
    if not s:
        counts["inspection plans without submission"] += 1
        require(not report and not assignment and not actors("QA_INSPECT") and not actors("QA_PACK"),
                "invalid inspection submission")
        return
    require(bool(last and last.action == "ACCEPT" and s.assignment_id == last.pk and s.inspector_id == last.worker_id
                 and s.created_at >= last.created_at), "invalid inspection submission")
    obs = list(s.observations.select_related("line").order_by("line_id"))
    rows = [(o.line_id, o.line.unit, o.observed, o.accepted, o.condition, o.identity_ok, o.packaging_ok) for o in obs]
    measured = qa._observations(plan, rows)
    result = "APPROVED" if all(v[3] == "PASS" for v in measured) else "REJECTED" if all(v[2] == 0 for v in measured) else "PARTIAL"
    payload = qa._hash([s.assignment.revision, s.notes, [(p.pk, format(a, ".3f"), format(q, ".3f"), c, i, k) for p,a,q,c,i,k in measured]])
    require(s.result == result and (result == "APPROVED" or bool(s.notes.strip()))
            and bool(report and report.qa_user_id == s.inspector_id and report.result == result and report.notes == s.notes)
            and s.inspector_id not in procurement_actors and actors("QA_INSPECT") == [s.inspector_id], "invalid inspection submission")
    metadata = []
    nonpassing = 0
    photos = 0
    for o in obs:
        item = items.get(o.line.order_item_id)
        require(bool(item and item.qty_approved == o.accepted and item.qa_condition == o.condition), "invalid inspection submission")
        nonpassing += o.condition != "PASS"
        case = getattr(o, "quality_exception", None)
        if case:
            try:
                metadata.append(check_case(case, o, s, procurement_actors))
                photos += bool(metadata[-1][3])
            except (AssertionError, ValidationError, ValueError, TypeError, ArithmeticError, AttributeError, KeyError):
                counts["invalid quality exception"] += 1
    if nonpassing and not metadata and s.payload_hash == payload and not s.observations.filter(quality_exception__isnull=False).exists():
        counts["pre-exception nonpassing submissions (not certified)"] += 1
    else:
        require(len(metadata) == nonpassing and photos <= 5, "invalid quality exception")
        require(s.payload_hash == (qa._hash([payload, metadata]) if metadata else payload), "invalid inspection submission")
    manifests = list(s.manifests.order_by("revision"))
    release = getattr(s, "package_release", None)
    require(not (nonpassing and (manifests or release or assignment)), "invalid package release")
    for revision, manifest in enumerate(manifests, 1):
        require(manifest.revision == revision and manifest.policy == "SYNTHETIC_PACK_V1"
                and manifest.created_by_id == s.inspector_id and manifest.created_at >= s.created_at
                and packaging.consistent(manifest), "invalid package manifest")
        for package in manifest.packages.all():
            seal = getattr(package, "seal", None)
            if seal:
                require(revision == len(manifests) and seal.actor_id == s.inspector_id
                        and seal.contents_verified and seal.condition_verified and seal.sealed
                        and bool(re.fullmatch(r"[A-Z0-9][A-Z0-9-]{2,63}", seal.seal_code))
                        and seal.created_at >= manifest.created_at, "invalid package manifest")
    if not release:
        if result == "APPROVED":
            counts["approved inspections awaiting release"] += 1
        require(not assignment and not actors("QA_PACK") and not (report and report.packed_at)
                and order.status in {"QA_" + result, "DISPUTED"}, "invalid package release")
        return
    require(bool(manifests and release.manifest_id == manifests[-1].pk and release.actor_id == s.inspector_id
                 and report and report.packed_by_id == release.actor_id and report.packed_at == release.created_at
                 and not release.manifest.packages.filter(seal__isnull=True).exists()
                 and not release.manifest.packages.filter(seal__created_at__gt=release.created_at).exists()
                 and actors("QA_PACK") == [release.actor_id]), "invalid package release")
    if not assignment:
        counts["released orders awaiting dispatch"] += 1
        require(not actors("DISPATCH") and order.status in {"DRIVER_PENDING_ASSIGNMENT", "DISPUTED"}, "invalid custody dispatch")
        return
    expected = custody.expected_rows(release)
    dispatches = list(assignment.custody_dispatches.order_by("version"))
    incidents = {i.dispatch_version: i for i in assignment.incidents.all()}
    expected_actors = {action: [] for action in ("DISPATCH", "DRIVER_DECLINE", "DRIVER_EXCEPTION")}
    require(bool(dispatches and assignment.dispatch_version == len(dispatches)), "invalid custody dispatch")
    previous = None
    for version, d in enumerate(dispatches, 1):
        decision, offer, receipt, issue = (getattr(d, attr, None) for attr in ("decision", "offer", "receipt", "issue"))
        expected_actors["DISPATCH"].append(d.dispatcher_id)
        require(d.version == version and d.release_id == release.pk and len({d.driver_id, d.dispatcher_id, release.actor_id}) == 3
                and d.assigned_at >= release.created_at and (not previous or d.assigned_at >= previous.created_at), "invalid custody dispatch")
        incident = incidents.pop(version, None)
        if decision:
            require(decision.actor_id == d.driver_id and decision.created_at >= d.assigned_at
                    and ((decision.accepted and not decision.reason and not decision.notes) or
                         (not decision.accepted and decision.reason in dict(DeliveryIncident.REASONS)
                          and (decision.reason != "OTHER" or bool(decision.notes.strip())))), "invalid custody dispatch")
        if offer:
            require(bool(decision and decision.accepted and offer.actor_id == release.actor_id
                         and offer.observations == expected and offer.created_at >= decision.created_at), "invalid custody dispatch")
        if receipt:
            require(bool(offer and receipt.offer_id == offer.pk and receipt.actor_id == d.driver_id
                         and receipt.observations == expected and receipt.created_at >= offer.created_at), "invalid custody dispatch")
        if issue:
            expected_actors["DRIVER_EXCEPTION"].append(d.driver_id)
            require(bool(decision and decision.accepted and issue.actor_id == d.driver_id
                         and issue.reason in dict(CustodyIssue.REASONS) and (issue.reason != "OTHER" or issue.notes.strip())
                         and issue.created_at >= (receipt or offer or decision).created_at
                         and incident and (incident.kind, incident.reason, incident.notes, incident.driver_id) ==
                         ("EXCEPTION", "PACKAGE", issue.notes, d.driver_id)), "invalid custody dispatch")
        elif decision and not decision.accepted:
            expected_actors["DRIVER_DECLINE"].append(d.driver_id)
            require(bool(not offer and not receipt and incident and (incident.kind, incident.reason, incident.notes, incident.driver_id) ==
                         ("DECLINED", decision.reason, decision.notes, d.driver_id)), "invalid custody dispatch")
        else:
            require(not incident, "invalid custody dispatch")
        if version < len(dispatches):
            require(bool(decision and not decision.accepted and not offer and not receipt and not issue), "invalid custody dispatch")
        previous = decision
    require(not incidents and all(actors(action) == value for action, value in expected_actors.items()), "invalid custody projection")
    if not dispatches:
        return
    status = "EXCEPTION" if issue else "DECLINED" if decision and not decision.accepted else "ACCEPTED" if decision else "ASSIGNED"
    delivered = assignment.status == "COMPLETED"
    if delivered:
        status = "COMPLETED"
    require((assignment.driver_id, assignment.assigned_by_id, assignment.assigned_at) == (d.driver_id, d.dispatcher_id, d.assigned_at)
            and assignment.status == status and assignment.accepted_at == (decision.created_at if decision and decision.accepted else None)
            and assignment.picked_up_at == (receipt.created_at if receipt else None), "invalid custody projection")
    out, done = actors("DRIVER_OUT"), actors("DRIVER_DELIVER")
    require((not out or bool(receipt and out == [d.driver_id])) and
            (order.status != "OUT_FOR_DELIVERY" or bool(out)) and
            (done == [d.driver_id] if delivered else not done), "invalid custody projection")
    proof = getattr(assignment, "private_proof", None)
    if delivered:
        require(bool(receipt and not issue and out and assignment.delivered_at and assignment.delivered_at >= receipt.created_at
                     and assignment.handoff_recipient in ("BUYER", "AUTHORIZED") and proof and webp(proof.image_webp)), "invalid custody projection")
    else:
        require(not proof and not assignment.delivered_at and not assignment.handoff_recipient, "invalid custody projection")
    states = {"ASSIGNED": {"DRIVER_ASSIGNED"}, "ACCEPTED": {"DRIVER_ASSIGNED", "OUT_FOR_DELIVERY"},
              "DECLINED": {"DRIVER_PENDING_ASSIGNMENT"}, "EXCEPTION": {"DISPUTED"}, "COMPLETED": {"DELIVERED"}}
    require(order.status in states[status] | {"DISPUTED"}, "invalid custody projection")


class Command(BaseCommand):
    help = "Reconcile retained MD6 evidence and guards; no physical or production certification."

    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql", action="store_true")

    def handle(self, *args, **options):
        if options["require_postgresql"] and connection.vendor != "postgresql":
            raise CommandError("PostgreSQL required for fulfillment guard verification.")
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Apply migrations before fulfillment integrity checks.")
        counts = Counter()
        if connection.vendor == "postgresql":
            missing = set(GUARDS) - enabled_guards()
            counts["missing fulfillment guards"] = len(missing)
            self.stdout.write(f"PostgreSQL fulfillment guards enabled: {len(GUARDS)-len(missing)}/{len(GUARDS)}")
        else:
            self.stdout.write("PostgreSQL fulfillment guards not verified.")
        counts["legacy fulfillment orders (not certified)"] = Order.objects.filter(fulfillment_version=0).count()
        counts["invalid inspection plan"] = InspectionPlan.objects.exclude(order__fulfillment_version=1).count()
        caps = OperationalCapability.objects.filter(code__in=("QA_READ", "QA_ASSIGN", "QA_EXCEPTION_REVIEW"))
        counts["invalid QA capability scopes"] = caps.exclude(grant__role="ADMIN_STAFF", grant__scope="MARKET", grant__source="APPROVED").count()
        counts["invalid QA capability scopes"] += caps.exclude(code="QA_READ").exclude(
            grant_id__in=caps.filter(code="QA_READ").values("grant_id")).count()
        checked = 0
        for order in Order.objects.filter(fulfillment_version=1).select_related("checkout_quote", "inspection_plan", "qareport", "deliveryassignment").iterator(chunk_size=100):
            checked += 1
            try:
                check_order(order, counts)
            except (ValidationError, ValueError, TypeError, ArithmeticError, AttributeError, KeyError, AssertionError):
                counts["invalid inspection submission"] += 1
        self.stdout.write(f"Observed versioned fulfillment orders checked: {checked}")
        for label in ERRORS + REVIEW:
            self.stdout.write(f"{label}: {counts[label]}")
        if any(counts[label] for label in ERRORS):
            raise CommandError("Fulfillment integrity failed. No data changed.")
        self.stdout.write("Fulfillment structural integrity passed; retained evidence is not physical verification or production readiness.")
