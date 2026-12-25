"""Read-only MD3 release evidence; never a deployment or commercial policy decision."""
from decimal import Decimal
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Sum
from core_app.measurements import line_total, money
from core_app.models import Order, OrderItem


class Command(BaseCommand):
    help = "Reconcile marketplace structure, images, history and quoted order snapshots on quiescent migrated data."

    def add_arguments(self, parser):
        parser.add_argument("--require-complete-images", action="store_true")
        parser.add_argument("--require-postgresql", action="store_true")

    def handle(self, *args, **options):
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Unapplied migrations; qualify the migrated candidate.")
        failed = []
        for name in ("check_marketplace_integrity", "check_catalog_images", "check_price_history", "check_inventory_integrity"):
            self.stdout.write(f"--- {name} ---")
            kwargs = {"require_complete": options["require_complete_images"]} if name == "check_catalog_images" else {}
            try:
                call_command(name, stdout=self.stdout, **kwargs)
            except CommandError:
                failed.append(name)

        # checkout_key distinguishes signed-quote orders from historical orders
        # that may predate money/measurement snapshots. Never infer old prices
        # or use today's listing price, delivery fee or stock for reconciliation.
        orders = Order.objects.filter(checkout_key__isnull=False)
        summaries = orders.order_by("pk").annotate(lines=Count("items"), recorded_subtotal=Sum("items__line_total"))
        checked = order_errors = 0
        for order in summaries.iterator(chunk_size=1000):
            checked += 1
            try:
                valid = (order.lines > 0 and order.market_id is not None and
                         order.subtotal == money(order.recorded_subtotal) and
                         order.total == money(order.subtotal + money(order.delivery_fee)))
            except ValueError:
                valid = False
            if not valid:
                order_errors += 1
        checked_lines = line_errors = 0
        for row in OrderItem.objects.filter(order__checkout_key__isnull=False).values_list(
                "qty_requested", "unit_snapshot", "unit_price", "line_total").iterator(chunk_size=1000):
            checked_lines += 1
            qty, unit, price, recorded = row
            try:
                valid = qty > Decimal("0") and bool(unit.strip()) and recorded == line_total(price, qty)
            except ValueError:
                valid = False
            if not valid:
                line_errors += 1
        historical = Order.objects.filter(checkout_key__isnull=True).count()
        self.stdout.write(f"Quoted orders checked: {checked}; quoted lines checked: {checked_lines}; "
                          f"order total inconsistencies: {order_errors}; line snapshot inconsistencies: {line_errors}; "
                          f"historical orders without checkout key (not certified): {historical}")
        if order_errors or line_errors:
            failed.append("quoted order snapshots")

        # Names, table association, enablement and row-level BEFORE UPDATE/DELETE
        # protection. Existing behavioral regressions exercise the trigger bodies.
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT COUNT(*) FROM pg_trigger
                    WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND tgtype = 27
                    AND ((tgrelid='core_app_offerpriceevent'::regclass AND tgname='md3_price_event_immutable')
                      OR (tgrelid='core_app_stockmovement'::regclass AND tgname='md3_stock_movement_immutable'))
                """)
                triggers = cursor.fetchone()[0]
            self.stdout.write(f"PostgreSQL immutable commercial history triggers enabled: {triggers}/2")
            if triggers != 2:
                failed.append("commercial history triggers")
        else:
            self.stdout.write("PostgreSQL history trigger protection not certified on this database backend.")
            if options["require_postgresql"]:
                failed.append("PostgreSQL backend")

        if failed:
            raise CommandError("Commercial integrity checks failed: " + ", ".join(failed) + ". No data changed.")
        self.stdout.write("Marketplace commercial integrity passed. Review lifecycle and historical findings separately; production readiness not asserted.")
