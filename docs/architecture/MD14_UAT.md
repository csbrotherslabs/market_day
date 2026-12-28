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

## A.4–A.9 · Campaign rehearsals

Only the UAT settings install these tables and URLs. On the next local upgrade
stop both foreground processes, retain keys and volumes, pull the feature branch,
then use the activated Python 3.12 environment.

    python -m pip install -r requirements-uat.txt
    python -m pip check
    python uat.py check
    python uat.py migrate

Restart web and worker as above. Verify and issue a private founder link. The
additional openpyxl package enables XLSX export. No production dependency changes.
Migrations 0004 and 0005 add the rehearsal tables and PostgreSQL append-only
guards on observations and review history. Preserve historical databases.

### One consolidated exercise for A.10

1. Use separate local browser profiles per participant. Issue links only for
   synthetic aliases. Keep operator links, codes, alias lists and exports private.
   No tunnel, live callbacks, real contact information, GPS or actual purchases.
2. From the founder overview choose Campaigns and create a named round. Choose a
   scenario, load its roles, select a different eligible tester for each seat and
   assign. T08 requires seller, errand, buyer and QA. T11 requires two drivers
   and T13 requires three finance testers. Missing role options require local
   invitations. Suspended or reassigned participants cannot act. Restore their
   original test role and issue fresh links before resuming their seat.
3. A tester opens My tests, resumes the active step and compares the scripted
   sandbox interaction with the expected result. The expandable timeline gives
   instructions for the entire run. The 15 scripts contain 105 guided steps.
   The simulator exercises rehearsal state only. T01 codes belong exclusively
   to the mock inbox. These are not real authentication credentials. Maps are
   schematics. Payment and Lumi results are deterministic fixtures. Run the
   independent marketplace integration suite before any release decision.
4. Notes autosave while the page is open. Check the saved indicator before
   leaving. Media attaches only at submission. When a participant finishes a
   step, the next seat becomes eligible. Active pages check for changes every
   15 seconds and offer a refresh. Roles share workflow status and the T08
   decision, not one another's private screenshots or notes.
5. To exercise evidence, select or paste a synthetic screenshot. Drag to crop,
   redact, circle or draw an arrow. Verify the final pixels before checking the
   review box. The browser converts images to opaque RGB. The server accepts
   only a bounded plane (1,048,576 pixels, 1600 per dimension) and writes a new
   PNG outside the checkout without decoding uploaded PNG/JPEG or using Pillow.
   One screenshot per observation, 512 MiB aggregate storage budget. Screenshots
   are accessible only to the original tester in that role and the founder.
   At campaign close remove private evidence from Step results after checking
   incident holds. Backups and downloaded exports require separate retention
   review. No automated expiry policy or external uploads are enabled.
6. Failed and blocked steps need an observation. A critical issue requires the
   operator to stop local testing immediately. The founder assigns an owner
   alias and severity, records the fix and requests a retest. The same tester
   receives the step. Failure reopens it. The founder must accept a passing
   retest before the next step unlocks. Owner labels grant no permissions.
7. Record the final ease rating and feedback. Review durations (including wait
   time), outcomes by tester, device and role, and unresolved issues. Print / PDF
   uses the browser print dialog. XLSX includes runs, results and defects without
   screenshots or login links. Archive only completed runs as a campaign.
   Stop local access after the exercise. No state grants founder sign-off.

### Focused checks

Use A.2's disposable database process with admission closed and both test labels
testing_center.acceptance and testing_center.batch_tests. Never run against the
operator's working database. Standard project CI and manual review remain A.10.

## B · Controlled collaborative acceptance

This is supervised, local testing of scripted interactions with synthetic data.
Each person uses a separate browser profile on the operator machine. Keep port
forwarding disabled. This round cannot certify deployed marketplace behavior,
physical devices, live providers or the target host.

1. Stop the UAT web process and worker. On a clean checkout of the candidate,
   run `python uat.py migrate` (UAT migration 0006), restart worker and web,
   then run `python uat.py verify`. Confirm external admission remains closed.
   Record the candidate SHA privately. Restart after any code change.
2. Follow A.2 and A.3 to open local access and enroll ten distinct people
   with aliases. Use one each for buyer, seller, errand, qa and support,
   two for driver and three for finance. Assign the first driver to T10 and
   the first T11 shift. Keep the second shift separate. Financial maker,
   checker and reviewer each need their own tester. Never share operator
   access, screenshots with personal data or invitation tokens.
3. In Campaigns create an empty campaign. Expand **Start a controlled round**,
   choose each enrolled tester once and select **Start T01**. Individual
   assignments are for separate practice campaigns. Enrollment does not mean
   someone is online. Reissue an expired login privately for the same alias.
4. Testers use My tests. Follow the highlighted handoff, compare actual and
   expected results, and attach reviewed synthetic evidence. Use the A.4–A.9
   defect and retest workflow. Stop immediately for unexpected access.
5. The founder reviews all seven results and any retests before entering a
   sanitized rationale. **Accept** starts the next scenario in the same
   transaction. If the next seat is unavailable, restore eligible participation
   before retrying. A **Hold round** decision is final. Preserve the evidence
   and use a new campaign for a corrected build. Never edit a recorded verdict.
6. After T15 export the workbook including Founder decisions. Archive only
   after 15 acceptances. Apply the evidence retention procedure above and
   run `python uat.py access stop`. No decision opens remote access or
   authorizes deployment. Pillow and target PostGIS remain mandatory.

## C · Private field rehearsal

Batch B remains the default local procedure. This separate listener is for
synthetic tester participation only. Real remote admission is pending founder
approval and private ingress qualification. Never forward 8014, PostgreSQL,
Redis or the operator dashboard. No tunnel starts automatically.

### Operator checklist for an approved exercise

1. On a clean branch checkout with UAT processes stopped, install
   `python -m pip install -r requirements-uat.txt` in the UAT environment.
   Run `python uat.py migrate` for migration 0007. Restart web and worker,
   run `python uat.py verify`, and verify `python uat.py field status` is closed.
2. On 8014 use the local founder procedure to create an empty campaign or
   resume a controlled round on the same SHA. Note its numeric ID. Open the
   local gate in the operator terminal. Keep the founder profile separate.
3. Require a private, authenticated, tester-restricted HTTPS ingress with its
   own DNS host, no shared caching, no request body or credential logging,
   bounded requests and no public fallback. Check the actual forwarding
   provider's identity restrictions with a second account. Require exact Host
   preservation, original browser Origin, and no redirects that leak invitation
   fragments. Do not assume VS Code forwarding meets these conditions. If it
   rewrites Host, permits unintended viewers or blocks invited testers, stop.
   The listener trusts the loopback TLS terminator and cannot verify its ACL
   or certificate. Use only on a trusted, single-operator machine.
4. In a dedicated terminal use `python uat.py field serve CAMPAIGN_ID EXACT_HOST`
   with the numeric ID and lowercase hostname alone. Only 127.0.0.1:8015 is
   eligible as the private ingress upstream. Waitress receives plain HTTP
   on loopback and assumes HTTPS at the edge. No forwarded headers establish
   authority. Termination, archive, hold, field stop or one hour ends access.
   If the process crashes, run field stop to clear its reservation.
5. Before inviting participants check denial of anonymous ingress, wrong
   identities, founder, review, health, admin and marketplace paths. Check
   allowed access to the join page from a designated test account. Record
   only sanitized observations. A failed check ends the drill immediately.
6. Use `python uat.py field invite ALIAS ROLE` privately for one tester at
   a time. The one-use fragment expires after 15 minutes or at window end,
   whichever comes first. Never include links in logs or evidence. Enrollment
   can precede the ten-person roster. After launch only roster members may
   receive new field tickets. Reissuing ends previous access for that alias.
   Follow B for sequential founder review on 8014. A burst of 20 denied
   field sign-ins in one minute temporarily blocks additional redemptions.
7. Field stop on the dashboard or `python uat.py field stop` leaves local
   work intact. `python uat.py access stop` closes both. Remove the forwarding
   rule separately. Verify closed status, then check old links, sessions and
   file requests are denied. A restart requires fresh invitations. Downloads
   already delivered cannot be recalled. Withdrawal suspends the tester
   across devices. Do not reactivate without renewed consent. Apply the
   retention and incident process to prior evidence.

### Field evidence still required

Record SHA, UTC, campaign, alias, OS/browser, expected and observed outcomes,
sanitized evidence reference, owner and retest result for each item. Keep
records private. Mark untested cases pending. Never use actual payment,
location, contacts, one-time credentials or customer information.

| Exercise | Required observation |
|---|---|
| Android Chrome and iOS Safari | Verify portrait/landscape, keyboard, readable controls, private sign-in and reviewed synthetic screenshot |
| TalkBack and VoiceOver | Navigate consent, handoff, result and withdrawal with labels and status announcements |
| Weak connection | Interrupt draft and result submission. Reconnect, confirm persisted version and no duplicate result before retrying |
| Shared device | Sign out, test Back and a second profile. Verify no previous tester data or accessible file links |
| Role and evidence isolation | Try the designated negative fixtures across accounts and campaigns. Stop access mid-handoff and verify denial on next request |
| Consent and containment | Withdraw, expire and restart separately. Check prior sessions, invitations, evidence and pending actions |
| Landmark review | Compare synthetic landmark descriptions against reviewed reference points. Record uncertainty. Real positioning and physical accuracy remain unqualified |

No field WebSocket, broker submission, GPS capture, provider call or offline
submission queue is exposed. Use the tester-only HTTP routes. Run the Django
labels testing_center.field_tests, testing_center.acceptance and
testing_center.batch_tests on the disposable PostgreSQL fixture from A.2.

## D · Operations, incident management and recovery

This procedure applies to the isolated MD14 database. Keep local and field
access closed during upgrades and recovery. Stop the old processes, run
`python uat.py migrate` (0008 and 0009), then restart the UAT worker and web
processes. Only the mock worker and operator console enable heartbeat telemetry.
Preserve the MD13 operations guide for marketplace containment and reconciliation.

### Before staffing a round

- Record two different people and coverage hours in the private duty roster.
  Run `python uat.py ops duty PRIMARY BACKUP` with distinct lowercase aliases
  while admission is closed. Aliases record operator attestations. They do
  not authenticate reviewers or contact anyone. No real names in Git.
- Run `python uat.py verify` for the synthetic round trip and
  `python uat.py ops monitor` for a point-in-time JSON sample. Check database,
  migrations, mock configuration, pause, Redis, worker heartbeat, backlog,
  communications, finance, support, staffing and open incidents. A heartbeat
  can persist for 60 seconds. Repeat during the exercise. No unattended
  monitor, external alerting, repair or commercial activity is configured.
- Use `python uat.py ops status` for current state and `python uat.py ops history`
  for the newest 50 incident entries with UTC timestamps. The local founder
  overview includes the assigned leads, active incident and last recovery times.
  An unstaffed or unhealthy sample is a reason to defer participant admission.

### Incident log and escalation

1. Use `python uat.py ops report P0 CASE-123` for unexpected access, exposure,
   unexplained financial differences or loss of custody. Use P1 for a service
   degradation. Use only short, opaque case references. Keep details, affected
   records and evidence in the restricted case file. P0 tester reports and
   escalation of defect severity to P0 trigger containment automatically.
2. Recording either priority immediately stops both admission paths, rotates
   the access epoch, invalidates tickets and prevents campaign mutations and
   screenshot removal. One active incident represents the containment period.
   Link further findings to the private case. In-flight transfers cannot be
   recalled. Remove forwarding separately, stop consumers, preserve evidence
   and reconcile in-flight work. If the DB or console fails, isolate the
   upstream and stop web, field and worker processes immediately. Record
   the actual detection and containment times separately.
3. Escalate P0 immediately and unacknowledged P1 at 15 minutes. Confirm
   containment by 30 minutes and record missed deadlines. Use the latest
   returned numeric event version for each command. A stale version fails.

       python uat.py ops ack VERSION PRIMARY ACK-123
       python uat.py ops handoff VERSION BACKUP HANDOFF-123
       python uat.py ops recovered VERSION BACKUP CHECK-123
       python uat.py ops closed VERSION PRIMARY REVIEW-123

4. Handoff is optional. The person holding the incident records recovery.
   The other designated lead records closure after independently checking
   the evidence, restoration, outstanding operations and disposition of every
   discrepancy. If no duty roster existed, assign it before acknowledgement.
   Closure leaves admission closed. Reopening requires an explicit operator
   action after review. Defects still require their own retest and decision.
   Never automatically retry a charge, settlement, message or transfer.

### Encrypted recovery drill

Use synthetic data only. Install matching PostgreSQL 16 client tools on PATH.
Stop admission with `python uat.py access stop`, disconnect ingress, stop web
and worker processes and quiesce all other database and filesystem writers.
Retain the application configuration and keys separately under approved custody.

1. Have the custodian supply an independent Fernet key through a private
   terminal prompt. Never pass it in arguments, tickets or repository files.
   Run `python uat.py ops backup PRIMARY`. Keep the returned archive UUID,
   SHA-256 manifest digest, time, build SHA and custody references separately.
   Preserve the entire encrypted directory under the operator home at
   `.marketday-md14/recovery/UUID`. This covers the UAT database and retained
   Testing Center screenshots. It excludes Redis, general media and app keys.
   New screenshots are checked against their capture digest. Legacy images
   without that baseline are counted separately and require manual review.
   The synthetic drill supports a compressed database dump up to 128 MiB.
2. For off-host qualification use an independently controlled, isolated copy
   of the same build and UAT profile, with no ingress or consumers. Transfer
   the sealed directory through approved private custody. Independently
   confirm the expected digest and key. Never restore an untrusted dump.
   The receiving console needs its own migrated, closed UAT control database.
   A database administrator must provide an empty **marketday_uat_drill**
   database on the isolated PostgreSQL instance with schema creation rights
   for the restricted UAT role. Do not grant CREATEDB or superuser rights.
3. Run `python uat.py ops drill BACKUP UUID DIGEST` as a different reviewer.
   This checks the manifest, database and every retained image, reconstructs
   screenshots in temporary storage and restores only to the fixed empty
   drill database. Compare row digests, trigger functions, constraints,
   indexes, sequences, file inventory and closed admission. The command
   records success only after comparison. Never point services at the drill
   database. Preserve failures privately and quarantine a populated target.
   A fresh empty target is required for any repeat.
4. Record reviewer, custody, actual recovery point, elapsed outage, final
   independent reconciliation and disposal authorization. The drill reports
   restore time only. Targets remain ≤15 minutes of loss and ≤60 minutes to
   verified service. No automatic promotion, cleanup of the restored DB,
   downgrade or application-key restoration occurs. Real off-host recovery,
   independent key access and a staffed incident drill remain separate gates.

Use the disposable database procedure from A.2 with the additional Django
test label testing_center.operations_tests. Never run fixture tests against
the active operator database.

## F · Marketplace rehearsal

This surface uses the application's order, stock, fulfillment, support and
financial services in the **isolated UAT database**. It has its own templates.
The guided cards continue to record separate rehearsal decisions. Neither
path signs anyone into a normal staff account. External admission requires
a separate decision. Never forward port 8014 or share a localhost ticket.

### Operator setup

1. Use the isolated Python 3.12 environment and a clean candidate. Stop the
   old web and worker processes. Run `python uat.py migrate` through 0011,
   restart both and run `python uat.py verify`. Leave field access closed.
2. Follow B steps 2–3 for a fresh ten-person round. Use the numeric campaign
   ID in the founder review URL. When everyone is present run
   `python uat.py market prepare ID` once. Preparation creates one store,
   six kilogram offers and synthetic actors for that round. Fixture prices
   are illustrative. The seller can change price and inventory. Only
   approved, validated catalog images appear. Missing images stay labeled
   and still fail strict image qualification.
3. Each tester opens **My tests → Enter marketplace** in a separate browser
   profile. Waiting participants refresh at the new activity prompt. The
   team should record times and synthetic aliases privately. Never put
   invitation URLs, real numbers, personal data or codes into feedback.
4. Keep the three finance testers together. The operator can issue a fresh
   synthetic finance team with `python uat.py market finance ID` before
   starting collection, refund, reimbursement or reconciliation. Refresh
   the page afterwards. Finish each approval sequence within the 15-minute
   MFA window. If a proof expires mid-sequence, preserve the blocked
   order, review it and use a fresh campaign. Do not replay partial postings,
   edit timestamps or reuse staff proofs. Other staff proofs expire after
   eight hours. Admission and field windows still apply independently.

### Run one route per campaign

| Participant | Action and expected evidence |
|---|---|
| Buyer | Register the fixture. The mock WhatsApp challenge is verified in memory. The destination is a synthetic Blue kiosk pin in Accra. |
| Seller | Set tomatoes to GH₵18/kg and 6 kg. Save, verify the new values and open the stall. |
| Buyer | Search for tomatoes, add 0.75 kg, remove and add again. Review GH₵13.50 plus GH₵15 delivery. Edit and requote if needed. Place once and simulate MoMo. |
| Finance | Maker checks the verified amount, checker reviews and reviewer posts. Verify one collection before releasing to seller. |
| Buyer and seller | Send to seller, confirm and mark ready. For a separate cancellation run request a refund before release. Finance prepares, reviews and verifies the refund. Confirm cancellation and reconciliation. |
| Errand | Collect the original quantities. A fixture receipt matches merchandise and a synthetic verifier checks it. For shortage testing leave an alternative in stock, report the first missing line, then have seller and buyer respond. Both outcomes retain the original order on hold. |
| QA and drivers | Check goods, seal and relay the code privately to the assigned driver. Release, match the seal and deliver using generated proof. In a separate run decline as unavailable, verify denial for the first driver and complete as backup. |
| Buyer and support | Confirm receipt or raise a quality concern. Support takes and resolves the fixture case before settlement. |
| Finance | Compare receipt to order, prepare, review and authorize reimbursement. Capture and independently review the statement. Expect two matched entries. The delivery fee remains in buyer liability for commercial review. No second seller payout, fee distribution or automatic write-off. |

The server supplies the secondary dispatch, authorization, receipt verification
and reconciliation actors. These are synthetic service checks. They cannot
establish human separation of duties in production. This exercise does not
cover the unrestricted storefront, multi-seller interactions, physical GPS,
real proof photos or provider delivery.

### Evidence and stopping

Each seat can send notes and reviewed screenshots. The author and local
founder can read the image. The founder can purge it in the campaign's
**Marketplace** history. Review the ordered actions separately from the
guided workbook. A critical report stops access for everyone. Also use
`python uat.py access stop` to end a local exercise. Follow D for containment,
private backup and recovery. Never reverse migrations or delete audit history
to reset a round. A build change requires a fresh campaign.

Before admission, record separate T16–T20 evidence using the
[MD13 matrix](../roadmap/MD13_PRIVATE_ALPHA.md). Verify session and grant
revocation, worker interruption and replay, shared physical handsets and
accessibility, independent restore and escalation, and founder removal.
Open findings remain pending until witnessed. For disposable UAT regression
add `testing_center.market_tests` to the five previous test labels. Run the
ordinary project tests separately with normal project settings and their own
disposable database. Their transaction teardown truncates tables, which
UAT history protection deliberately forbids.

## G · Consolidated qualification

Read the [decision sheet and drill limits](MD14_QUALIFICATION.md).
For an existing controlled campaign replace ID with its numeric campaign
identifier and run `python uat.py readiness ID` from the local operator
terminal. This reports aggregate evidence for the checked-out commit.
It never issues invitations, reopens a gate, signs off a scenario or
submits payment. A missing campaign or unsafe mock configuration fails
the command. Keep field admission closed pending separate approval.
