"""Read-only, privacy-safe MD7 retained geographic evidence checks."""
from collections import Counter
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from core_app.geo import Coordinate, decimal_value, normalized_text
from core_app.delivery_zones import valid_destination, legacy_address, MAX_ZONES
from core_app.models import GeoLocation, DeliveryZone, MapUsageDay, Order, CheckoutQuote
from core_app.quotations import snapshot_valid

DESTINATION_GUARD = ("core_app_order", "md7_destination_guard", "md7_destination_guard", 31, False)
TEXT_FIELDS = (("label",100),("region",120),("district",120),("city",120),("community",120),
               ("address",255),("landmark",255),("digital_address",40),("instructions",500))


def preflight(require_postgresql):
    if require_postgresql and connection.vendor != "postgresql":
        raise CommandError("PostgreSQL required.")
    executor = MigrationExecutor(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise CommandError("Apply pending migrations before checking logistics evidence.")


def enabled_guards():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT c.relname,t.tgname,p.proname,t.tgtype,t.tgdeferrable AND t.tginitdeferred
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE NOT t.tgisinternal AND t.tgenabled IN ('O','A')
              AND n.nspname=ANY(current_schemas(false)) AND t.tgname LIKE 'md7%%'
        """)
        return set(cursor.fetchall())


def spatial_index():
    if connection.vendor != "postgresql":
        return False, False
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='postgis')")
        extension = cursor.fetchone()[0]
        cursor.execute("""
          SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i
          WHERE i.indexrelid=to_regclass('md7_location_geog_gist')
            AND i.indrelid=to_regclass('core_app_geolocation') AND i.indisvalid AND i.indisready
        """)
        row = cursor.fetchone()
        definition = row[0].lower() if row else ""
        return extension, all(word in definition for word in ("using gist", "st_makepoint", "st_setsrid", "4326", "geography", "longitude", "latitude"))


def location_valid(row):
    try:
        Coordinate(row.latitude, row.longitude)
        scope = (bool(row.owner_id), bool(row.store_id), bool(row.market_id))
        expected = {"BUYER":(True,False,False), "STORE":(False,True,False),
                    "MARKET":(False,False,True), "COLLECTION":(False,False,True),
                    "QA":(False,False,True), "HUB":(False,False,True)}
        market = row.market if row.market_id else row.store.market if row.store_id else None
        return (scope == expected.get(row.kind) and (not row.is_default or row.kind=="BUYER")
                and row.revision >= 1 and timezone.is_aware(row.confirmed_at)
                and row.source in GeoLocation.Source.values
                and (row.accuracy_m is None or (row.source=="GPS" and
                     decimal_value(row.accuracy_m,0,99999999,".01")==row.accuracy_m))
                and (market is None or market.country_ref_id==row.country_id)
                and all(normalized_text(getattr(row,k), n, required=k=="label")==getattr(row,k) for k,n in TEXT_FIELDS))
    except (ValidationError, ValueError, TypeError, AttributeError, ArithmeticError):
        return False


def zone_valid(row):
    try:
        Coordinate(row.latitude,row.longitude)
        return (row.market.country_ref_id=="GH" and row.revision>=1
                and 100<=row.radius_m<=100000 and 1<=row.max_accuracy_m<=1000
                and normalized_text(row.label,100,required=True)==row.label)
    except (ValidationError, ValueError, TypeError, ArithmeticError):
        return False


def current_reference(data, buyer_id, locations, zones):
    """Compare current same-version evidence; deletion/revision changes are review-only."""
    loc = locations.get(data["location_id"])
    zone = zones.get(data["zone_id"])
    drift = not loc or not zone or loc.revision!=data["location_revision"] or zone.revision!=data["zone_revision"]
    if loc and (loc.owner_id!=buyer_id or loc.kind!="BUYER" or loc.revision<data["location_revision"]):
        return False, drift
    if zone and (zone.market_id!=data["market_id"] or zone.revision<data["zone_revision"]):
        return False, drift
    if loc and loc.revision==data["location_revision"]:
        if (loc.country_id!=data["country"] or Coordinate(loc.latitude,loc.longitude)!=Coordinate(data["latitude"],data["longitude"])
            or loc.source!=data["source"] or loc.confirmed_at.isoformat()!=data["confirmed_at"]
            or (str(loc.accuracy_m) if loc.accuracy_m is not None else None)!=data["accuracy_m"]
            or any(getattr(loc,k)!=data[k] for k,_ in TEXT_FIELDS)):
            return False, drift
    if zone and zone.revision==data["zone_revision"]:
        if (Coordinate(zone.latitude,zone.longitude)!=Coordinate(data["zone_latitude"],data["zone_longitude"])
            or zone.radius_m!=data["radius_m"] or zone.max_accuracy_m!=data["max_accuracy_m"] or not zone.active):
            return False, drift
    return True, drift


class Command(BaseCommand):
    help = "Check retained geo references, destination evidence, mapping counters and database guards."
    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql", action="store_true")
        parser.add_argument("--require-postgis", action="store_true")

    def handle(self, *args, **opts):
        preflight(opts["require_postgresql"])
        locations = {r.pk:r for r in GeoLocation.objects.select_related("store__market","market").iterator()}
        zones = {r.pk:r for r in DeliveryZone.objects.select_related("market").iterator()}
        errors = Counter()
        review = Counter()
        errors["invalid locations"] = sum(not location_valid(r) for r in locations.values())
        errors["invalid zones"] = sum(not zone_valid(r) for r in zones.values())
        errors["markets over zone limit"] = sum(n>MAX_ZONES for n in Counter(r.market_id for r in zones.values()).values())
        for kind, key in (("BUYER","owner_id"),("STORE","store_id"),("MARKET","market_id")):
            rows = (r for r in locations.values() if r.kind==kind and (kind!="BUYER" or r.is_default))
            errors["duplicate location scopes"] += sum(n>1 for n in Counter(getattr(r,key) for r in rows).values())
        review["GPS locations without accuracy"] = sum(r.source=="GPS" and r.accuracy_m is None for r in locations.values())
        days = {}
        for r in MapUsageDay.objects.iterator():
            days.setdefault(r.day,{})[r.endpoint]=r.attempts
        errors["invalid mapping counter days"] = sum(set(d)-{"all","directions","geocoding"} != set() or
            d.get("all",0)!=d.get("directions",0)+d.get("geocoding",0) for d in days.values())
        quotes = 0
        for q in CheckoutQuote.objects.iterator():
            data = q.snapshot.get("destination") if isinstance(q.snapshot,dict) else None
            if data is None: continue
            quotes += 1
            if not snapshot_valid(q):
                errors["invalid geographic quotes"] += 1
                continue
            ok, drift = current_reference(data,q.buyer_id,locations,zones)
            errors["inconsistent quote references"] += not ok
            review["historical quote reference drift"] += drift
        orders = 0
        for order in Order.objects.select_related("checkout_quote").iterator():
            data = order.destination_snapshot
            if data is None:
                review["orders without geographic evidence"] += 1
                if order.checkout_quote_id and isinstance(order.checkout_quote.snapshot,dict) and order.checkout_quote.snapshot.get("destination") is not None:
                    errors["invalid geographic orders"] += 1
                continue
            orders += 1
            if (not valid_destination(data,order.market_id) or not order.checkout_quote_id or
                not isinstance(order.checkout_quote.snapshot,dict) or
                order.checkout_quote.snapshot.get("destination")!=data or
                (order.delivery_address,order.delivery_landmark)!=legacy_address(data)):
                errors["invalid geographic orders"] += 1
                continue
            ok, drift = current_reference(data,order.buyer_id,locations,zones)
            errors["inconsistent order references"] += not ok
            review["historical order reference drift"] += drift
        if connection.vendor=="postgresql":
            errors["missing destination guard"] = int(DESTINATION_GUARD not in enabled_guards())
        extension,index = spatial_index()
        self.stdout.write(f"Locations: {len(locations)}; zones: {len(zones)}; geographic quotes: {quotes}; geographic orders: {orders}; mapping usage days: {len(days)}.")
        self.stdout.write(f"PostGIS extension present: {int(extension)}; qualified index present: {int(index)}.")
        if opts["require_postgis"] or settings.MD7_POSTGIS_ENABLED:
            errors["missing required spatial infrastructure"] = int(not (extension and index))
        for key,n in sorted(errors.items()): self.stdout.write(f"{key}: {n}")
        for key,n in sorted(review.items()): self.stdout.write(f"Review only — {key}: {n}")
        if any(errors.values()):
            raise CommandError("Geospatial integrity failed. No data changed.")
        self.stdout.write("Retained geographic integrity passed. Physical addresses, road coverage, provider usage invoices and GPS are not certified.")
