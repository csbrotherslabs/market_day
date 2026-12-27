# MD13 A · Private-alpha architecture and decision record

**Decision: NO-GO for invitations.** Continue isolated, synthetic engineering only. The founder approved MD12 development completion and the MD13 roadmap. Batch A defines controls. It grants no tester access, hosting commitment, live provider access, deployment or release. [Acceptance matrix and risk register](../roadmap/MD13_PRIVATE_ALPHA.md)

## A.1 · Baseline and evidence

The parent is [a499b13](https://github.com/csbrotherslabs/market_day/commit/a499b13ef6e9865f474af90a4ae1fdb2f62ce8f5) on `feature/md12-lumi-conversational-commerce`. Branch `feature/md13-private-alpha-operational-readiness` starts at that exact SHA. [Draft PR 26](https://github.com/csbrotherslabs/market_day/pull/26) and [run 51917063824](https://github.com/csbrotherslabs/market_day/actions/runs/51917063824) supersede the in-progress MD12 G roadmap entry. No merge. The local checkout is shallow. Parent verification uses GitHub and the local tree, not an inference from missing older history.

- Six Django apps share a modular application and PostgreSQL. 58 numbered core migrations end at 0058_lumi_tasks. Migration 0058 attaches an immutable trigger and refuses reversal where task evidence exists. The 0057 rollback rehearsal was on an empty task table. It did not demonstrate recovery from a populated backup.
- Inherited results recorded against that SHA: 880 functional/concurrency and 30 Chromium tests passed locally and in CI, plus the worker and Mapbox contracts. CI failed the dependency audit. The separate strict spatial check failed locally. These results describe MD12 only.
- Inventory at the parent: 71 test modules matching core_app/tests/test*.py, 21 core_app/test_md*.py modules and 19 browser acceptance modules. The worker and Node contracts run separately. Preserve them all in G. See [workflow](../../.github/workflows/md1-qualification.yml).
- Use the [MD12 plan](../roadmap/MD12_LUMI.md), [handover](MD12_LUMI.md), [V2 sequence](../roadmap/DEVELOPMENT_ROADMAP.md) and [execution protocol](../engineering/AUTONOMOUS_PROTOCOL.md). The [original baseline](../engineering/BASELINE_ASSESSMENT.md) predates these controls. Its historical branch protection and coverage observations require fresh verification before release.
- Inherited database evidence covers procurement 41/41, fulfillment 42/42, communications 18/18, financial E/F 11/11, intelligence 14/14, Lumi 2/2 and the MD12 immutable trigger and 2/2 constraints. An empty integrity report cannot establish a populated business journey.

## A.2 · Capability inventory

Implemented means present with inherited evidence in the stated scope. Partial means a named gap remains. Mock-only means simulated delivery or execution. Unverified requires additional evidence. Blocked requires a gate to clear. Deferred work is outside MD13. A capability can have separate statuses for different uses.

| Actor and capability | Status | Evidence or boundary | Follow-up |
|---|---|---|---|
| Buyer accounts, session generation and recovery | Implemented | MD2 and MD8 identity services | T01, T16 |
| Buyer phone registration, WhatsApp OTP and SMS fallback | Mock-only | MD8 gateway, no real number verification | T01 |
| Buyer product search, fractional basket, seller comparison, quotes and checkout | Implemented | MD3/4 commercial and order services | T02–T05 |
| Buyer GPS and address selection | Partial | Browser and synthetic geography covered, Ghana accuracy outstanding | T02 |
| Seller-owned stores, independent prices, inventory and order preparation | Implemented | MD3 stock history and MD4 seller orders | T06 |
| Seller notifications and payment receipt | Mock-only | No live provider or bank confirmation | T13–T14 |
| Errand personnel assignments, spending authorization, receipts, exceptions and handoff | Implemented | MD5 assignment, market, MFA and commitment checks | T07–T08 |
| QA inspection, consolidation, packaging, release and two-sided custody | Implemented | MD6 independent checks and package evidence | T09–T10 |
| Driver assignment, incident and delivery evidence | Implemented | MD7 assignment and safe-stop boundaries | T11 |
| Live navigation and background tracking on Ghana networks | Unverified | Mock route construction and synthetic tracking do not establish device behavior | T11, T18 |
| Customer support intake, scoped queues, handover, escalation and status | Implemented | MD8 case revisions and MD12 drafts | T12 |
| Marketplace operations and incident ownership | Partial | Scoped dashboards exist, staffing, escalation coverage and cross-service alarms need rehearsal | T12, T19 |
| Financial operations, ledger, adjustments, settlement and reconciliation | Mock-only | MD9 immutable journals, independent approvals and simulated callbacks | T05, T13 |
| Administrators, governed grants, staff MFA and suspension | Implemented | MD2 scoped decisions, no invitation authority inferred | T16 |
| Founder invitation controls, cohort management and defect intake | Blocked | No demonstrated end-to-end private enrollment gate | T01, T16, T20 |
| Market observers, published references and opted-in price digests | Partial | MD10 publication controls, synthetic delivery and no Ghana field validation | T14 |
| Lumi across roles, task review and handoff | Mock-only | MD11/12 bounded grammar, scoped services and one-use continuation | T15–T17 |
| Production payments, external messaging and commercial operations | Deferred | MD14 provider and policy approval, MD15 launch decision | Separate authorization |
| Advanced voice, prediction and native apps | Deferred | MD16 and MD17 | Preserve V2 sequence |

## A.3 · Integrated journey and failure boundaries

Use the existing Django services as the source of truth. All mutations require current actor, grant, scope, state, version, domain prerequisites and idempotency checks. The PWA and Lumi must reach the same domain decisions. No new order engine, parallel inventory ledger or assistant-only approval path.

| Handoff | Authoritative behavior | Seam to verify in C |
|---|---|---|
| Entry → identity → workspace | Admission before enrollment, MD8 claim and MD2 grant after authentication | Both registration routes, recovery, account switching and reopened sessions obey the same admission decision |
| Market → offer → cart → quote | MD7 eligible market, MD3 standardized quantities and price revision, MD4 cart and signed quote | Mismatched market, stock change or stale quote requires a new review |
| Order → funding → seller | MD4 order lifecycle and MD9 verified posted funding in payment-enabled fixtures | Repeat a callback after timeout. No second journal, duplicate order or early fulfillment |
| Seller → errand → QA | Seller groups, assigned runs, spending commitments, approved exceptions, independent observations | A refused line cannot silently reappear in a consolidated package |
| Package → custody → driver | Manifest, seal, release, driver assignment, custody receipt and proof | Reassignment invalidates old authority. Mismatch stops pickup and dispatch |
| Delivery → financial review → support | Evidence, adjustments, settlement lines, reconciliation and case ownership | Physical completion alone cannot authorize a refund, transfer or reconciliation decision |
| Domain event → outbox → mock delivery | MD8 consent and template scope, deduplication, provider outcome | No retry cascade or unapproved SMS after ambiguous delivery |
| MD10 observation → publication → Lumi | Fresh, eligible, comparable references only. MD12 rechecks every command at confirmation | A withdrawn price or revoked grant invalidates stale advice or action |

**Specific integration gaps.** Existing fulfillment fixture tests can run with payment execution disabled, while MD9 mock funding requires posted evidence. Build one linked C.10 scenario with mock funding enabled throughout. The 69 approved originals were previously validated outside Git. A fresh seed alone produced zero approved images. Rehearse importing the reviewed archive in isolated storage before UAT. The MD12 console delegates receipts, formal QA and checkout to existing workspaces. Verify the return journey and preserve unsent input safely. MD8 and MD12 support services cover part of the legacy operations scope. Keep remaining staffing and operating-policy decisions visible.

## A.4 · Proposed topology and preliminary requirements

[Settings](../../marketflow_project/settings.py) accept development, test and production. Development may explicitly enable live Mapbox. Production disables synthetic Lumi, while secure session cookies, CSRF cookies and HTTPS redirect currently depend on production mode. **Do not expose a development server or relax production restrictions to host alpha.** B should propose a distinct private profile with secure transport and independently enforced synthetic-only providers. Review all environment checks in web, worker and scheduler together before adopting a material architecture change.

| Boundary | Development | Automated testing | Private alpha proposal | Future production |
|---|---|---|---|---|
| Access | Loopback, developer only | Ephemeral CI or local fixtures | Private TLS origin, restricted network, named cohort only | Separate approved public origin |
| Database | Disposable synthetic PostgreSQL | Fresh PostgreSQL and separate spatial qualification | Dedicated PostGIS database, application and migration accounts separated | Separate hosts, credentials and data |
| Cache and broker | Local Redis | Unique queues and disposable databases per run | Dedicated Redis service, credentials, cache prefix, tracking keys, queues and scheduler | Separate service and workers |
| Media | Fixture root | Per-run temporary root | Separate private evidence storage, reviewed public catalog, encrypted backups | No shared bucket or restore source |
| Secrets | Local synthetic keys | Generated per run | Environment-specific signing, session, encryption and MFA keys | Separate managed keys |
| Providers | Explicit mocks for MD13 | Block external requests | Deny external egress by default, mail sink, mock maps, communications, payment and Lumi | Disabled pending separate approval |

- Proposed path: restricted ingress → TLS proxy → Django HTTP and authenticated tracking sockets → PostgreSQL/PostGIS. Redis supports scoped tracking and separate Celery queues. Workers read authorized records by ID. Persistent outboxes and task evidence drive recovery. Redis is never the financial record.
- Require a distinct origin, host-only cookies, separate service-worker scope, exact allowed hosts and trusted origins. Avoid shared parent-domain credentials. Deny cross-environment database URLs, storage roots and broker credentials at startup. Fail closed when an environment marker, synthetic dataset marker or mock budget is missing. Validate a negative startup matrix in B.
- Use one isolated web/ASGI service, worker pool, single scheduler, PostgreSQL/PostGIS service, Redis, evidence store, restricted monitoring and independent recovery target for sizing. Size CPU, RAM, disk, transfer and queues after D measures concurrency and upload volume. No cost commitment. Evaluate Hetzner in B against latency from Ghana, backup independence, restore capability and operating cost. No hosting choice made.
- Entry to a future alpha environment requires B isolation evidence and founder authorization. No real account import, production snapshot, externally reachable URL, purchase or provisioning in A.

## A.5 · Invitation and revocation contract for F

1. Default closed. Founder approves cohort, expiry, allowed market and intended role. Start with a staff-only synthetic dry run. The suggested 23-person, one-market cohort remains an unapproved capacity scenario.
2. Generate a single-use opaque invitation with a server-side digest, purpose, expiry, issuing actor, environment and synthetic identity binding. Never store the bearer value in logs or analytics. Bind a pending invitation to a short-lived server session. Proposed lifetime 24 hours, subject to approval.
3. Apply the same admission policy before both /accounts/phone/register/ and /accounts/register/, direct POST, activation and any enrollment APIs. Keep legacy registration closed unless it implements identical controls. Phone-first mock WhatsApp OTP, authorized SMS fallback and ordinary-user optional email remain intact.
4. Atomically lock the invitation, verify identity and capacity, consume once and record membership and audit evidence. Reject mismatched, revoked, repeated or expired claims with generic errors. Reissue revokes the old invitation. Concurrent redemption must produce one membership.
5. Admission never grants a seller store, employment, market scope or financial authority. Apply MD2 approvals, staff email verification and fresh MFA independently. No privilege selection from request parameters. Founder and operations reviewers use individual accounts.
6. Revalidate membership at login, recovery, workspace switch, private file access, socket subscription, handoff, background processing and sensitive confirmation. Enforce the intersection of membership, live role grant and resource ownership. Staff-only administration remains independently protected.
7. Membership moves from active to suspended, removed or expired. Suspension increments session generation, disconnects tracking, invalidates pending handoffs and rejects queued mutations. Reinstatement requires a fresh decision and login. Removal preserves immutable evidence and follows the approved retention policy.
8. Emergency close blocks redemption and tester access, stops dispatch, purges no evidence and permits only authorized containment and recovery. Test revocation during checkout, during a route and between review and confirmation. Never send invitations during implementation without founder approval.

## A.6 · Security and privacy review

| Data boundary | Inherited protection | Remaining evidence and containment |
|---|---|---|
| Identity and recovery | Verified phone claim, role generation, MFA | Test all enrollment routes, stale cookies, abandoned sessions and identity changes. Suspend access on mismatch |
| Addresses and tracking | Assigned role, consent and scoped projection | Check revocation, location expiry and background transitions on actual devices. Stop streams on reassignment |
| Uploads and private evidence | Catalog approval and workflow-specific validation | Separate catalog from receipts, QA photos and delivery proof. Recheck ownership on retrieval, size, decoding, metadata and retention. Reject unqualified files |
| Money and operational records | Immutable journals, scoped reviewers, versioned evidence | Reconcile disputed, duplicate and partial outcomes. Freeze affected operations on imbalance and retain trace IDs |
| Lumi and messaging | Encrypted expiring context, metadata-only handoffs, replay controls | Prove no raw prompts, OTPs, messages, tokens or addresses reach logs, queue payloads, telemetry or feedback attachments |
| PWA and shared devices | [Service worker](../../static/pwa/sw.js) caches the anonymous offline shell only | Verify logout, browser history, role transition and cache upgrades on Android and iOS. Never queue irreversible actions offline |
| Backups and diagnostics | Existing integrity commands and scoped audit trail | Restrict operators, encrypt copies, isolate keys, rehearse rotation and restoration. Publish only redacted aggregates |

No independent security assessment or live validation was performed in A. Obtain founder decisions on retention, erasure exceptions, incident escalation, food handling, substitutions and dispute procedures before applicable use. Preserve evidence under approved holds. Use synthetic identifiers in screenshots and store detailed findings privately.
