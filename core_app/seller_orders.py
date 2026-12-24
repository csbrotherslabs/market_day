"""Transactional seller groups and safe consistency checks; caller locks the master order."""
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from core_app.measurements import money
from core_app.models import SellerOrder
from core_app.order_tracking import set_order_status
from core_app.quotations import snapshot_valid
from core_app.services import record_audit

DECOMPOSITION_VERSION = 1
OPEN = ("CREATED", "SELLER_CONFIRMED")
AFTER_HANDOFF = ("QA_PENDING", "QA_APPROVED", "QA_PARTIAL", "QA_REJECTED",
                 "DRIVER_PENDING_ASSIGNMENT", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED")
INCONSISTENT = "Seller order records are inconsistent. Contact operations."


def create_groups(order, snapshot):
    """Derive groups once from the accepted, revalidated quote in checkout transaction."""
    totals = defaultdict(lambda: Decimal("0"))
    for row in snapshot["lines"]:
        totals[row["seller_id"]] += Decimal(row["line_total"])
    if not totals or money(sum(totals.values(), Decimal("0"))) != order.subtotal:
        raise ValueError(INCONSISTENT)
    groups = SellerOrder.objects.bulk_create([
        SellerOrder(order=order, seller_id=seller_id, subtotal=money(total))
        for seller_id, total in sorted(totals.items())
    ])
    return {group.seller_id: group for group in groups}


def aggregate_status(groups, *, procurement_version=0):
    if all(group.stage == "READY" for group in groups):
        return "SELLER_CONFIRMED" if procurement_version else "QA_PENDING"
    if all(group.stage in ("CONFIRMED", "READY") for group in groups):
        return "SELLER_CONFIRMED"
    return "CREATED"


def groups_consistent(order, groups, lines, *, quote=None):
    """Validate recorded ownership, immutable quoted value and observed store identity."""
    if order.seller_decomposition_version == 0:
        return not groups and all(line.seller_order_id is None for line in lines)
    if order.seller_decomposition_version != DECOMPOSITION_VERSION or not groups or not lines:
        return False
    try:
        quote = quote if quote is not None else order.checkout_quote
        if (quote is None or quote.pk != order.checkout_key or quote.buyer_id != order.buyer_id or
                not snapshot_valid(quote) or
                (order.subtotal, order.delivery_fee, order.total) != tuple(
                    Decimal(quote.snapshot[field]) for field in ("subtotal", "delivery_fee", "total"))):
            return False
        expected = {row["offer_id"]: row for row in quote.snapshot["lines"]}
        if {row["market_id"] for row in expected.values()} != {order.market_id}:
            return False
        if len(expected) != len(lines):
            return False
        by_id = {group.pk: group for group in groups}
        if len({group.seller_id for group in groups}) != len(groups):
            return False
        grouped = defaultdict(list)
        seen = set()
        for line in lines:
            group = by_id.get(line.seller_order_id)
            row = expected.get(line.product_id)
            if (group is None or row is None or line.product_id in seen or group.order_id != order.pk or
                    line.order_id != order.pk or line.seller_id != group.seller_id or
                    line.seller_id != row["seller_id"] or line.store_id_snapshot != row["store_id"] or
                    line.store_name_snapshot != row["store_name"] or line.product_name_snapshot != row["product_name"] or
                    (line.unit_snapshot, line.qty_requested, line.unit_price, line.line_total) != (
                        row["unit"], Decimal(row["quantity"]), Decimal(row["unit_price"]), Decimal(row["line_total"])) or
                    (group.stage != "CANCELLED" and line.seller_stage != group.stage)):
                return False
            seen.add(line.product_id)
            grouped[group.pk].append(line)
        if set(grouped) != set(by_id):
            return False
        for group in groups:
            if group.stage not in dict(SellerOrder.STAGES) or group.subtotal != money(sum(
                    (line.line_total for line in grouped[group.pk]), Decimal("0"))):
                return False
        if money(sum((group.subtotal for group in groups), Decimal("0"))) != order.subtotal:
            return False
        if order.status == "CANCELLED":
            return all(group.stage == "CANCELLED" for group in groups)
        if any(group.stage == "CANCELLED" for group in groups):
            return False
        if order.status in OPEN:
            return aggregate_status(groups, procurement_version=order.procurement_version) == order.status
        if order.status in AFTER_HANDOFF:
            return aggregate_status(groups) == "QA_PENDING"
        # Operations may dispute before or after QA; do not invent preparation.
        return order.status == "DISPUTED"
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return False


def locked_groups(order):
    groups = list(order.seller_orders.select_for_update().order_by("seller_id", "pk"))
    lines = list(order.items.order_by("pk"))
    if not groups_consistent(order, groups, lines):
        raise ValueError(INCONSISTENT)
    return groups


def transition_group(order, seller, action, actor):
    groups = locked_groups(order)
    group = next((group for group in groups if group.seller_id == seller.pk), None)
    if group is None:
        raise ValueError("Order not available to this seller.")
    if order.status == "CANCELLED":
        raise ValueError("Order is no longer awaiting seller action.")
    if action == "confirm" and group.stage in ("CONFIRMED", "READY"):
        return False
    if action == "qa_pending" and group.stage == "READY":
        return False
    if order.status not in OPEN:
        raise ValueError("Order is no longer awaiting seller action.")
    if action == "confirm" and group.stage == "PENDING":
        group.stage = "CONFIRMED"
        group.confirmed_at = timezone.now()
        fields = ["stage", "confirmed_at"]
    elif action == "qa_pending" and group.stage == "CONFIRMED":
        group.stage = "READY"
        group.ready_at = timezone.now()
        fields = ["stage", "ready_at"]
    elif action == "qa_pending":
        raise ValueError("Confirm your products first.")
    else:
        raise ValueError("Invalid seller action.")
    group.save(update_fields=fields)
    group.items.filter(seller_id=seller.pk, order_id=order.pk).update(seller_stage=group.stage)
    record_audit(actor, "order.seller." + group.stage.lower(), group)
    set_order_status(order, aggregate_status(groups, procurement_version=order.procurement_version), action="SELLER_PREPARE", actor=actor)
    return True


def cancel_groups(order, groups, actor):
    """Only the existing master pre-QA cancellation may cancel groups."""
    now = timezone.now()
    for group in groups:
        group.stage = "CANCELLED"
        group.cancelled_at = now
        group.save(update_fields=["stage", "cancelled_at"])
        record_audit(actor, "order.seller.cancelled", group)
