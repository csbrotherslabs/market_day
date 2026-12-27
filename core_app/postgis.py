from django.db import connection
from django.db.models import BooleanField
from django.db.models.expressions import RawSQL
from django.core.exceptions import ImproperlyConfigured


def nearby_prefilter(qs, point, radius_m):
    if connection.vendor != "postgresql":
        raise ImproperlyConfigured("MD7 PostGIS requires PostgreSQL.")
    # Same expression as the optional GiST index. A conservative margin avoids
    # differing sphere/spheroid edge decisions; exact Python filtering follows.
    return qs.annotate(md7_near=RawSQL(
        "ST_DWithin(ST_SetSRID(ST_MakePoint(longitude::float8, latitude::float8),4326)::geography,"
        "ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,%s,false)",
        (float(point.longitude),float(point.latitude),radius_m+100),output_field=BooleanField()
    )).filter(md7_near=True)
