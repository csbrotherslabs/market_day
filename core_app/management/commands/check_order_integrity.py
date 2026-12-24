"""Read-only MD4 discovery baseline for quiescent, migrated order data."""
from django.core.management import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Exists, F, OuterRef, Subquery, Q

from core_app.models import CheckoutQuote, Order, OrderItem, OrderTrackingEvent
from core_app.quotations import quote_matches_order, snapshot_valid
from core_app.seller_orders import groups_consistent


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
