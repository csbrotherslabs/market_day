"""Read-only MD4 discovery baseline for quiescent, migrated order data."""
from django.core.management import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Exists, F, OuterRef, Subquery, Q

from core_app.models import CheckoutQuote, DeliveryEvidence, Order, OrderItem, OrderTrackingEvent
from core_app.quotations import quote_matches_order, snapshot_valid
from core_app.seller_orders import groups_consistent
from core_app.order_tracking import permitted, EXCEPTION_STATES


class Command(BaseCommand):
    help = "Report order structure and lifecycle evidence without repairing or certifying history."

    def handle(self, *args, **options):
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Unapplied migrations; qualify the migrated candidate.")

        keyed = Order.objects.filter(checkout_key__isnull=False)
        lines = OrderItem.objects.filter(order__checkout_key__isnull=False)
        statuses = [value for value, _ in Order.STATUS_CHOICES]
        stages = [value for value, _ in OrderItem._meta.get_field("seller_stage").choices]
        events = OrderTrackingEvent.objects.filter(order_id=OuterRef("pk"))
        summary = keyed.annotate(
            has_lines=Exists(OrderItem.objects.filter(order_id=OuterRef("pk"))),
            has_created=Exists(events.filter(status="CREATED")),
            latest_status=Subquery(events.order_by("-created_at", "-pk").values("status")[:1]),
        )
        errors = {
            "quoted orders without lines": summary.filter(has_lines=False).count(),
            "quoted orders without market": keyed.filter(market__isnull=True).count(),
            "duplicate quoted offer groups": lines.order_by().values("order_id", "product_id").annotate(
                count=Count("pk")).filter(count__gt=1).count(),
            "unknown quoted order statuses": keyed.exclude(status__in=statuses).count(),
            "unknown quoted seller stages": lines.exclude(seller_stage__in=stages).count(),
            "cancelled quoted lines retaining reservation": lines.filter(
                order__status="CANCELLED", reserved_qty__gt=0).count(),
        }
        reviews = {
            "historical orders without checkout key": Order.objects.filter(checkout_key__isnull=True).count(),
            "quoted orders without creation event": summary.filter(has_created=False).count(),
            "quoted orders without tracking events": summary.filter(latest_status__isnull=True).count(),
            "quoted orders with latest event differing from status": summary.filter(
                latest_status__isnull=False).exclude(latest_status=F("status")).count(),
            "lines with approved quantity above requested": OrderItem.objects.filter(qty_approved__gt=F("qty_requested")).count(),
            "quoted lines with current seller drift": lines.exclude(seller_id=F("product__seller_id")).count(),
        }
        observed = invalid_quotes = order_mismatches = 0
        for record in CheckoutQuote.objects.select_related("placed_order").prefetch_related(
                "placed_order__items").iterator(chunk_size=250):
            observed += 1
            if not snapshot_valid(record):
                invalid_quotes += 1
            order = getattr(record, "placed_order", None)
            if order is not None and not quote_matches_order(record, order):
                order_mismatches += 1
        errors["invalid durable quote snapshots"] = invalid_quotes
        errors["orders differing from durable quotes"] = order_mismatches
        unlinked = keyed.filter(checkout_quote__isnull=True).annotate(
            has_durable_quote=Exists(CheckoutQuote.objects.filter(pk=OuterRef("checkout_key"))))
        errors["keyed orders missing existing durable quote link"] = unlinked.filter(has_durable_quote=True).count()
        reviews["pre-durable keyed orders without quote evidence"] = unlinked.filter(has_durable_quote=False).count()
        decomposed = invalid_groups = 0
        for order in Order.objects.filter(seller_decomposition_version=1).select_related("checkout_quote").prefetch_related(
                "seller_orders", "items").iterator(chunk_size=250):
            decomposed += 1
            if not groups_consistent(order, list(order.seller_orders.all()), list(order.items.all()), quote=order.checkout_quote):
                invalid_groups += 1
        errors["inconsistent decomposed seller orders"] = invalid_groups
        errors["historical orders with unobserved seller groups"] = Order.objects.filter(
            seller_decomposition_version=0).filter(
                Q(seller_orders__isnull=False) | Q(items__seller_order__isnull=False)).distinct().count()
        reviews["orders predating seller decomposition"] = Order.objects.filter(seller_decomposition_version=0).count()
        observed_lifecycle = chain_errors = tracking_errors = review_errors = evidence_errors = 0
        observed_orders = Order.objects.select_related("qareport", "deliveryassignment").annotate(
            has_delivery_proof=Exists(DeliveryEvidence.objects.filter(assignment__order_id=OuterRef("pk")))
        ).prefetch_related("lifecycle_events__review", "tracking_events", "deliveryassignment__incidents")
        for order in observed_orders.iterator(chunk_size=250):
            history = list(order.lifecycle_events.all())
            if not history and order.lifecycle_version == 0 and order.lifecycle_revision == 0:
                continue
            observed_lifecycle += 1
            previous = None
            expected = 0 if order.lifecycle_version else 1
            valid = bool(history)
            for event in history:
                if event.revision != expected:
                    valid = False
                if event.revision == 0:
                    valid &= (event.action == "CREATE" and event.from_status == "" and event.to_status == "CREATED"
                              and order.lifecycle_version == 1)
                else:
                    valid &= (previous is None or event.from_status == previous) and permitted(
                        event.from_status, event.to_status, event.action, legacy=order.checkout_key is None)
                if getattr(event, "review", None) and (event.to_status not in EXCEPTION_STATES or not event.review.notes.strip()):
                    review_errors += 1
                previous = event.to_status
                expected += 1
            if not valid or not history or (history[-1].revision, previous) != (order.lifecycle_revision, order.status):
                chain_errors += 1
            # These retained records are required by the observed v1 workflow.
            # Reassignments can overwrite a dispatch, so assess historical
            # declines from retained incidents, not the current driver.
            if order.lifecycle_version:
                report = getattr(order, "qareport", None)
                assignment = getattr(order, "deliveryassignment", None)
                inspections = [e for e in history if e.action == "QA_INSPECT"]
                packed = [e for e in history if e.action == "QA_PACK"]
                delivered = [e for e in history if e.action == "DRIVER_DELIVER"]
                dispatches = [e for e in history if e.action == "DISPATCH"]
                driver_incidents = [e for e in history if e.action in ("DRIVER_DECLINE", "DRIVER_EXCEPTION")]
                valid_evidence = all(report and report.result == e.to_status.removeprefix("QA_")
                                     and report.qa_user_id == e.actor_id_snapshot for e in inspections)
                valid_evidence &= all(report and report.packed_at and report.packed_by_id == e.actor_id_snapshot
                                      for e in packed)
                if dispatches:
                    valid_evidence &= bool(assignment and assignment.assigned_at and
                                           assignment.dispatch_version == len(dispatches))
                if delivered:
                    valid_evidence &= bool(assignment and assignment.status == "COMPLETED"
                                           and assignment.driver_id == delivered[-1].actor_id_snapshot
                                           and assignment.picked_up_at and assignment.delivered_at
                                           and assignment.handoff_recipient in ("BUYER", "AUTHORIZED")
                                           and order.has_delivery_proof)
                if driver_incidents:
                    actual = list(assignment.incidents.all()) if assignment else []
                    expected_incidents = [(e.actor_id_snapshot, "DECLINED" if e.action == "DRIVER_DECLINE" else "EXCEPTION")
                                          for e in driver_incidents]
                    recorded_incidents = [(i.driver_id, i.kind) for i in sorted(actual, key=lambda i: i.dispatch_version)]
                    valid_evidence &= expected_incidents == recorded_incidents
                from core_app.procurement_handoff import ADMIT, AFTER, order_ready, no_spend_cancellation
                admissions = [event for event in history if event.action == ADMIT]
                if order.procurement_version:
                    from core_app.models import ProcurementHandoffAcceptance
                    if admissions or any(event.to_status in AFTER for event in history):
                        last = ProcurementHandoffAcceptance.objects.filter(
                            handoff__task__seller_order__order=order).order_by("-pk").first()
                        valid_evidence &= bool(len(admissions)==1 and last and
                            admissions[0].actor_id_snapshot==last.receiver_id and order_ready(order))
                    if order.status=="CANCELLED":
                        valid_evidence &= no_spend_cancellation(order)
                elif admissions:
                    valid_evidence = False
                if not valid_evidence:
                    evidence_errors += 1
            tracking = [event.status for event in reversed(list(order.tracking_events.all()))]
            projected = [event.to_status for event in history]
            if order.lifecycle_version and tracking != projected:
                tracking_errors += 1
            elif not order.lifecycle_version and projected and tracking[-len(projected):] != projected:
                tracking_errors += 1
        errors["inconsistent observed lifecycle chains"] = chain_errors
        errors["inconsistent observed tracking projections"] = tracking_errors
        errors["invalid exception acknowledgments"] = review_errors
        errors["missing or inconsistent retained fulfillment evidence"] = evidence_errors
        reviews["orders predating lifecycle evidence"] = Order.objects.filter(lifecycle_version=0).count()
        self.stdout.write(f"Observed lifecycle orders checked: {observed_lifecycle}")
        self.stdout.write(f"Decomposed master orders checked: {decomposed}")
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT COUNT(*) FROM pg_trigger
                    WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND tgtype = 19
                    AND tgrelid='core_app_checkoutquote'::regclass AND tgname='md4_checkout_quote_immutable'
                """)
                errors["missing durable quote immutability trigger"] = 1 - cursor.fetchone()[0]
                cursor.execute("""
                    SELECT COUNT(*) FROM pg_trigger
                    WHERE NOT tgisinternal AND tgenabled IN ('O','A')
                    AND ((tgtype=23 AND tgrelid='core_app_sellerorder'::regclass AND tgname='md4_seller_group_identity')
                      OR (tgtype=23 AND tgrelid='core_app_orderitem'::regclass AND tgname='md4_seller_line_membership')
                      OR (tgtype=19 AND tgrelid='core_app_order'::regclass AND tgname='md4_seller_order_version'))
                """)
                errors["missing seller decomposition guards"] = 3 - cursor.fetchone()[0]
                cursor.execute("""
                    SELECT COUNT(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A')
                    AND ((tgtype=23 AND tgrelid='core_app_orderlifecycleevent'::regclass AND tgname='md4_lifecycle_event')
                      OR (tgtype=19 AND tgrelid='core_app_order'::regclass AND tgname='md4_order_lifecycle')
                      OR (tgtype=19 AND tgrelid='core_app_orderitem'::regclass AND tgname='md4_order_line_terms')
                      OR (tgtype=23 AND tgrelid='core_app_orderexceptionreview'::regclass AND tgname='md4_exception_review'))
                """)
                errors["missing lifecycle guards"] = 4 - cursor.fetchone()[0]
        else:
            self.stdout.write("PostgreSQL quote immutability not certified on this backend.")
        self.stdout.write(f"Durable quotes checked: {observed}")
        self.stdout.write(f"Quoted orders: {keyed.count()}; quoted lines: {lines.count()}")
        for label, count in errors.items():
            self.stdout.write(f"{label}: {count}")
        self.stdout.write("Review-only findings (not historical certifications):")
        for label, count in reviews.items():
            self.stdout.write(f"{label}: {count}")
        self.stdout.write("Financial snapshots and stock history require check_marketplace_readiness separately.")
        if any(errors.values()):
            raise CommandError("Order structural checks failed. No data changed.")
        self.stdout.write("Order structural checks passed; review lifecycle findings separately. Production readiness not asserted.")
