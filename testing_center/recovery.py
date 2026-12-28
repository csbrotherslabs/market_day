"""Authenticated UAT snapshots and isolated, non-promoting restore drills."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4, UUID

from cryptography.fernet import Fernet
from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils.timezone import now

from core_app.md13_recovery import snapshot
from .access import locked, require
from .models import Custody, Evidence
from .operations import alias

TARGET = "marketday_uat_drill"
LIMIT = 128 * 1024 * 1024


def check_source():
    gate = locked()
    require(not gate.opened and not gate.field_id)
    config = connection.settings_dict
    require(settings.SETTINGS_MODULE == "marketflow_project.settings_uat"
            and (config["HOST"], str(config["PORT"]), config["NAME"], config["USER"])
            == ("127.0.0.1", "55414", "marketday_uat", "marketday_uat"))
    executor = MigrationExecutor(connection)
    require(not executor.migration_plan(executor.loader.graph.leaf_nodes()))
    return config


def postgres(config, restore=None):
    cmd = (["pg_dump", "-Fc", "--no-acl", "--no-owner", "marketday_uat"]
           if restore is None else
           ["pg_restore", "--no-acl", "--no-owner", "--single-transaction", "-d", TARGET])
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env.update(PGHOST=config["HOST"], PGPORT=str(config["PORT"]),
               PGUSER=config["USER"], PGPASSWORD=config["PASSWORD"])
    return subprocess.run(cmd, input=restore, capture_output=True, check=True,
                          timeout=300, env=env).stdout


def directory(uid):
    folder = Path(settings.MD14_EVIDENCE_ROOT).parent / "recovery" / str(UUID(str(uid)))
    require(not folder.is_symlink() and not folder.parent.is_symlink())
    return folder


def read(path, limit):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit)
    data = path.read_bytes()
    require(len(data) <= limit)
    return data


def put(path, data):
    with open(path, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as file:
        file.write(data)


def custody(uid, actor, action, digest, count, started):
    elapsed = int(1000 * (monotonic() - started))
    Custody.objects.create(archive=uid, actor=actor, action=action, digest=digest,
                           images=count, elapsed_ms=elapsed)
    return dict(archive=str(uid), action=action, digest=digest, images=count,
                elapsed_ms=elapsed, release="blocked")


@transaction.atomic
def backup(actor, key):
    started = monotonic()
    config = check_source()
    alias(actor)
    uid = uuid4()
    cipher = Fernet(key)
    root = Path(settings.MD14_EVIDENCE_ROOT)
    files = {item.filename: item for item in Evidence.objects.filter(removed=None)}
    legacy = sum(not item.digest for item in files.values())
    require(set(files) == {p.name for p in root.iterdir()})
    dest = directory(uid)
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "sealed"
        stage.mkdir(mode=0o700)
        meta = dict(archive=str(uid), actor=actor, at=now().isoformat(),
                    inventory=snapshot(), files={}, legacy=legacy)
        for name, item in files.items():
            require(re.fullmatch(r"[0-9a-f]{48}\.png", name))
            data = read(root / name, 4000000)
            require(len(data) == item.size and (not item.digest or sha256(data).hexdigest() == item.digest))
            meta["files"][name] = sha256(data).hexdigest()
            put(stage / name, cipher.encrypt(data))
        database = postgres(config)
        require(0 < len(database) <= LIMIT)
        meta["database"] = sha256(database).hexdigest()
        put(stage / "database", cipher.encrypt(database))
        manifest = cipher.encrypt(json.dumps(meta, sort_keys=True).encode())
        put(stage / "manifest", manifest)
        stage.rename(dest)
    result = custody(uid, actor, "backup", sha256(manifest).hexdigest(), len(files), started)
    return dict(result, legacy_images=legacy, captured=meta["at"])


@transaction.atomic
def drill(actor, archive, digest, key):
    started = monotonic()
    config = check_source()
    alias(actor)
    uid = UUID(archive)
    folder = directory(uid)
    cipher = Fernet(key)
    manifest = read(folder / "manifest", 4000000)
    require(sha256(manifest).hexdigest() == digest)
    meta = json.loads(cipher.decrypt(manifest))
    require(meta["archive"] == str(uid) and actor != meta["actor"])
    require({p.name for p in folder.iterdir()} == {"database", "manifest", *meta["files"]})
    database = cipher.decrypt(read(folder / "database", 2 * LIMIT))
    require(sha256(database).hexdigest() == meta["database"])
    with TemporaryDirectory() as temp:
        for name, expected in meta["files"].items():
            require(re.fullmatch(r"[0-9a-f]{48}\.png", name))
            data = cipher.decrypt(read(folder / name, 6000000))
            require(sha256(data).hexdigest() == expected)
            restored = Path(temp) / name
            put(restored, data)
            require(sha256(restored.read_bytes()).hexdigest() == expected)
        db = connection.copy(alias="md14_drill")
        db.settings_dict["NAME"] = TARGET
        try:
            with db.cursor() as cur:
                cur.execute("SELECT current_database(), current_user")
                require(cur.fetchone() == (TARGET, "marketday_uat"))
                cur.execute("SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace")
                require(cur.fetchone() == (0,))
            postgres(config, database)
            require(snapshot(db) == meta["inventory"])
            with db.cursor() as cur:
                cur.execute("SELECT filename FROM testing_center_evidence WHERE removed IS NULL")
                require({row[0] for row in cur.fetchall()} == set(meta["files"]))
                cur.execute("SELECT opened, field_id FROM testing_center_gate WHERE id=1")
                require(cur.fetchone() == (False, None))
        finally:
            db.close()
    result = custody(uid, actor, "verified", digest, len(meta["files"]), started)
    result.update(tables=len(meta["inventory"]["tables"]), objects=meta["inventory"]["objects"],
                  captured=meta["at"], legacy_images=meta["legacy"], promoted=False)
    return result
