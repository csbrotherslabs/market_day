"""Explicit local operator setup; no automatic extension installation."""
from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from django.db import connection


class Command(BaseCommand):
    help = "Qualify optional MD7 PostGIS support; --apply creates the location expression index."
    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **opts):
        if connection.vendor != "postgresql" or settings.DJANGO_ENV not in ("development","test"):
            raise CommandError("Development PostgreSQL required.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT extversion FROM pg_extension WHERE extname='postgis'")
            extension = cursor.fetchone()
            if not extension:
                raise CommandError("PostGIS must be installed and enabled by the database administrator.")
            if opts["apply"]:
                cursor.execute("CREATE INDEX IF NOT EXISTS md7_location_geog_gist ON core_app_geolocation USING gist "
                    "((ST_SetSRID(ST_MakePoint(longitude::float8, latitude::float8),4326)::geography))")
            cursor.execute("SELECT to_regclass('md7_location_geog_gist')")
            self.stdout.write(f"PostGIS {extension[0]}; index present: {bool(cursor.fetchone()[0])}.")
        self.stdout.write("Spatial performance and production activation remain unqualified.")
