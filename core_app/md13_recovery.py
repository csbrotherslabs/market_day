"""Bounded, synthetic-only recovery exercise. No arbitrary archive or restore target."""
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from zipfile import ZipFile

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.management import call_command, CommandError
from django.db import connection, transaction
from psycopg import sql

from core_app.management.commands.check_md13_infrastructure import check_archive

MAX_BYTES = 64 * 1024 * 1024
KEYS = ("MD8_PHONE_ENCRYPTION_KEY", "MD8_PHONE_INDEX_KEY", "MD8_OTP_KEY",
        "MD8_WEBHOOK_KEY", "MD8_SUPPORT_KEY", "MD11_CONTEXT_KEY")


def require(ok, stage):
    if not ok:
        raise CommandError("Recovery blocked at " + stage)


def local():
    db = connection.settings_dict
    require(settings.DJANGO_ENV == "test" and connection.vendor == "postgresql"
            and db["HOST"] == "127.0.0.1" and db["USER"] == "md13_fixture"
            and db["PORT"] == "57413", "local fixture boundary")
    return db


def seed(journey_type=None):
    from core_app.tests.test_md13_journey import Journey
    from core_app.test_md10_briefings import EditionFixture
    from core_app.test_md12_tasks import Plan

    journey = (journey_type or Journey)("test_funded_journey")
    from django.test import Client
    journey.client = Client()
    edition = EditionFixture()
    try:
        journey.setUp()
        journey.test_funded_journey()
        plan = Plan()
        plan.setUp()
        plan.pending()
        edition.setUp()
        edition.issue()
    finally:
        edition.doCleanups()
        journey.doCleanups()


def verify():
    from core_app import models as m
    from core_app.communications.phone_crypto import open_seal, fingerprint
    from core_app.lumi.context import retrieve
    for model in (m.User, m.RoleGrant, m.Order, m.StockMovement, m.ProcurementReceipt,
                  m.InspectionSubmission, m.PackageRelease, m.DeliveryEvidence, m.LedgerJournal,
                  m.PriceObservation, m.MorningDigest, m.LumiTaskEvent):
        require(model.objects.exists(), model.__name__)
    claim = m.PhoneIdentity.objects.get(method="MOCK_OTP")
    phone = open_seal(claim.encrypted_phone, settings.MD8_PHONE_ENCRYPTION_KEY)
    require(fingerprint(phone, settings.MD8_PHONE_INDEX_KEY) == claim.phone_key, "phone key")
    event = m.LumiTaskEvent.objects.latest("sequence")
    require(event.state == "awaiting_confirmation", "pending approval")
    retrieve(event.actor, "pwa", event.conversation)
    call_command("check_md13_journey", order=m.Order.objects.get(status="DELIVERED").pk,
                 run=m.ReconciliationRun.objects.get().pk, stdout=StringIO())
    call_command("check_ledger_integrity", stdout=StringIO())
    call_command("check_reconciliation_integrity", stdout=StringIO())


def canonical(definition):
    # PostgreSQL 16 reloads varchar[]::text[] as individually cast literals.
    literal = r"'(?:[^']|'')*'::character varying"
    return re.sub(r"\(ARRAY\[(" + literal + r"(?:, " + literal + r")*)\]\)::text\[\]",
                  lambda match: "ARRAY[" + re.sub(literal, r"(\g<0>)::text", match[1]) + "]",
                  definition)


def snapshot(database=None):
    """Compare every public table and operational trigger, index and constraint."""
    db = connection if database is None else database
    tables = {}
    with db.cursor() as cur:
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")
        for name, in cur.fetchall():
            digest = sha256()
            with db.chunked_cursor() as stream:
                stream.execute(sql.SQL("SELECT row_to_json(t)::text FROM public.{} t ORDER BY 1")
                               .format(sql.Identifier(name)))
                for row, in stream:
                    digest.update(row.encode() + b"\n")
            tables[name] = digest.hexdigest()
        cur.execute("""
            SELECT tgrelid::regclass::text, pg_get_triggerdef(oid), tgenabled::text
              FROM pg_trigger WHERE NOT tgisinternal
            UNION ALL SELECT DISTINCT tgfoid::regprocedure::text, pg_get_functiondef(tgfoid), 'function'
              FROM pg_trigger WHERE NOT tgisinternal
            UNION ALL SELECT conrelid::regclass::text, pg_get_constraintdef(oid), convalidated::text
              FROM pg_constraint WHERE connamespace='public'::regnamespace
            UNION ALL SELECT tablename,indexdef,indexname FROM pg_indexes WHERE schemaname='public'
            UNION ALL SELECT sequencename,'sequence',last_value::text FROM pg_sequences WHERE schemaname='public'
            ORDER BY 1,2,3""")
        guards = sorted((name, canonical(expr), state) for name, expr, state in cur.fetchall())
    require(any("md12_immutable" in row[1] for row in guards), "immutable history")
    return {"tables": tables, "schema": sha256(json.dumps(guards).encode()).hexdigest(),
            "objects": len(guards)}


def child():
    from django.test import override_settings
    from core_app.test_md12_operations import MOCK
    db = local()
    require(re.fullmatch("md13_(seed|restore)_[a-f0-9]{32}", db["NAME"]), "fixture name")
    config = MOCK | {key: os.environ[key] for key in KEYS}
    with override_settings(**config, ALLOWED_HOSTS=["testserver"], MEDIA_ROOT=os.environ["DRILL_MEDIA"]):
        if db["NAME"].startswith("md13_seed_"):
            for migration in ("0057", "0059"):
                call_command("migrate", "core_app", migration, interactive=False, stdout=StringIO())
            seed()
        else:
            try:
                with transaction.atomic():
                    call_command("migrate", "core_app", "0057", interactive=False, stdout=StringIO())
            except RuntimeError as exc:
                if str(exc) != "Retain Lumi evidence":
                    raise
            else:
                raise CommandError("Populated downgrade unexpectedly succeeded")
            call_command("migrate", check_unapplied=True, interactive=False, stdout=StringIO())
        verify()
        print(json.dumps(snapshot(), sort_keys=True))


def seal(key, database, media, metadata):
    require(len(database) + len(media) <= MAX_BYTES, "fixture size")
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("database.dump", database)
        archive.writestr("catalog.zip", media)
        archive.writestr("manifest.json", json.dumps(metadata, sort_keys=True))
    return Fernet(key).encrypt(stream.getvalue())


def unpack(key, encrypted, expected):
    with ZipFile(BytesIO(Fernet(key).decrypt(encrypted))) as archive:
        require(json.loads(archive.read("manifest.json")) == expected, "manifest")
        db, media = archive.read("database.dump"), archive.read("catalog.zip")
        require(sha256(db).hexdigest() == expected["database"]
                and sha256(media).hexdigest() == expected["media"], "archive digests")
        return db, media


def rehearse(catalog):
    import psycopg
    db = local()
    require(db["NAME"] == "md13_source", "empty fixture database")
    require(connection.introspection.table_names(), "migrations")
    from core_app.models import User, Order
    require(not User.objects.exists() and not Order.objects.exists(), "empty template")
    version = connection.pg_version
    connection.close()
    path = Path(catalog)
    require(path.is_file() and path.stat().st_size <= MAX_BYTES, "catalog size")
    media = path.read_bytes()
    require(check_archive(BytesIO(media)) == 69, "catalog")
    token = uuid4().hex
    seed_db, target = "md13_seed_" + token, "md13_restore_" + token
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "HOME") if k in os.environ}
    env.update(DJANGO_ENV="test", DJANGO_SECRET_KEY=os.urandom(32).hex(), POSTGRES_USER=db["USER"],
               POSTGRES_HOST=db["HOST"], POSTGRES_PORT=db["PORT"], POSTGRES_PASSWORD=db["PASSWORD"],
               STAFF_MFA_KEY=Fernet.generate_key().decode(), MD9_WEBHOOK_KEY=os.urandom(32).hex(),
               PGUSER=db["USER"], PGHOST=db["HOST"], PGPORT=db["PORT"], PGPASSWORD=db["PASSWORD"],
               CELERY_BROKER_URL="memory://", CELERY_RESULT_BACKEND="cache+memory://",
               EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
               **{k: Fernet.generate_key().decode() for k in KEYS})

    def run(args, name, payload=None):
        result = subprocess.run(args, env=dict(env, POSTGRES_DB=name), input=payload,
                                capture_output=True, timeout=240, cwd=settings.BASE_DIR)
        require(result.returncode == 0, args[0].split("/")[-1] + " " + name.split("_")[1])
        return result.stdout

    def inspect(name):
        command = [sys.executable, "manage.py", "shell", "-c", "from core_app.md13_recovery import child; child()"]
        return json.loads(run(command, name).splitlines()[-1])

    created = []
    with tempfile.TemporaryDirectory() as folder, psycopg.connect(
            host=db["HOST"], port=db["PORT"], user=db["USER"], password=db["PASSWORD"],
            dbname="postgres", autocommit=True) as admin:
        env["DRILL_MEDIA"] = folder
        try:
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE md13_source").format(sql.Identifier(seed_db)))
            created.append(seed_db)
            before = inspect(seed_db)
            checkpoint = time.monotonic()
            dump = run(["pg_dump", "-Fc", "--no-owner", "--no-acl", seed_db], seed_db)
            manifest = dict(format=1, checkpoint=time.time(), postgres=version, evidence=before,
                            keys=[*KEYS, "STAFF_MFA_KEY", "DJANGO_SECRET_KEY", "MD9_WEBHOOK_KEY"],
                            environment="test", migration="0059_md13_rehearsal", providers="mock",
                            database=sha256(dump).hexdigest(), media=sha256(media).hexdigest())
            key = Fernet.generate_key()
            backup = Path(folder) / "rehearsal.enc"
            backup.write_bytes(seal(key, dump, media, manifest))
            restore_start = time.monotonic()
            archive, images = unpack(key, backup.read_bytes(), manifest)
            require(check_archive(BytesIO(images)) == 69, "restored catalog")
            env["DRILL_MEDIA"] = str(Path(folder) / "restored")
            with ZipFile(BytesIO(images)) as catalog_zip:
                for member in catalog_zip.infolist():
                    if not member.is_dir():
                        require(member.file_size <= 40000, "catalog member size")
                        dest = Path(env["DRILL_MEDIA"]) / member.filename
                        require(dest.resolve().is_relative_to(env["DRILL_MEDIA"]), "catalog path")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(catalog_zip.read(member))
                        require(dest.read_bytes() == catalog_zip.read(member), "catalog restore")
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(target)))
            created.append(target)
            run(["pg_restore", "--single-transaction", "--no-owner", "--no-acl", "-d", target], target, archive)
            after = inspect(target)
            require(after == before, "restored rows or schema")
            duration = time.monotonic() - restore_start
            age = restore_start - checkpoint
            require(duration <= 3600 and age <= 900, "recovery thresholds")
            return dict(tables=len(before["tables"]), objects=before["objects"], catalog=69,
                        restore_seconds=round(duration, 2), snapshot_age_seconds=round(age, 2),
                        rollback="refused", mode="disposable")
        finally:
            for name in reversed(created):
                admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
