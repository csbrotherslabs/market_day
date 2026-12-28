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
and expect environment uat, admission false and providers mock. The external admission flag stays false. With local access closed, the other
routes return 404. Check local access separately with the status command. WebSockets close with 4403. No real data, images or users.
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

## A.2 · Local operator exercise

Stop the web and worker processes before updating. Keep the existing containers,
keys and volume. Run check and migrate, restart both processes and verify as above.
The two testing_center migrations apply only to settings_uat. The audit migration
is deliberately irreversible. Preserve the database if reverting the application.
Do not run flush or migrate backwards. The default gate is closed.

Use the machine's private operator terminal. Each command requires local OS
access to the UAT credentials. No tester receives those credentials.

    python uat.py access status
    python uat.py access open
    python uat.py access invite buyer-01 buyer

Open the printed link in a **new private tab on the same computer**. Never send
or paste it into logs, screenshots or chat. The secret is in the fragment, removed
by the page before submission. Use the assigned alias, accept synthetic-only use
and start the session. Check the displayed role and sign out. Opening a link does
not redeem it. Submission uses CSRF protection. The link expires in 15 minutes
and can be used once. Request another invite for each return visit. Issuing one
invalidates prior links and sessions. No email, WhatsApp, marketplace grants or
actual financial authority are involved. This is separate from T01 buyer OTP.

Aliases use 3–24 lower-case ASCII letters, digits or hyphens starting with a letter.
Use synthetic aliases only. Roles are buyer, seller, errand, qa, driver, support
and finance. One assignment per tester. Exercise controls in this order:

    python uat.py access invite buyer-01 buyer
    python uat.py access revoke buyer-01
    python uat.py access suspend buyer-01
    python uat.py access reactivate buyer-01
    python uat.py access assign buyer-01 qa
    python uat.py access invite buyer-01 qa
    python uat.py access stop
    python uat.py access status

Check that the revoked link fails, suspended testers cannot receive links, and a
fresh invitation is required after reactivation or role change. Sign in with the
QA link before stop and reload after stop. Expect 404. Stop immediately closes
the local tester gate and invalidates outstanding tickets and sessions even on
reopen. It does not shut down unrelated services. The gate persists across restarts.
Sessions last at most an hour. Future protected views must check current(request,
role) inside the transaction containing the protected action. No tester tasks
or web uploads are enabled. Do not use a tunnel or proxy.

History records state transitions, sign-ins, invalid redemption attempts and
sign-outs without ticket values. Operator actions share a local operator label.
PostgreSQL rejects update, delete and truncate through ordinary SQL. Database
owners can alter DDL. External admission still requires independent operator
identity, access perimeter, abuse controls, evidence and release qualification.

Regression uses python -m unittest test_uat_launcher and Django test label
testing_center.acceptance with settings_uat on a separate disposable PostgreSQL
test_marketday_uat database prepared by a test administrator. Never grant the
application CREATEDB. Use a fresh migrated test copy, --keepdb, then retire only
that disposable test copy. Never target the actual exercise database.

## A.3 · Founder dashboard

Stop the web process and worker, update this branch, run python uat.py migrate
and restart both. Run python uat.py access dashboard in a private terminal.
Open the resulting link on this computer in a separate browser profile and
choose Open dashboard. Never share the URL. The link expires in five minutes
and works once. Issuing another supersedes previous founder links and sessions.
Dashboard access lasts 30 minutes and works while tester admission is closed.
Use Sign out to end it early. Stop local testing invalidates both kinds of access.

Counts reflect tester enrollment and unused current links, not online presence.
Use the role filter, review recent activity and manage individual tester access.
Invitations, tester assignment and opening the gate remain operator commands.
The dashboard shares the trusted local operator model. Keep forwarding off.
No automated test result constitutes founder sign-off.
