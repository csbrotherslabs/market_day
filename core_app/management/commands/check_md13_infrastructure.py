"""Read-only mandatory checks. A pass cannot enable alpha or approve release."""
import re
import zipfile
from types import SimpleNamespace

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils.text import slugify
from PIL import __version__

from core_app.utils.catalog_images import candidate_bytes
from .seed_product_catalog import GROUPS


def check_archive(path):
    expected = {f"{'fruits' if group == 'Fruit' else slugify(group)}/{slugify(item)}.webp"
                for group, items in GROUPS.items() for item in items.split("|")}
    with zipfile.ZipFile(path) as archive:
        if len(archive.namelist()) != len(expected) or set(archive.namelist()) != expected:
            raise CommandError("Catalog identities differ from the reviewed manifest")
        for name in expected:
            with archive.open(name) as member:
                candidate_bytes(SimpleNamespace(image=ContentFile(member.read(40001))))
    return len(expected)


class Command(BaseCommand):
    help = "Check MD13 release prerequisites without granting admission."

    def add_arguments(self, parser):
        parser.add_argument("--catalog-zip", required=True)

    def handle(self, *args, **options):
        failures = []
        if settings.DJANGO_ENV != "alpha":
            failures.append("closed alpha profile")
        version = re.fullmatch(r"13\.([0-9]+)\.[0-9]+", __version__)
        if not version or int(version[1]) < 1:
            failures.append("Pillow patch level")
        try:
            count = check_archive(options["catalog_zip"])
            self.stdout.write(f"Catalog WebP checks passed: {count}")
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, CommandError):
            failures.append("catalog archive")
        try:
            call_command("check_geospatial_integrity", require_postgresql=True, require_postgis=True)
        except CommandError:
            failures.append("strict spatial integrity")
        else:
            with connection.cursor() as cursor:
                cursor.execute("""SELECT ST_Distance('SRID=4326;POINT(-0.2 5.55)'::geography,
                                  'SRID=4326;POINT(-0.2 5.56)'::geography)""")
                if not 1105 < cursor.fetchone()[0] < 1107:
                    failures.append("geodesic distance")
        if failures:
            raise CommandError("Blocked: " + ", ".join(failures))
        self.stdout.write("Prerequisites passed. Admission remains closed. Audit and G still required.")
