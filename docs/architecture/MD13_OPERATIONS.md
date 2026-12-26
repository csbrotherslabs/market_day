# MD13 E · Operations and recovery

Batch D approved at ec73eb6. Scope is isolated synthetic environments. Admission stays closed. No live paging, payment, messaging, routes, model calls, deployment or scheduling.

## E.1–E.4 · Private health, traceability, metrics and alerts

Run `python manage.py md13_status --strict` privately each minute during a staffed exercise. Capture UTC JSON and exit status in restricted operator storage. Any error, missing sample for two intervals or nonzero exit requires investigation. No monitoring endpoint or scheduler is installed. Use an external timeout of 30 seconds. Aggregate daily counts by alert code and time to resolution. Track order totals, latest Lumi states, payment uncertainty, escalated cases and queue depth separately. Never infer sales from queue traffic.

Enable MD13_TELEMETRY only on an isolated broker (default on for the closed alpha profile). Each Celery heartbeat refreshes a 60-second queue marker. Permit SET with expiry, EXISTS and LLEN only on the dedicated monitoring and queue keys as appropriate. One marker proves recent worker activity only. Check each worker's startup task list, assigned queue and heartbeat independently. Disabled monitoring reports missing broker coverage. Redis holds no authoritative recovery state.

HTTP logs contain generated trace, UTC time, named route, status and elapsed milliseconds. Only no-store responses echo the trace. Keep logs restricted for the exercise, purge at closure unless an incident hold applies. Never attach request bodies, coordinates, proof, codes, credentials or raw dumps to tickets. Check proxy, Django and worker logs separately for leaks before hosting.

| Signal | First responder | Decision |
|---|---|---|
| DB unavailable, migration drift, unsafe configuration or emergency pause | Engineering and incident lead | P0, contain immediately |
| Broker unavailable, heartbeat absent or ≥100 queued across default priority buckets | Platform | P1, check saturation and consumers before restarting |
| Queued or submitting over five minutes late, or unknown delivery | Communications | P1, reconcile consent and receipt before any retry |
| Uncertain collection or escalated case | Finance or support | P1, hold action for independent review |

## E.5–E.7 · Repeatable isolated deployment and recovery

1. Pin the candidate commit and locked dependencies. Use an empty isolated PostgreSQL 16 cluster with matching pg_dump and pg_restore, loopback 127.0.0.1 port 57413. Provision a disposable md13_fixture login with CREATEDB, SCRAM and an empty md13_source owned by it. No external clients or production data. Set DJANGO_ENV=test, a fresh DJANGO_SECRET_KEY and POSTGRES_HOST, POSTGRES_PORT, POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_DB accordingly.
2. Run `python manage.py check`, `python manage.py migrate --plan`, `python manage.py migrate --noinput` and `python manage.py migrate --check`. Keep schedulers stopped. Verify JSON tasks, mocked configuration, routing and heartbeat with the private status command. For a separate closed-profile qualification follow [B](MD13_INFRASTRUCTURE.md), including TLS, static assets, worker startup, denied admission, Pillow and PostGIS checks. Never point the restore tool at that profile.
3. Run `python manage.py md13_rehearse --catalog-zip /path/to/market_day_product_image_library.zip`. The harness clones the idle template, reverses 0058 on empty history, migrates forward, builds the funded journey, intelligence and pending Lumi approval with mocks. It encrypts a custom dump, reviewed media and manifest together with Fernet. The manifest identifies key settings and hashes. The disposable keys remain separate in process memory. No operator-selected SQL input or overwrite destination.
4. Simulated loss starts before decryption. Restore into an independent directory and fresh database on the same cluster. Verify archive identities, image decoding and file bytes, every public table digest, constraints, triggers, indexes, sequence values, grants, phone and Lumi access, funded order, stock, procurement, QA, custody, ledger and reconciliation. Only equivalent PostgreSQL varchar array casts are normalized. Reject populated reversal and recheck migration state. Destroy both disposable databases and temporary files. After interruption, verify ownership and generated names before cleaning up the isolated cluster.
5. On any mismatch, stop. Preserve sanitized diagnostics and repeat from a clean template. Never force a downgrade, fake migrations, clear evidence or replay user actions. For service rollback keep admission closed, restore a verified compatible application and snapshot in isolation, reconcile all intervening writes and obtain independent approval before any cutover.

## E.8 · Incident response

Run `python manage.py md13_status --simulate` for the compressed tabletop. Record actual UTC detection, primary acknowledgement, backup handoff, containment, recovery and independent closure separately. Assign a duty engineer and a different incident lead as backup before a staffed run. Escalate P0 immediately and any unacknowledged P1 at 15 minutes. Contain by 30 minutes. A missed deadline blocks further work with testers.

Close ingress, suspend scheduler and consumers, account for in-flight operations, set MD13_EMERGENCY_STOP=1 and restart affected web/ASGI processes, closing existing sockets. Verify HTTP 503 with no-store and socket denial. Keep workers stopped. The task guard requests requeue for late-acknowledged jobs and is a last defense. Running consumers while paused risks repeated requeue. Management commands and existing transactions require separate operator control. Reconcile unknown deliveries and payments, check grants and integrity, document cause, run isolated checks, obtain independent review, then clear the flag only in the exercise and restart one service at a time. Alpha admission remains closed.

## E.9 · Support decision guide

Use a restricted order-linked case with role and market verification. Record time, trace, category, minimal evidence reference, assigned owner, next update and outcome. Acknowledge safety and financial concerns immediately. Give an update at handoff and every 30 minutes until contained. Escalate unresolved cases before shift end. Confirm resolution with the reporter or reopen. Never request an OTP or copy private proof into chat.

| Issue | Operational decision |
|---|---|
| Missing item, substitution or price increase | Procurement holds the line. Show actual unit, quantity and revised total. Require explicit buyer approval. No silent replacement or excess charge. |
| Weight, damage, contamination or packaging | QA isolates suspect goods, separates incompatible items, records condition and weight, reseals and reinspects. Block release until accepted. |
| Unsafe route, failed delivery or wrong recipient | Driver stops safely and retains custody. Dispatch reviews recipient authority and records return or reassignment. No fabricated delivery. |
| Dispute, duplicate collection or uncertain payment | Support records the case. Finance independently reconciles journals and evidence. No automatic retry, credit or refund. |
| Lost device, abusive access or exposed proof | Security contains access, preserves restricted evidence, assesses scope and escalates to incident lead. No disclosure to unverified callers. |
| Lumi uncertainty | Stop automation, preserve pending approval and route to a person. Reauthenticate before a new decision. |

## E.10 · Scorecard and remediation register

| Evidence | Decision and owner |
|---|---|
| Synthetic backup and recovery | See [execution log](../roadmap/CURRENT_PROGRESS.md). Platform must separately prove off-host recovery, escrow and rotation of all deployment secrets, private uploads, continuous backup freshness and representative scale. |
| Recovery objectives | 60 minutes to verified service and ≤15 minutes of loss remain targets. The harness times fixture validation and snapshot age only. No real cutover or continuous recovery coverage. Finance requires zero unexplained variance. |
| Mock timeline | Five initial alerts, backup escalation at minute 15, containment at 30, clean simulated sample at 45. Operations and founder must name people, confirm hours and time a staffed exercise. |
| Release | NO-GO. Security must clear Pillow and platform must qualify PostGIS. Both are mandatory. Device, load, regression, CI and actual environment evidence remain outstanding. |

No invitation, provider activation, infrastructure purchase or merge proceeds from this scorecard.
