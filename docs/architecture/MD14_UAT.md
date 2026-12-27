# MD14 A.1 · Local testing services

Use Python 3.12 with the development requirements and Docker Desktop in Linux
container mode. Use a private workstation account, a local default Docker context
and an empty directory at ~/.marketday-md14 on first use. Restrict access to
that directory to your account (check Windows ACLs). Keep it out of cloud sync.
The launcher creates keys once. Never share keys.json, Docker environment output
or rendered Compose configuration. No changes to your development .env.

## Git Bash / PowerShell

With the project virtual environment active, from the directory containing manage.py,
run each command separately and stop on any error.

    python -m pip install -r requirements.txt
    python -m pip check
    docker compose version
    python -m unittest test_uat_launcher
    python uat.py init
    python uat.py up
    python uat.py check
    python uat.py migrate

Skip init on subsequent starts. Up uses docker compose up --wait. PostgreSQL 16
uses a separate named volume and a non-admin login on 127.0.0.1:55414. Redis 7
uses 127.0.0.1:16380 with authentication and no persistence. These are separate
from 5432, 5433, 6379, 16379 and the MD13 founder rehearsal. If a port is busy
stop here and identify its owner. Do not redirect to an existing service.

Start each foreground process in its own activated terminal.

    python uat.py worker

    python uat.py web

In the original terminal run the following.

    python uat.py verify

Expect confirmation of database identity, limited role, applied migrations and
a synthetic Celery round trip on marketday_uat. Visit http://127.0.0.1:8014/uat/health/
and expect environment uat, admission false and providers mock. The rest of the
site returns 404. WebSockets close with 4403. No real data, images or users.
For shutdown press Ctrl+C in both process terminals before running the following.

    python uat.py stop

Stop preserves the database volume and local keys. The queue is disposable.
Never delete the key directory while the volume is needed. If authentication
fails, check for a mismatched volume and key directory before taking any action.

## Boundaries

The launcher only passes selected OS settings to the application and generates
separate local secrets. Email stays in memory. Communications, payments and Lumi
use mock settings. Mapping and tracking services stay offline. No scheduler,
external tunnel or invitations. No network firewall is installed by this launcher.
The media and uat_evidence folders are reserved outside the checkout. There is no
upload endpoint. Passing verify does not qualify security or release readiness.
Retain the [Pillow and PostGIS gates](MD13_INFRASTRUCTURE.md). See the
[founder plan](../roadmap/MD14_GHANA_PILOT.md). A.2 must address tester identity
and revocation before any collaboration. No founder decisions are recorded here.
