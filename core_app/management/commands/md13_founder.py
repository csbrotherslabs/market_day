"""Local synthetic operator console. No HTTP enrollment or outbound invitations."""
import json
import subprocess
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.utils.text import slugify

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings

from core_app import md13_founder as f
from core_app.management.commands.check_md13_infrastructure import check_archive
from core_app.md13_recovery import local, seed, verify
from core_app.models import CatalogProduct, Market, Order, Product, RoleGrant, User
from core_app.utils.catalog_images import candidate_bytes


def revision():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=settings.BASE_DIR, text=True).strip()


def inventory(archive):
    from .seed_marketplace_demo import _inventory
    _inventory()
    call_command("seed_product_catalog", stdout=StringIO())
    offers = Product.objects.filter(seller__user__username__startswith="md_demo_seller_")
    f.require(offers.count() == 48)
    for offer in offers:
        item = CatalogProduct.objects.get(code=slugify(offer.name.removeprefix("[DEMO] ")),
                                          category=offer.category, unit=offer.unit)
        offer.catalog = item
        offer.save(update_fields=["catalog"])
    # Exercise real storage and presentation without retaining temporary media references.
    with ZipFile(archive) as reviewed:
        for name in reviewed.namelist():
            item = CatalogProduct.objects.get(code=Path(name).stem)
            data = reviewed.read(name)
            item.image.save(Path(name).name, ContentFile(data), save=False)
            f.require(candidate_bytes(item) == data)
            item.image_approved = True
            for offer in item.offers.all():
                offer.catalog = item
                f.require(offer.approved_image == item.image)


def simulate(catalog):
    from core_app.tests.test_md13_journey import Journey, P1
    from core_app.communications.phone_identity import _key
    from core_app.communications.phone_crypto import normalize_phone

    f.require(not settings.MD13_EMERGENCY_STOP)
    f.require(catalog and Path(catalog).is_file() and Path(catalog).stat().st_size < 4000000)
    raw = Path(catalog).read_bytes()
    f.require(sha256(raw).hexdigest() == "9b18e6307528131d448260d075faf3df9303e4521564d4b56b62595a2d5c476b")
    f.require(check_archive(BytesIO(raw)) == 69 and not User.objects.exists()
              and not Order.objects.exists() and not f.Event.objects.exists())
    actor = User.objects.create_user("md13-operator", is_active=False)

    class InvitedJourney(Journey):
        def onboard(self):
            market = Market.objects.get(name="Cart market", city="Accra")
            market.name = "[DEMO] Makola"
            market.save(update_fields=["name"])
            run = f.start(actor, market, revision())
            invitation = f.issue(run, actor, _key(normalize_phone(P1)))
            session = token_urlsafe(32)
            f.bind(run, invitation, session)
            buyer = super().onboard(session)
            generation = f.redeem(run, session, buyer)
            self.membership = (run, buyer, session, generation, market.pk)
            f.authorize(*self.membership, "checkout")
            return buyer

        def deliver(self, order, inspector, release):
            f.authorize(*self.membership, "route")
            return super().deliver(order, inspector, release)

    seed(InvitedJourney)
    verify()
    inventory(BytesIO(raw))
    run = f.Event.objects.get(kind="opened").run
    f.contain(run, actor, "removed")
    for account in User.objects.all():
        if account.has_usable_password():
            account.set_unusable_password()
            account.save(update_fields=["password"])
    f.append(f.Event.objects.get(run=run, kind="opened"), "simulated")
    from .check_md13_integrity import check_guard, check_history
    check_guard()
    f.require(check_history(f.Event.objects.order_by("pk").iterator()) == 0)
    return dict(f.score(run), images=69, offers=Product.objects.count(),
                roles=sorted(set(RoleGrant.objects.values_list("role", flat=True))),
                accounts=User.objects.count(), synthetic=True, membership="removed")


class Command(BaseCommand):
    help = "Isolated MD13 founder simulation and sanitized scenario evidence register."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=["check", "simulate", "status", "record", "close"])
        parser.add_argument("--catalog-zip")
        parser.add_argument("--scenario", choices=f.SCENARIOS)
        parser.add_argument("--decision", choices=["passed", "defect", "fixed", "retested"])
        parser.add_argument("--severity", default="", choices=["P0", "P1", "P2", "P3"])
        parser.add_argument("--evidence-sha256", default="")

    def handle(self, *args, **opts):
        fdb = local()
        if (fdb["NAME"] != "md13_founder" or settings.DEBUG
                or settings.CELERY_BROKER_URL != "memory://" or settings.CELERY_RESULT_BACKEND != "cache+memory://"):
            raise CommandError("Disposable founder database required")
        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Apply migrations before rehearsal")
        from core_app.test_md12_operations import MOCK
        with TemporaryDirectory() as media, override_settings(
                **MOCK, ALLOWED_HOSTS=["testserver"], MEDIA_ROOT=media, MD13_REHEARSAL=True,
                EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend"):
            try:
                f.boundary()
                op = opts["operation"]
                if op == "check":
                    result = dict(admission=False, providers="mock", revision=revision(),
                                  empty=not User.objects.exists(), paused=settings.MD13_EMERGENCY_STOP)
                elif op == "simulate":
                    result = simulate(opts["catalog_zip"])
                else:
                    root = f.Event.objects.get(kind="opened")
                    if op == "record":
                        f.require(not subprocess.check_output(
                            ["git", "status", "--porcelain"], cwd=settings.BASE_DIR))
                        f.require(opts["scenario"] and opts["decision"] and root.reference == revision()
                                  and f.Event.objects.filter(run=root.run, kind="simulated").exists())
                        f.record(root.run, root.actor, opts["scenario"], opts["decision"],
                                 opts["evidence_sha256"], opts["severity"])
                    elif op == "close":
                        f.contain(root.run, root.actor, "closed")
                    result = f.score(root.run)
            except (PermissionDenied, f.Event.DoesNotExist) as exc:
                raise CommandError("Rehearsal unavailable or invalid transition") from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
