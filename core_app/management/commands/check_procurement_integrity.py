"""Read-only, aggregate MD5 reconciliation of a quiescent migrated database."""
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import re

from django.core.management import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import F
from django.utils import timezone

from core_app.models import (
    Order, ProcurementTask, ProcurementReceipt, RoleGrant, OperationalCapability,
)
from core_app.measurements import measurement, quantity, line_total
from core_app.procurement import REASONS
from core_app.procurement_exceptions import PROPOSABLE, RESUMABLE
from core_app.procurement_handoff import AFTER, ADMIT, no_spend_cancellation, order_ready
from core_app.utils.private_evidence import MAX_EVIDENCE

# Relation, name, function name, trigger event/type, initially deferred.
def guard(table, name, function, kind, deferred=False):
    return ("core_app_" + table, name, function, kind, deferred)


GUARDS = [
    guard("order", "md5_order_version", "md5_order_version_guard", 19),
    guard("procurementtask", "md5_task", "md5_task_guard", 31),
    guard("procurementline", "md5_line", "md5_line_guard", 31),
    guard("procurementassignment", "md5_attempt", "md5_attempt_guard", 31),
    guard("procurementevent", "md5_event", "md5_event_guard", 31),
    guard("procurementtask", "md5_projection_task", "md5_projection_guard", 21, True),
    guard("procurementassignment", "md5_projection_attempt", "md5_projection_guard", 21, True),
    guard("procurementevent", "md5_projection_event", "md5_projection_guard", 5, True),
    guard("procurementassignment", "md5c_hold", "md5c_assignment_hold", 19),
    guard("procurementreceipt", "md5c_receipt_total", "md5c_receipt_projection", 5, True),
    guard("procurementreceiptline", "md5c_line_total", "md5c_receipt_projection", 5, True),
    guard("procurementassignment", "md5d_hold", "md5d_hold_guard", 19),
    guard("orderlifecycleevent", "md5e_lifecycle", "md5e_lifecycle_guard", 15),
    guard("order", "md5e_order", "md5e_order_guard", 23),
    guard("procurementexception", "md5e_exception", "md5e_exception_guard", 7),
    guard("qareport", "md5e_qa", "md5e_qa_guard", 31),
    guard("orderitem", "md5e_qa_line", "md5e_qa_line_guard", 19),
]
for suffix in ("authorization", "authorizationrevocation", "commitment", "receipt", "receiptline", "receiptreview"):
    GUARDS += [
        guard("procurement"+suffix, "md5c_immutable", "md5c_spend_guard", 31),
        guard("procurement"+suffix, "md5e_freeze", "md5e_spend_freeze", 7),
    ]
for suffix in ("authorization", "commitment"):
    GUARDS.append(guard("procurement"+suffix, "md5d_hold", "md5d_hold_guard", 7))
for suffix in ("exception", "exceptiondecision", "substitutionproposal", "substitutionresponse"):
    GUARDS.append(guard("procurement"+suffix, "md5d_evidence", "md5d_evidence_guard", 31))
for suffix in ("handoff", "handoffline", "handoffacceptance"):
    GUARDS += [
        guard("procurement"+suffix, "md5e_immutable", "md5e_handoff_guard", 31),
        guard("procurement"+suffix, "md5e_projection", "md5e_projection", 5, True),
    ]


def enabled_guards():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT c.relname,t.tgname,p.proname,t.tgtype,
                   t.tgdeferrable AND t.tginitdeferred
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE NOT t.tgisinternal AND t.tgenabled IN ('O','A')
              AND n.nspname=ANY(current_schemas(false))
              AND t.tgname LIKE 'md5%%'
        """)
        return set(cursor.fetchall())


def digest(value):
    return hashlib.sha256(value).hexdigest()


def valid_quantity(qty, unit):
    try:
        return qty > 0 and quantity(qty, measurement(unit), inventory=True) == qty
    except (ValueError, TypeError, ArithmeticError):
        return False


def assignment_chain(task, attempts):
    """Replay the retained task state and attempt identity, not current user grants."""
    active = None
    state = "PENDING"
    simulated = {}
    events = list(task.events.order_by("revision"))
    for revision, event in enumerate(events, 1):
        a = attempts.get(event.assignment_id)
        if not a or event.revision != revision or event.from_status != state:
            return False
        act = event.action
        reason = event.reason
        worker = a.worker_id if act in ("ASSIGN", "REASSIGN") else None
        if event.payload_hash != digest(json.dumps([act, revision-1, worker, reason], separators=(",", ":")).encode()):
            return False
        if act in ("ASSIGN","REASSIGN"):
            if (a.pk in simulated or event.actor_id != a.assigned_by_id or a.worker_id == a.assigned_by_id or
                    (act == "ASSIGN" and state != "PENDING") or (act == "REASSIGN" and active is None)):
                return False
            if active is not None:
                simulated[active] = "WITHDRAWN"
            active = a.pk
            simulated[active] = state = "ASSIGNED"
        elif act == "ACCEPT" and active == a.pk and state == "ASSIGNED" and event.actor_id == a.worker_id:
            simulated[active] = state = "ACCEPTED"
        elif (active == a.pk and ((act == "DECLINE" and state == "ASSIGNED" and event.actor_id == a.worker_id)
                                 or (act == "WITHDRAW" and state in ("ASSIGNED","ACCEPTED")))):
            simulated[active] = "DECLINED" if act == "DECLINE" else "WITHDRAWN"
            active, state = None, "PENDING"
        else:
            return False
        if event.to_status != state or (act in ("ASSIGN","ACCEPT") and reason) or (act not in ("ASSIGN","ACCEPT") and reason not in REASONS):
            return False
    return (task.revision == len(events) and task.status == state and
            simulated == {pk:a.status for pk,a in attempts.items()} and
            [pk for pk,a in attempts.items() if a.closed_at is None] == ([] if active is None else [active]) and
            all((a.accepted_at is None or a.accepted_at >= a.assigned_at) and
                (a.closed_at is None or a.closed_at >= (a.accepted_at or a.assigned_at)) for a in attempts.values()))


class Command(BaseCommand):
    help = "Reconcile observed procurement plan, commands, spending, evidence and custody; no data changes."

    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql", action="store_true")

    def handle(self, *args, **opts):
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Unapplied migrations; qualify the migrated candidate.")
        errors = Counter({name:0 for name in (
            "invalid task coverage", "invalid original plans", "invalid assignment chains",
            "invalid authorization or budget", "invalid receipt evidence", "excess observed quantity",
            "invalid exception or consent", "invalid custody evidence", "invalid master admission",
            "invalid procurement capability scopes", "missing procurement guards",
        )})
        counts = Counter()
        reviews = Counter({name:0 for name in ("open commitments", "rejected receipts", "unresolved exceptions",
            "unused expired authorizations", "custody offers awaiting receipt", "active historical worker grants to review")})
        # Current scope validity is distinct from historical authorization at event time.
        caps = OperationalCapability.objects.filter(code__startswith="PROCUREMENT_")
        errors["invalid procurement capability scopes"] = caps.exclude(
            grant__role="ADMIN_STAFF", grant__scope="MARKET", grant__source="APPROVED").count()
        # Each privileged capability must have READ on its own grant.
        errors["invalid procurement capability scopes"] += caps.exclude(code="PROCUREMENT_READ").exclude(
            grant_id__in=caps.filter(code="PROCUREMENT_READ").values("grant_id")).count()
        reviews["active historical worker grants to review"] = RoleGrant.objects.filter(role="ERRAND", revoked_at__isnull=True).count()
        if connection.vendor == "postgresql":
            errors["missing procurement guards"] = len(set(GUARDS)-enabled_guards())
            self.stdout.write(f"PostgreSQL procurement guards enabled: {len(GUARDS)-errors['missing procurement guards']}/{len(GUARDS)}")
        elif opts["require_postgresql"]:
            errors["missing procurement guards"] = len(GUARDS)
        else:
            self.stdout.write("PostgreSQL procurement guards not certified on this backend.")
        for order in Order.objects.filter(procurement_version=1).prefetch_related("seller_orders","lifecycle_events").iterator(chunk_size=100):
            counts["versioned orders"] += 1
            tasks = ProcurementTask.objects.filter(seller_order__order=order)
            if not order.seller_orders.exists() or set(tasks.values_list("seller_order_id",flat=True)) != {g.pk for g in order.seller_orders.all()}:
                errors["invalid task coverage"] += 1
            admissions = [e for e in order.lifecycle_events.all() if e.action==ADMIT]
            if (admissions or order.status in AFTER) and (len(admissions)!=1 or not order_ready(order)):
                errors["invalid master admission"] += 1
            if order.status=="CANCELLED" and not no_spend_cancellation(order):
                errors["invalid master admission"] += 1
        errors["invalid task coverage"] += ProcurementTask.objects.exclude(seller_order__order__procurement_version=1).count()
        for task in ProcurementTask.objects.select_related("seller_order__order", "seller_order__seller").iterator(chunk_size=100):
            counts["tasks"] += 1
            plan = {p.pk:p.order_item for p in task.lines.select_related("order_item")}
            expected = set(task.seller_order.items.values_list("pk",flat=True))
            if not plan or expected != {i.pk for i in plan.values()} or any(
                    i.order_id != task.seller_order.order_id or i.seller_id != task.seller_order.seller_id for i in plan.values()):
                errors["invalid original plans"] += 1
            attempts = {a.pk:a for a in task.assignments.select_related("authorization__revocation")}
            if not assignment_chain(task, attempts):
                errors["invalid assignment chains"] += 1
            counts["assignments"] += len(attempts)
            observed = defaultdict(Decimal)
            verified = defaultdict(Decimal)
            valid_receipts = True
            commitments = []
            for a in attempts.values():
                auth = getattr(a,"authorization",None)
                if not auth:
                    continue
                counts["authorizations"] += 1
                revoked = getattr(auth,"revocation",None)
                rows = list(auth.commitments.select_related("receipt__review").defer("receipt__image_webp").order_by("created_at","pk"))
                commitments.extend(rows)
                invalid = bool(auth.approved_by_id == a.worker_id or not a.accepted_at or
                           auth.created_at < a.accepted_at or auth.created_at >= auth.expires_at or
                           auth.currency != "GHS" or auth.ceiling <= 0 or
                           (revoked and (rows or revoked.actor_id == a.worker_id or revoked.created_at < auth.created_at)) or
                           (a.closed_at and (not revoked or revoked.created_at > a.closed_at)))
                if not rows and not revoked and auth.expires_at<=timezone.now():
                    reviews["unused expired authorizations"] += 1
                prior = []
                for c in rows:
                    counts["commitments"] += 1
                    # At each commitment, only earlier independent verified receipts release unused ceiling.
                    used = sum(r.amount if r and v and v.decision=="VERIFIED" and v.created_at<=c.created_at
                               else p.amount for p,r,v in prior)
                    invalid |= (c.worker_id!=a.worker_id or not auth.created_at<=c.created_at<auth.expires_at
                                or c.amount<=0 or used+c.amount>auth.ceiling or any(
                                  v and v.decision=="REJECTED" and v.created_at<=c.created_at for _,_,v in prior))
                    r = getattr(c,"receipt",None)
                    v = getattr(r,"review",None) if r else None
                    prior.append((c,r,v))
                    if not r or not v:
                        reviews["open commitments"] += 1
                    if v and v.decision=="REJECTED":
                        reviews["rejected receipts"] += 1
                    if not r:
                        continue
                    counts["receipts"] += 1
                    data = bytes(r.image_webp)
                    lines = list(r.lines.order_by("planned_line_id"))
                    payload = [(l.planned_line_id,l.unit,format(l.quantity,".3f"),format(l.unit_price,".2f"),format(l.amount,".2f")) for l in lines]
                    good = (r.task_id==task.pk and r.submitted_by_id==a.worker_id and r.currency=="GHS" and
                            c.created_at<=r.created_at and 0<r.amount<=c.amount and
                            0<len(data)<=MAX_EVIDENCE and data[:4]==b"RIFF" and data[8:12]==b"WEBP" and
                            digest(data)==r.image_sha256 and digest(json.dumps(payload).encode())==r.payload_hash and
                            r.reference==" ".join(r.reference.upper().split()) and
                            bool(re.fullmatch(r"[A-Z0-9][A-Z0-9 ./_-]{0,79}",r.reference)) and
                            0<len(lines)==r.line_count<=100 and sum(l.amount for l in lines)==r.amount)
                    if v:
                        good &= v.reviewer_id not in (a.worker_id,auth.approved_by_id) and v.created_at>=r.created_at
                    for l in lines:
                        item = plan.get(l.planned_line_id)
                        good &= bool(item and l.unit==item.unit_snapshot and valid_quantity(l.quantity,l.unit)
                                     and l.unit_price>=0 and line_total(l.unit_price,l.quantity)==l.amount)
                        observed[l.planned_line_id] += l.quantity
                        if v and v.decision=="VERIFIED":
                            verified[l.planned_line_id] += l.quantity
                    if not good:
                        errors["invalid receipt evidence"] += 1
                        valid_receipts = False
                if invalid:
                    errors["invalid authorization or budget"] += 1
            if any(pk not in plan or value>plan[pk].qty_requested for pk,value in observed.items()):
                errors["excess observed quantity"] += 1
            for case in task.exceptions.select_related("decision","proposal","line__order_item","commitment").prefetch_related("proposal__responses"):
                counts["exceptions"] += 1
                a = attempts.get(case.assignment_id)
                decision = getattr(case,"decision",None)
                proposal = getattr(case,"proposal",None)
                good = bool(a and a.accepted_at and case.created_at>=a.accepted_at)
                if case.line_id:
                    good &= case.line_id in plan
                if case.commitment_id:
                    good &= any(c.pk==case.commitment_id and c.authorization.assignment_id==case.assignment_id for c in commitments)
                independent = {case.reported_by_id}
                if a:
                    independent.add(a.worker_id)
                    auth = getattr(a,"authorization",None)
                    if auth and auth.created_at<=case.created_at:
                        independent.add(auth.approved_by_id)
                if not decision or decision.outcome=="ESCALATE":
                    reviews["unresolved exceptions"] += 1
                if decision:
                    good &= decision.reviewer_id not in independent and decision.created_at>=case.created_at
                    if a and auth and auth.created_at<=decision.created_at:
                        good &= decision.reviewer_id!=auth.approved_by_id
                    if decision.outcome=="RESUME_ORIGINAL":
                        good &= case.kind in RESUMABLE and not proposal and not any(c.created_at<=decision.created_at for c in commitments)
                if proposal:
                    counts["proposals"] += 1
                    if a and auth and auth.created_at<=proposal.created_at:
                        good &= proposal.proposed_by_id!=auth.approved_by_id
                    item = plan.get(case.line_id)
                    good &= bool(item and case.kind in PROPOSABLE and proposal.proposed_by_id not in independent and
                                 proposal.created_at>=case.created_at and proposal.expires_at>proposal.created_at and
                                 proposal.unit==item.unit_snapshot and valid_quantity(proposal.quantity,proposal.unit) and
                                 proposal.quantity<=item.qty_requested and proposal.indicative_unit_price>=0 and
                                 line_total(proposal.indicative_unit_price,proposal.quantity)==proposal.indicative_total<=item.line_total and
                                 proposal.offer_id!=item.product_id and not any(c.created_at<=proposal.created_at for c in commitments))
                    responses = {r.party:r for r in proposal.responses.all()}
                    seller, buyer = responses.get("SELLER"), responses.get("BUYER")
                    for r in responses.values():
                        good &= proposal.created_at<=r.created_at<proposal.expires_at and r.actor_id not in (case.reported_by_id,proposal.proposed_by_id)
                        good &= not decision or r.created_at<=decision.created_at
                    if seller:
                        good &= seller.actor_id==task.seller_order.seller.user_id
                    if buyer:
                        good &= bool(seller and seller.accepted and seller.created_at<=buyer.created_at and buyer.actor_id==task.seller_order.order.buyer_id)
                if not good:
                    errors["invalid exception or consent"] += 1
            # An unresolved exception after an offer can legitimately hold acceptance.
            h = getattr(task,"handoff",None)
            if h:
                counts["custody offers"] += 1
                a = attempts.get(h.assignment_id)
                auth = getattr(a,"authorization",None) if a else None
                acceptance = getattr(h,"acceptance",None)
                actual = {l.planned_line_id:(l.quantity,l.unit) for l in h.lines.all()}
                good = bool(a and auth and h.giver_id==a.worker_id and a.accepted_at and h.created_at>=a.accepted_at and
                            a.closed_at is None and valid_receipts and
                            actual=={pk:(i.qty_requested,i.unit_snapshot) for pk,i in plan.items()} and
                            h.line_count==len(actual) and all(observed[pk]==verified[pk]==i.qty_requested for pk,i in plan.items()))
                independent = {h.giver_id}
                if auth:
                    independent.add(auth.approved_by_id)
                for c in commitments:
                    r = getattr(c,"receipt",None)
                    v = getattr(r,"review",None) if r else None
                    good &= bool(r and v and v.decision=="VERIFIED" and v.created_at<=h.created_at)
                    if v:
                        independent.add(v.reviewer_id)
                if acceptance:
                    counts["custody acceptances"] += 1
                    good &= acceptance.receiver_id not in independent and acceptance.created_at>=h.created_at
                else:
                    reviews["custody offers awaiting receipt"] += 1
                if not good:
                    errors["invalid custody evidence"] += 1
        # Detect receipts whose recorded task is disconnected from their commitment's task.
        errors["invalid receipt evidence"] += ProcurementReceipt.objects.exclude(
            task_id=F("commitment__authorization__assignment__task_id")).count()
        for label in ("versioned orders","tasks","assignments","authorizations","commitments","receipts","exceptions","proposals","custody offers","custody acceptances"):
            self.stdout.write(f"Observed {label}: {counts[label]}")
        for label,value in errors.items():
            self.stdout.write(f"{label}: {value}")
        self.stdout.write("Review-only operational findings (not certified physical events):")
        for label,value in reviews.items():
            self.stdout.write(f"{label}: {value}")
        if any(errors.values()):
            raise CommandError("Procurement integrity failed. No data changed.")
        self.stdout.write("Procurement integrity passed. Historical authority, physical custody, funds and production readiness are not certified.")
