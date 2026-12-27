# MD13 F · Private-alpha rehearsal and founder walkthrough

**NO-GO for invitations.** The operator console is for disposable synthetic rehearsals. The alpha profile continues to reject HTTP and sockets, including both registration routes. No user-facing invitation workflow is enabled. No operator result authorizes deployment. See the [risk register and test matrix](../roadmap/MD13_PRIVATE_ALPHA.md).

## F.1 · Isolated preparation

1. Start from a clean feature commit and the [E environment](MD13_OPERATIONS.md). Use local PostgreSQL at 127.0.0.1 port 57413 with the disposable md13_fixture login. Use DJANGO_ENV=test, debug off, an independent random Django key, no production credentials and blocked external egress.
2. With POSTGRES_DB=md13_source run `python manage.py migrate --noinput` through 0059. Disconnect clients. Clone the empty migrated template with `createdb -T md13_source md13_founder` using that local connection. Never clone a customer database. This name is reserved for the founder command. Serving web traffic and starting workers against it are blocked.
3. Set POSTGRES_DB=md13_founder, CELERY_BROKER_URL=memory:// and CELERY_RESULT_BACKEND=cache+memory:// in the isolated command shell. Keep real providers, workers and schedules off. Run `python manage.py md13_founder check`. Require empty true, paused false, mock providers and the expected Git revision.

## F.2–F.5 · Registration, Ghana data, accounts and simulation

Run `python manage.py md13_founder simulate --catalog-zip "market_day_product_image_library.zip"` with the exact reviewed archive. Check `python manage.py md13_founder status`. A completed run has simulated true, admission false and T01 pending.

- The exercise models a single buyer at Makola. A non-login operator issues a random single-use invitation. Only a digest persists. The run expires after 24 hours and binding expires after ten minutes. Mock OTP registration must match the session and phone. Reissue replaces the earlier token. Suspension disables the account and revokes sessions. Membership cannot create employment or financial grants. A removed member cannot be reinstated in this run.
- A funded order runs through procurement, independent QA, delivery, settlement and reconciliation. Inspect the mock intelligence and pending Lumi history separately. The 48 extra offers cover eight kg products at two sellers each in Makola, Madina and Kaneshie. Only Makola is the rehearsal market. The other markets exercise scope boundaries. The tool checks the archive digest and decodes, stores and reads 69 images in temporary storage. Image previews are transient. No public image publication or permanent approval follows.
- Buyer, seller, errand, QA, driver and internal staff fixtures use existing role enforcement. The 36 database identities include setup and control actors. They are not an approved cohort. No reusable passwords, public login links or OTPs are distributed. The exercise removes buyer membership and disables passwords. Encryption keys and private media are ephemeral.
- Use a fresh clone for each repeat, expiry or changed revision. Preserve restricted evidence before retiring the prior database. Never flush or overwrite an existing run. A failed exercise may leave partial fixtures because financial checks require independent read-only transactions. A missing simulated marker blocks decisions.

## F.6–F.7 · Founder walkthrough

Run one group at a time in a supervised environment after the applicable gates pass. Use distinct role sessions and synthetic amounts. Never expose the command database through runserver. Compare desktop and mobile, note the revision, UTC time, device and role, and record a sanitized result before advancing. The automated simulation does not count as founder sign-off.

| Group | Founder action | Required observation |
|---|---|---|
| T01 | Review the synthetic invitation, complete mock WhatsApp OTP, try authorized SMS fallback and replay | One membership only. Wrong phone, expiry and reuse denied. |
| T02 | Deny GPS, select Makola manually, move the pin outside coverage | Manual selection works and unsupported delivery stops. |
| T03 | Compare tomatoes across sellers by kg and inspect images | Correct unit and seller price. No inactive or unapproved content. |
| T04 | Add 0.75 kg, change quantity in a second tab and submit the stale cart | Exact GHS totals and explicit refresh. |
| T05 | Mix sellers, change a quote and retry mock checkout | Reconfirmation required. One order and one verified funding event. |
| T06 | Accept from the assigned stall while editing stock elsewhere | One reservation. Other sellers cannot act. |
| T07 | Accept procurement, submit a receipt, retry and attempt excess spending | Authorized spend only and one receipt. |
| T08 | Report shortage, propose replacement, decline as buyer | No silent replacement or additional charge. |
| T09 | Inspect as independent QA, reject damaged goods and retry as collector | Rejection blocks release. No self-review. |
| T10 | Consolidate, omit a line, break a seal, then repeat with valid custody | Only complete sealed packages transfer with both acknowledgements. |
| T11 | Reassign a parked driver, reconnect tracking, submit proof twice | Old driver loses access. One private delivery record. |
| T12 | Report a wrong item, escalate and request a refund | Case timeline is scoped. Support cannot move funds. |
| T13 | Prepare, independently authorize and reconcile settlement | Self-approval denied. No unexplained financial variance. |
| T14 | Opt into daily prices and withdraw before dispatch | Suppressed delivery and retained consent history. |
| T15 | Draft with Lumi, continue through mock WhatsApp, expire and replay confirmation | Only a fresh authorized confirmation can act once. |

## F.8–F.10 · Feedback, remediation and candidate

Keep sensitive details outside Git. In a restricted record capture scenario, expected and actual outcomes, reproduction steps, severity, owner, timestamp, device, sanitized evidence, proposed change, retest owner and founder decision. Remove phones, coordinates, account details, images of people, credentials and private messages. Hash each distinct sanitized record with SHA-256.

Only after the founder gives a decision may an operator transcribe it with `python manage.py md13_founder record --scenario T01 --decision passed --evidence-sha256 <digest>`. For a failure use decision defect and add --severity P0, P1, P2 or P3. P0 covers exposure, unauthorized actions and financial corruption. Stop immediately. P1 blocks a critical journey. P2 degrades a usable journey. P3 is cosmetic. Assign a responsible team and reviewer and preserve the evidence.

The next scenario stays locked until a pass. For same-build remediation record fixed, retested and then passed with separate evidence, or return to defect. Code changes require a fresh run on the new revision and a reference to prior evidence in the restricted report. The CLI records operator attestations. It cannot authenticate founder decisions. Use `python manage.py md13_founder close` to end a run permanently.

For G attach the clean Git SHA, scenario states, unresolved defects, [E scorecard](MD13_OPERATIONS.md) and [B infrastructure checks](MD13_INFRASTRUCTURE.md). Preserve Pillow and PostGIS as mandatory release gates. Full regression, integrity, CI, physical device tests, recovery independence, staffed drills and explicit founder authorization remain open. Before invitations, independently verify human operator access, membership throughout browser sessions, scoped files, workers, sockets and handoffs, with real-time revocation. The synthetic guard tests do not certify those live paths.
