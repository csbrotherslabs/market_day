"""Aggregate, read-only inventory movement and reservation reconciliation."""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Prefetch
from core_app.models import OrderItem, Product, StockMovement


class Command(BaseCommand):
    help = "Check observed stock movements and reservation lineage on quiescent data; never backfill or repair."

    def handle(self, *args, **options):
        movements = gaps = mismatches = reservation_errors = legacy = 0
        previous = None
        for event in StockMovement.objects.select_related("product").order_by("product_id", "revision").iterator(chunk_size=1000):
            movements += 1
            if previous is None or previous.product_id != event.product_id:
                if previous is not None:
                    mismatches += self.latest_mismatch(previous)
                if event.revision not in (0, 1):
                    gaps += 1
            elif (event.revision != previous.revision + 1 or event.before_qty != previous.after_qty or
                  event.unit != previous.unit or event.seller_id_snapshot != previous.seller_id_snapshot):
                gaps += 1
            previous = event
        if previous is not None:
            mismatches += self.latest_mismatch(previous)
        missing = Product.objects.filter(stock_revision__gt=0, stock_movements__isnull=True).count()
        untracked = Product.objects.filter(stock_revision=0, stock_movements__isnull=True).count()
        items = OrderItem.objects.select_related("order", "product__store").prefetch_related(
            Prefetch("stock_movements", queryset=StockMovement.objects.order_by("revision"), to_attr="observations"))
        for item in items.iterator(chunk_size=500):
            reserve = next((e for e in item.observations if e.kind == "RESERVE"), None)
            release = next((e for e in item.observations if e.kind in ("RELEASE", "LEGACY_RELEASE")), None)
            for event in item.observations:
                if (event.product_id != item.product_id or event.seller_id_snapshot != item.seller_id or
                        event.unit != item.unit_snapshot or event.market_id_snapshot != item.order.market_id):
                    reservation_errors += 1
            if reserve:
                amount = reserve.before_qty - reserve.after_qty
                if amount != item.qty_requested or (not release and item.reserved_qty != amount):
                    reservation_errors += 1
            elif item.reserved_qty > 0:
                legacy += 1
            if release:
                amount = release.after_qty - release.before_qty
                if (item.reserved_qty != 0 or item.order.status != "CANCELLED" or amount > item.qty_requested or
                        (reserve is None and release.kind != "LEGACY_RELEASE") or
                        (reserve is not None and (release.kind != "RELEASE" or amount != reserve.before_qty - reserve.after_qty
                         or release.revision <= reserve.revision or release.store_id_snapshot != reserve.store_id_snapshot))):
                    reservation_errors += 1
            if item.reserved_qty > 0 and item.order.status == "CANCELLED":
                reservation_errors += 1
            if item.reserved_qty > 0 and item.order.status not in ("CANCELLED", "DELIVERED"):
                product = item.product
                if (item.seller_id != product.seller_id or item.unit_snapshot != product.unit or
                        not product.store_id or product.store.market_id != item.order.market_id):
                    reservation_errors += 1
        self.stdout.write(f"Stock movements: {movements}; chain gaps: {gaps}; latest mismatches: {mismatches}; missing tracked history: {missing}; reservation inconsistencies: {reservation_errors}; untracked opening offers: {untracked}; legacy positive reservations without recorded reserve: {legacy}")
        if gaps or mismatches or missing or reservation_errors:
            raise CommandError("Inventory reconciliation failed; no data changed.")
        self.stdout.write("Inventory movement integrity passed; physical stock and untracked historical reservations are not independently certified.")

    @staticmethod
    def latest_mismatch(event):
        product = event.product
        return int((event.revision, event.after_qty, event.unit, event.seller_id_snapshot) !=
                   (product.stock_revision, product.available_qty, product.unit, product.seller_id))
