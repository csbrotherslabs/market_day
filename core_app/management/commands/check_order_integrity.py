"""Read-only MD4 discovery baseline for quiescent, migrated order data."""
from django.core.management import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Exists, F, OuterRef, Subquery

from core_app.models import Order, OrderItem, OrderTrackingEvent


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
