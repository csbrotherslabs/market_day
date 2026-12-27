"""Positive MD13 spatial qualification. Only scripts/md13_spatial.sh's disposable database."""
from decimal import Decimal
import json

from django.conf import settings
from django.core.management import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils.timezone import now

from core_app.geo import Coordinate, distance_m
from core_app.management.commands.check_geospatial_integrity import spatial_index
from core_app.models import GeoLocation, Market, User
from core_app.postgis import nearby_prefilter


def uses_index(node):
    return node.get("Index Name") == "md7_location_geog_gist" or any(
        uses_index(child) for child in node.get("Plans", [])
    )


class Command(BaseCommand):
    help = "Exercise the actual MD7 prefilter on a temporary Ghana grid and roll back all rows."

    def handle(self, *args, **options):
        db = connection.settings_dict
        if (settings.DJANGO_ENV != "test" or connection.vendor != "postgresql"
                or (db["HOST"], db["PORT"], db["NAME"], db["USER"]) !=
                ("127.0.0.1", "55413", "md13_spatial", "md13_fixture")):
            raise CommandError("Disposable spatial database required")
        if not all(spatial_index()) or User.objects.exists() or GeoLocation.objects.exists():
            raise CommandError("Expected an indexed empty spatial fixture")
        center = Coordinate("5.55", "-0.2")
        radius = 500
        with transaction.atomic():
            market = Market.objects.create(name="Synthetic grid", city="Accra", region="Greater Accra",
                                           country_ref_id="GH")
            stamp = now()
            grid = [
                GeoLocation(kind="COLLECTION", market=market, country_id="GH", source="PIN",
                            label="Synthetic", confirmed_at=stamp,
                            latitude=center.latitude + Decimal(y) / 1000,
                            longitude=center.longitude + Decimal(x) / 1000)
                for x in range(-50, 50) for y in range(-50, 50)
            ]
            GeoLocation.objects.bulk_create(grid, batch_size=500)
            with connection.cursor() as cursor:
                cursor.execute("ANALYZE core_app_geolocation")
                cursor.execute("""SELECT ST_Distance('SRID=4326;POINT(-0.2 5.55)'::geography,
                                                      'SRID=4326;POINT(-0.2 5.56)'::geography)""")
                meters = cursor.fetchone()[0]
            if not 1105 < meters < 1107:
                raise CommandError("Unexpected spheroid distance")
            nearby = nearby_prefilter(GeoLocation.objects.all(), center, radius)
            node = json.loads(nearby.explain(format="JSON", analyze=True))[0]["Plan"]
            if not uses_index(node):
                raise CommandError("Planner did not use the location GiST index")

            def exact(rows):
                return {row.pk for row in rows
                        if distance_m(center, Coordinate(row.latitude, row.longitude)) <= radius}

            expected = exact(grid)
            if not expected or exact(nearby) != expected or len(nearby) >= len(grid):
                raise CommandError("Indexed candidates do not preserve the exact nearby result")
            transaction.set_rollback(True)
        if GeoLocation.objects.exists():
            raise CommandError("Spatial sample rollback failed")
        self.stdout.write(f"Spatial grid {len(grid)}, GiST candidates {len(nearby)}, exact {len(expected)}, "
                          f"geodesic {meters:.2f} m, rollback verified")
