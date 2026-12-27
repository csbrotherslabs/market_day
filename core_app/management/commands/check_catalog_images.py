"""Inspect only approved image files; never approve, upload or mutate."""
from django.core.management.base import BaseCommand, CommandError
from core_app.models import CatalogProduct
from core_app.utils.catalog_images import candidate_bytes


class Command(BaseCommand):
    help = "Verify approved catalog image references and WebP bytes without modifying records."

    def add_arguments(self, parser):
        parser.add_argument("--require-complete", action="store_true",
                            help="Also require every active catalog identity to have an approved image.")

    def handle(self, *args, **options):
        approved = valid = invalid = 0
        for product in CatalogProduct.objects.filter(image_approved=True).iterator():
            approved += 1
            try:
                candidate_bytes(product)
            except ValueError:
                invalid += 1
            else:
                valid += 1
        missing = CatalogProduct.objects.filter(active=True, image_approved=False).count()
        self.stdout.write(f"Approved images: {approved}; valid: {valid}; invalid: {invalid}; active unapproved: {missing}")
        if invalid or (options["require_complete"] and missing):
            raise CommandError("Catalog image checks failed. Review the library; no records changed.")
        self.stdout.write("Approved image integrity passed; unapproved entries continue to use fallback artwork.")
