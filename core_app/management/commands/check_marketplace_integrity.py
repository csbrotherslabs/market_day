"""Read-only aggregate MD3 marketplace migration preflight; no commercial changes."""
from decimal import Decimal
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, F, Q
from django.db.models.functions import Floor
from core_app.measurements import MAX_QUANTITY, RULES
from core_app.models import CatalogProduct, Market, Product


class Command(BaseCommand):
    help = "Report catalog, seller offer, pricing and stock integrity without exposing seller or product details."

    def handle(self, *args, **options):
        linked = Q(catalog__isnull=False)
        counted = ~Q(unit__in=("kg", "litre"))
        # Integrity violations are distinct from lifecycle states and legacy
        # cases that need explicit review. No mutation or automatic remediation.
        offer_counts = Product.objects.aggregate(
            total=Count("pk"),
            legacy_unmapped=Count("pk",filter=~linked),
            cross_owner_store=Count("pk",filter=Q(store__isnull=False) & ~Q(store__seller_id=F("seller_id"))),
            catalog_unit_mismatch=Count("pk",filter=linked & ~Q(unit=F("catalog__unit"))),
            catalog_category_mismatch=Count("pk",filter=linked & (Q(category__isnull=True) | ~Q(category_id=F("catalog__category_id")))),
            invalid_regular_price=Count("pk",filter=~Q(price__gte=0, price__lte=Decimal("99999999.99"))),
            invalid_discount=Count("pk",filter=Q(discount_price__isnull=False) & (Q(discount_price__lt=0) | Q(discount_price__gte=F("price")))),
            invalid_stock=Count("pk",filter=Q(available_qty__lt=0) | Q(available_qty__gt=MAX_QUANTITY)),
            fractional_counted_stock=Count("pk",filter=counted & ~Q(available_qty=Floor("available_qty"))),
            active_without_store=Count("pk",filter=Q(active=True,store__isnull=True)),
            active_without_market=Count("pk",filter=Q(active=True,store__isnull=False,store__market__isnull=True)),
            active_inactive_catalog=Count("pk",filter=Q(active=True,catalog__isnull=False) & (Q(catalog__active=False) | Q(catalog__category__active=False))),
            active_inactive_context=Count("pk",filter=Q(active=True) & (Q(store__active=False) | Q(store__market__active=False) | Q(seller__active=False) | Q(seller__user__is_active=False) | Q(category__active=False))),
            legacy_image_references=Count("pk",filter=~Q(image="")),
        )
        catalog_counts = CatalogProduct.objects.aggregate(
            catalog_total=Count("pk"),
            unsupported_catalog_unit=Count("pk",filter=~Q(unit__in=tuple(RULES))),
            approved_without_reference=Count("pk",filter=Q(image_approved=True,image="")),
            active_unapproved_image=Count("pk",filter=Q(active=True,image_approved=False)),
        )
        duplicate_groups = Product.objects.filter(active=True, catalog__isnull=False, store__isnull=False).values(
            "seller_id","store_id","catalog_id").annotate(offers=Count("pk")).filter(offers__gt=1).count()
        unclassified_markets = Market.objects.filter(active=True,country_ref__isnull=True).count()
        counts = {**offer_counts, **catalog_counts, "duplicate_active_offer_groups": duplicate_groups,
                  "active_markets_without_country_reference":unclassified_markets}
        for name,value in counts.items():
            self.stdout.write(f"{name.replace('_',' ')}: {value}")
        blocking = ("cross_owner_store","catalog_unit_mismatch","catalog_category_mismatch",
                    "invalid_regular_price","invalid_discount","invalid_stock","fractional_counted_stock",
                    "unsupported_catalog_unit","approved_without_reference")
        if any(counts[name] for name in blocking):
            raise CommandError("Marketplace integrity issues detected. Review locally; no records changed.")
        self.stdout.write("Marketplace structural integrity passed; review lifecycle, legacy and duplicate counts separately.")
        self.stdout.write("Image bytes, authorization, historical transactions and production readiness are not certified by this report.")
