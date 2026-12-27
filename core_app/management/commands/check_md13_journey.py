"""Read-only acceptance for a completed, mock-funded procurement journey."""
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist, MultipleObjectsReturned
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core_app.communications import notifications
from core_app.models import Order, ReconciliationRun, BusinessNotification
from core_app.payments import checkout, reconciliation, adjustments
from core_app.seller_orders import groups_consistent


def require(condition, stage):
    if not condition:
        raise CommandError("MD13 evidence incomplete: " + stage)


def check(order, snapshot):
    require(order.financial_version == order.fulfillment_version == order.procurement_version == 1
            and order.status == "DELIVERED" and order.destination_snapshot, "versioned delivery")
    require(order.buyer.phone_identities.filter(method="MOCK_OTP", revoked_at=None,
            verified_at__lte=order.created_at).exists(), "buyer identity")
    groups = list(order.seller_orders.all())
    require(groups_consistent(order, groups, list(order.items.all())), "quote and seller totals")
    obligations = {}
    for group in groups:
        task = group.procurement_task
        require(group.stage == "READY" and task.handoff.acceptance.receiver_id != task.handoff.giver_id
                and task.receipts.filter(review__decision="VERIFIED").exists(), "procurement")
        auth = task.handoff.assignment.authorization
        receipts = task.receipts.filter(review__decision="VERIFIED", commitment__authorization=auth)
        amount = sum(receipt.amount * 100 for receipt in receipts.defer("image_webp"))
        require(0 < amount <= auth.ceiling * 100, "receipt amounts")
        obligations[auth.pk] = (task.handoff.giver_id, amount)
    release = order.inspection_plan.submission.package_release
    packages = release.manifest.packages
    require(packages.exists() and not packages.filter(seal__isnull=True).exists(), "sealed packages")
    delivery = order.deliveryassignment
    dispatch = delivery.custody_dispatches.get(version=delivery.dispatch_version)
    require(dispatch.release_id == release.pk and dispatch.driver_id == delivery.driver_id
            and dispatch.receipt.actor_id == delivery.driver_id and delivery.status == "COMPLETED"
            and delivery.private_proof.image_webp and delivery.delivered_at and delivery.handoff_recipient, "custody")
    event = order.lifecycle_events.get(action="DRIVER_DELIVER", to_status="DELIVERED")
    require(BusinessNotification.objects.filter(recipient_id=order.buyer_id, kind="buyer_delivery",
            source_id=event.pk, outcome="in_app").exists(), "private delivery notice")
    require(checkout.funded(order) and not adjustments.financial_hold(order), "funding")
    intent = order.payment_intents.get(state="verified")
    batch = intent.settlement_batches.get(purpose="settlement")
    require(intent.amount_minor == order.total * 100 and batch.journal.posted
            and batch.lines.count() == batch.line_count, "settlement")
    require(snapshot.market_id == order.market_id and snapshot.digest == reconciliation.fingerprint(snapshot)
            and snapshot.decision.decision == "closed"
            and snapshot.decision.reviewer_id != snapshot.captured_by_id, "independent close")
    expected = {str(intent.pk): ("collection", intent.amount_minor, intent.journal_id)}
    for line in batch.lines.all():
        require(line.kind == "reimbursement" and obligations.pop(line.authorization_id, None)
                == (line.beneficiary_id, line.amount_minor), "receipt allocation")
        require(line.transfer.status == "succeeded" and line.transfer.journal_id, "verified payout")
        expected[str(line.pk)] = ("payout", line.amount_minor, line.transfer.journal_id)
    require(not obligations and len(expected) > 1, "payout coverage")
    matched = {r["key"]: r for r in snapshot.results if r["result"] == "matched"}
    for key, (op, amount, journal) in expected.items():
        row = matched.get(key)
        require(row and row["ledger"]["journal"] == str(journal)
                and all(row[src]["op"] == op and row[src]["amount"] == amount
                        and row[src]["currency"] == "GHS" for src in ("internal", "statement", "ledger")),
                "order-specific reconciliation")


class Command(BaseCommand):
    help = "Check a completed synthetic MD13 reimbursement journey. Does not issue approval."

    def add_arguments(self, parser):
        parser.add_argument("--order", type=int, required=True)
        parser.add_argument("--run", type=UUID, required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        require(connection.vendor == "postgresql" and checkout.enabled() and notifications.enabled(),
                "mock PostgreSQL environment")
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        try:
            check(Order.objects.get(pk=options["order"]), ReconciliationRun.objects.get(pk=options["run"]))
        except (ObjectDoesNotExist, MultipleObjectsReturned, KeyError, TypeError) as exc:
            raise CommandError("Missing or ambiguous journey evidence") from exc
        self.stdout.write("MD13 synthetic journey verified. No release authority.")
