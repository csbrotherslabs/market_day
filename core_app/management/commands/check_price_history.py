"""Read-only, aggregate reconciliation of tracked offer pricing events."""
from django.core.management.base import BaseCommand, CommandError
from core_app.models import OfferPriceEvent, Product


class Command(BaseCommand):
    help = "Check observed price history continuity and latest offer state; no historical backfill."

    def handle(self, *args, **options):
        events = gaps = mismatches = 0
        previous = None
        rows = OfferPriceEvent.objects.select_related("product").order_by("product_id", "revision")
        for event in rows.iterator(chunk_size=1000):
            events += 1
            if previous is None or previous.product_id != event.product_id:
                if previous is not None:
                    mismatches += self.latest_mismatch(previous)
                if event.revision not in (0, 1):
                    gaps += 1
            elif (event.revision != previous.revision + 1 or
                  (event.before_price, event.before_discount) != (previous.after_price, previous.after_discount) or
                  (event.seller_id_snapshot, event.unit, event.currency) !=
                  (previous.seller_id_snapshot, previous.unit, previous.currency)):
                gaps += 1
            previous = event
        if previous is not None:
            mismatches += self.latest_mismatch(previous)
        missing = Product.objects.filter(price_revision__gt=0, price_events__isnull=True).count()
        untracked = Product.objects.filter(price_revision=0, price_events__isnull=True).count()
        self.stdout.write(f"Price observations: {events}; chain gaps: {gaps}; latest mismatches: {mismatches}; missing tracked history: {missing}; untracked opening offers: {untracked}")
        if gaps or mismatches or missing:
            raise CommandError("Price history reconciliation failed; no data changed.")
        self.stdout.write("Observed price history integrity passed. Untracked openings are not historical observations.")

    @staticmethod
    def latest_mismatch(event):
        product = event.product
        return int((event.revision, event.after_price, event.after_discount, event.seller_id_snapshot, event.unit) !=
                   (product.price_revision, product.price, product.discount_price, product.seller_id, product.unit))
