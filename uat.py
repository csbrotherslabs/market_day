"""Local MD14 operator entry point. Never inherit application configuration."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
HOME = Path.home() / ".marketday-md14"
KEYS = ("ADMIN", "DB", "REDIS", "DJANGO", "STAFF_MFA_KEY", "MD8_PHONE_INDEX_KEY",
        "MD8_PHONE_ENCRYPTION_KEY", "MD8_OTP_KEY", "MD8_WEBHOOK_KEY",
        "MD8_SUPPORT_KEY", "MD9_WEBHOOK_KEY", "MD11_CONTEXT_KEY")


def initialize():
    from cryptography.fernet import Fernet
    HOME.mkdir(mode=0o700, exist_ok=True)
    for folder in ("uat_evidence", "media"):
        (HOME / folder).mkdir(mode=0o700, exist_ok=True)
    values = {k: Fernet.generate_key().decode() if k.endswith("_KEY") and k != "MD9_WEBHOOK_KEY"
              else secrets.token_hex(32) for k in KEYS}
    try:
        with open(HOME / "keys.json", "x", opener=lambda p, f: os.open(p, f, 0o600)) as file:
            json.dump(values, file)
    except FileExistsError:
        raise SystemExit("Already initialized. Existing keys preserved.")


def command(action, access=()):
    values = json.loads((HOME / "keys.json").read_text())
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
        "HOME", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "LANG", "VIRTUAL_ENV"}}
    if action in ("up", "stop"):
        env.update({"MD14_" + k: values[k] for k in ("ADMIN", "DB", "REDIS")})
        args = ["up", "-d", "--wait"] if action == "up" else ["stop"]
        return ["docker", "--context", "default", "compose", "--env-file", "ops/md14/compose.env",
                "-f", "compose.md14.yaml", *args], env
    env.update({k: values[k] for k in KEYS if k.endswith("_KEY")})
    env.update(DJANGO_SETTINGS_MODULE="marketflow_project.settings_uat", DJANGO_ENV="test",
               DJANGO_SECRET_KEY=values["DJANGO"], POSTGRES_DB="marketday_uat",
               POSTGRES_USER="marketday_uat", POSTGRES_PASSWORD=values["DB"],
               POSTGRES_HOST="127.0.0.1", POSTGRES_PORT="55414", MD14_REDIS=values["REDIS"],
               MD8_COMMUNICATION_MODE="mock", MD8_DAILY_ATTEMPT_LIMIT="100",
               MD9_PAYMENT_MODE="mock", MD9_MOCK_ATTEMPT_LIMIT="100",
               MD11_LUMI_MODE="mock", MD11_LUMI_STOP="0", MD12_SYNTHETIC="1")
    if action == "readiness":
        return [sys.executable, "manage.py", "uat_readiness", *access], env
    if action == "market":
        return [sys.executable, "manage.py", "uat_market", *access], env
    if action in ("ops", "worker"):
        env["MD13_TELEMETRY"] = "1"
    if action == "ops":
        return [sys.executable, "manage.py", "uat_ops", *access], env
    if action == "field":
        if access and access[0] == "serve":
            import uuid
            if len(access) != 3:
                raise SystemExit("Expected field serve CAMPAIGN HOST")
            env.update(DJANGO_SETTINGS_MODULE="marketflow_project.settings_field",
                       MD14_FIELD_HOST=access[2], MD14_FIELD_WINDOW=str(uuid.uuid4()))
        return [sys.executable, "manage.py", "uat_field", *access], env
    if action == "worker":
        return [sys.executable, "-m", "celery", "-A", "marketflow_project", "worker",
                "--pool=solo", "--concurrency=1", "--queues=marketday_uat",
                "--hostname=md14@%h", "--without-gossip", "--without-mingle"], env
    args = {"review": ["uat_review"], "access": ["uat_access", *access], "check": ["check"], "migrate": ["migrate", "--noinput"],
            "web": ["runserver", "127.0.0.1:8014", "--noreload"],
            "verify": ["md14_verify"]}[action]
    return [sys.executable, "manage.py", *args], env


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices="init up stop check migrate web worker verify access field ops review market readiness".split())
    parser.add_argument("control", nargs="*")
    options = parser.parse_args()
    action = options.action
    if options.control and action not in ("access", "field", "ops", "market", "readiness"):
        parser.error("Only access, field, market, readiness and ops take extra arguments")
    if action == "init":
        initialize()
    else:
        args, env = command(action, options.control)
        if os.name == "posix":
            os.chdir(ROOT)
            os.execvpe(args[0], args, env)
        sys.exit(subprocess.call(args, env=env, cwd=ROOT))
