# MD12 A • Governed task execution

[Approved seven-batch plan](../roadmap/MD12_LUMI.md) · [MD11](MD11_LUMI.md)

## Discovery and scope

MD1 provides authenticated PWA entry and manual alternatives. No new URL, prompt parser, UI or webhook in A. MD11 orchestration and mock provider remain outside the confirmation path. Retain intent validation, safety filtering, user suspension and encrypted context. Only trusted server code may call execution.propose, review or advance. Never serialize event models to a client or provide review tokens to a model. Future HTTP adapters must enforce CSRF, fresh authenticated sessions and explicit human input.

| Resource | Required MD2 grant and MD11 reference | Domain boundary |
| --- | --- | --- |
| order | BUYER SELF, owned order in active market | MD4 order status only. B must reuse cart.expected_revision, ordering.purchase_quantity, prepare_quote, place_order and quotation fingerprints. |
| store | SELLER OWNED, active seller and owned store in market | Store status only. C must use MD3 catalog_policy, measurements, inventory.set_seller_stock and offer price history with new product version bindings. |
| collection | ERRAND APPROVED MARKET, verified email, MFA and live assignment | MD5 assignment status only. Preserve procurement.command, spending and handoff checks in D. |
| delivery | DRIVER APPROVED ASSIGNED, active assignment and matching market | MD7 assignment status only. No coordinates or navigation. Retain location consent and Mapbox adapter in D. |
| none | QA / ADMIN_STAFF | Denied pending scoped MD6 qa_inspection, packaging, custody and operations adapters in D/E. |

No role receives MD8 inbound identity as execution authority. Preserve consent and support routing in E. No MD9 money capability. Use independent statement permissions for future financial reads. MD10 reference eligibility, suppression and briefing opt-in remain authoritative. No inferred price or assignment.

## Contracts and state

Use PostgreSQL with an isolated synthetic dataset only. Set MD12_SYNTHETIC=1 alongside MD11 mock mode, stop disabled and an isolated context key in test or development. This switch is an operator assertion of dataset isolation. No production mode. Suspend a comma-separated list of exact capability names with MD12_SUSPEND, or stop all with MD11_LUMI_STOP=1 and restart all processes. Expiration can continue independently.

The MD11 read registry supplies four scopes. Each has five version-1 allowlisted task names. A target requires every preceding step once in order. The last sealed completed count records successful predecessors. Never accept caller-selected dependencies, handlers, dynamic plans or provider output. Each call rechecks live context, session generation, grant, assignment, locked resource and market. The caller supplies the current Django actor after session middleware. No background business execution.

| Tier | Suffix | Authorized result |
| --- | --- | --- |
| 0 | guide | Local informational receipt |
| 1 | inspect | MD11 scoped read and audit receipt |
| 2 | draft | Normalized fixture digest |
| 3 | mark | Separately confirmed synthetic checkpoint, cancellable before attestation |
| 4 | attest | Fresh confirmation for final synthetic receipt |
| 5 | unregistered | Deny, use independent human workflow |

Guide and inspect accept an empty object. Higher targets require exactly quantity (positive kg to three decimal places), unit kg, amount (positive GHS to two places) and currency GHS as strings. These numbers are fixture inputs only. No charge, stock, cart, order or seller record changes. No stored raw payload. Supply the same normalized data again when continuing. The receipt contains task UUID, sequence, state and completed count. Review returns normalized input, step, revision, expiry and a purpose-specific proof. Bind the proof to the sealed event including task UUID4, sequence, actor, conversation, scoped resource snapshot, plan version, target, payload digest and five-minute deadline. A previous step, changed amount, MD11 acknowledgement or stale revision cannot satisfy it.

Proposed → optional clarification → drafted → optional awaiting confirmation → authorized → executing → next draft or completed. Clarify once. Each confirmed step consumes its own revision under the actor lock. Cancel or escalate active tasks. Replan by cancelling and proposing with a fresh UUID. A changed resource requires fresh review. A validation failure rolls back the step savepoint and records failed or partial according to preceding receipts. Unexpected exceptions roll back the entire call. Retry with the same key and input to recover the last committed receipt. Never retry a stale approval automatically. Ten new plans per actor per minute, five steps maximum, zero provider calls and zero pesewa budget.

## Operations

Apply core_app 0058 after 0057 using manage.py migrate. PostgreSQL rejects update and delete. Stream positions are unique. The application checks signed state and allowed transitions. Keep database write credentials isolated. Rollback requires an empty stream, otherwise disable execution and roll forward. Protect signing keys and preserve audit rows. Conversation removal leaves only identifiers, digests and restricted evidence. Retention and key rotation procedures need qualification before real data.

Use execution.health() for aggregate state counts and the zero-call budget. Investigate partial, failed or escalated streams through restricted AuditEvent correlation IDs. Dispatch core_app.lumi.execution.expire_tasks on the existing Redis/Celery infrastructure with no arguments. Each pass expires up to 100 overdue streams under actor locks. Repeat until drained. Late acknowledgement and two bounded operational retries reuse MD11 worker options. No schedule enabled. An interrupted interactive action requires a fresh authorized caller. Rehearse real broker delivery, load, migration reversal and strict PostGIS in G.

## B • Buyer commerce adapter

Use core_app.lumi.buyer from trusted authenticated PWA code only. Same MD11 and MD12 switches as A. A dedicated isolated fixture database remains mandatory. MD12_SUSPEND accepts buyer or buyer.<operation>, including buyer.checkout. The MD11 owner gate, database session, selected market, context binding and buyer grant are required. No new URL, webhook, automated checkout or model access to proofs. F must separate review and explicit confirmation through CSRF-protected POST actions and keep private previews out of logs, model messages and broker payloads.

1. markets ranks Ghana markets via the coarse MD7 point. Distance is available for confirmed nearby markets only. select starts a fresh scoped conversation. It never moves cart contents. discover uses exact active names, codes or catalog aliases. Choose among ambiguous results. Compare seller offers at one quantity by total or rating. Ratings with no positive value are unknown. Seller offers are distinct from MD10 reference prices.
2. shopping accepts up to twenty comma/and-separated items, for example “GH₵150, buy two kilograms of tomatoes and half a kilogram of onions”. It handles a limited English quantity vocabulary and gram conversion. Edit and resubmit the text to revise a draft. Unknown products, unsupported units and inventory gaps require clarification. No inferred recipe or substitution. Each offer shows a standalone fee. The estimate uses the cheapest eligible lines and applies MD4 delivery once. Smaller quantities are suggestions only. Delivery eligibility and final terms depend on checkout.
3. basket returns the current session revision and flags unavailable IDs. prepare requires a UUID4 and exactly the fields declared in FIELDS. Use add, set, remove, checkout or case. Keep the returned preview, approval and task private. confirm accepts the identical arguments and approval plus preview.quote for checkout. discard withdraws an unused review. A successful task consumes its revision once. Replays are denied. On connection loss reload the cart, owned orders or support cases before a new proposal. Failed validations roll back atomically. Abandoned tasks expire via A.
4. Checkout reviews MD4 merchant lines, GHS fees and total, address and contact. Saved destinations use MD7 zone rules. Unzoned legacy checkout retains manual address entry. MD4 revalidates the quote and performs the synthetic order and reservation inside the same transaction as clearing the cart and writing evidence. No new payment integration. Price, stock, session, contact, scope or revision changes require fresh review.
5. reorder requires an owned noncancelled order with matching quote evidence. It checks current identity, seller, measurement, stock, price and destination eligibility. No automatic additions. status projects seller preparation and MD5/6 party progress. Optional MD7 tracking requires the existing sharing controls. Missing, damaged and incorrect products and cancellation requests use MD8 encrypted support cases. Cancellation is a request for human review only. Require the MD8 mock gateway and independent support key.

No schema change. The signed B task stream uses the A event controls and its own domain preview and execution functions. B does not expose the general rehearsal runner as a commercial handler. The adapter supports structured commands and bounded shopping text. General intent routing, visuals, cross-channel journeys and integrated provider testing remain later milestones.

## C • Seller commerce adapter

Use core_app.lumi.seller only from a trusted authenticated PWA in an explicitly isolated synthetic environment. A and B deployment restrictions remain in force. MD12_SUSPEND accepts seller or seller.<operation>. No endpoint, messaging job, marketplace automation or new database permission. Pass the current request after Django authentication and MD2 session and workspace middleware. Never return approval material to a model. The future F review surface must protect POST actions with CSRF and require explicit human input.

- **C.1** select returns a store choice when multiple active owned stores qualify. A chosen store starts an encrypted store and market context. Each operation locks the actor, context, grant, market, store and seller and verifies ownership again. Session revocation, workspace change, inactive store, expired context and ownership transfer invalidate the operation.
- **C.2** catalog searches active approved categories and supported units. listing_draft checks same-store catalog duplicates, approved imagery, proposed GHS regular price and available quantity. Drafts are returned for editing. Publishing stays in the existing seller workspace.
- **C.3–4** stock and detail reuse seller workspace minimums, low-stock thresholds and matching reservations. Movements and price observations are limited to matching seller, market, store and measurement. add and damage are deltas. correct and reconcile specify absolute available stock. No physical stock inference or alteration of reservations. Availability toggles require a valid catalog mapping to reactivate. Stock history uses MD3 ADJUSTMENT with a separate action-specific audit.
- **C.5–6** price requires exact before and after strings in GHS, matching unit and effective=now. Preserve discounts and show the resulting effective price. Only MD10 seller_insights can supply comparison points. Filter by market, catalog, retail eligibility, unit and expiry. Surface source, observation time, coverage and movement only where released. Missing reference means insufficient verified data. There is no automatic repricing.
- **C.7** accept and ready delegate to MD4 seller_transition, including funding and lifecycle checks. exception records one owned item and a closed reason code in AuditEvent for human review. It never changes stock, funding or fulfillment status. No customer contact or other seller lines. A group spanning stores must use the existing seller workspace for group-wide decisions.
- **C.8** business returns 1–31 days of Accra order-date cohorts. GMV counts noncancelled quoted lines attributable to the selected store, including the store's own share of split groups. Completed and pending counts describe the current state of those cohorts. MD9 owner statements show up to 100 allocations for wholly attributable groups only. Show a deduction only for a posted allocation that reconciles to the exact seller subtotal. Preserve the distinction between GMV, obligations and recorded transfers. No money action.
- **C.9** briefing is on demand only. Include selected-store sales, outstanding decisions, exceptions, reported items and stock alerts. Include market references only for an explicit matching briefing preference and enabled mock intelligence. No external send or consent change.

For a mutation call prepare with the exact FIELDS schema and fresh UUID4. Review proposed values and consequences, then confirm with the identical payload and scoped proof, or discard. Isolation, five-minute expiration, ten proposals per minute, append-only events and worker cleanup reuse A. Recompute the locked preview including revisions before execution. Stale or consumed proofs require fresh review. Failed domain transactions roll back. Use manual workflows for exceptions and ambiguous outcomes. No migration.

## D • Assigned personnel assistance

Use core_app.lumi.personnel from trusted authenticated personnel PWA code in isolated synthetic environments. The MD11 mock configuration, MD12_SYNTHETIC switch, PostgreSQL, MD2 middleware and active database session are required. Suspend personnel or personnel.<operation> via MD12_SUSPEND. No HTTP entry point, free-form command execution, background mutation, message delivery or external transport. F must protect review and confirmation with CSRF and separate user gestures. Keep proof images, addresses, route parameters, observations, seals and approval material out of model inputs, browser caches, logs and brokers.

### D.1–5 • Context, spending and market intelligence

- start creates a market-bound encrypted conversation. queue resolves current grants and live assignments. Staff require current MFA matching their session, verified email and approved scope. Driver access additionally checks the approved driver grant, active profile and a fresh safe-stop assertion. The assertion is human input, not a measured vehicle state. Driver availability is reported from the profile. No fabricated shift times.
- ERRAND queue uses MD5 visibility, active assignments and order status. purchases orders planned lines by immutable identifier and shows store, product, unit, quantity and live authorization. Queue order is assignment time and does not imply an optimized route. budget consumes outstanding commitments under MD5 rules. No new commitment, expense approval or ceiling increase.
- receipt requires a current worker commitment, exact reference, reconciled original quantities and units, rounded GHS line totals within the commitment and a supplied photo. Revalidate cumulative quantities, budget and sanitized photo digest at confirmation. MD5 stores the private evidence for independent review. Never convert receipt costs into public market observations.
- discrepancy accepts original-line shortage, unavailability, damage, wrong item and price variance. MD5 validates conditions and holds. alternatives returns a nonbinding request draft with eligible same-store and seller options at the original quantity within the quoted line amount. Only independent operations may create the formal MD5 proposal. Existing party review and commercial restrictions remain in force.
- ADMIN_STAFF is limited here to the independent MD10 PRICE_COLLECT duty. observation checks today's scoped task, product, exact measure and amount and reports an existing receipt. observe requires the actual timestamp and public-origin attestation. MD10 validates and routes evidence for independent review. No verification or publication action.

### D.6–9 • Inspection, custody and delivery

- QA uses assigned, eligible plans. inspection returns the original policy checklist and validates supplied observations, reasons and evidence through MD6. Missing lines and damage are identified. A preview does not persist a quality decision. The authorized inspector must submit through the independent QA workspace.
- packing requires approved inspection ownership and validates original allocations, observed item counts and manifest consistency. Only package identifiers and seal presence are shown. No expected seal strings or prefilled physical assertions. Sealing and release remain in the packaging workspace. offer and receive require independently entered identifiers, observed seals and intact flags, an accepted current dispatch and the existing two-party custody service. package_issue uses MD6 to record an actual package discrepancy and place the order in dispute.
- Every driver call including confirmation needs stopped=True. delivery applies MD6 contact eligibility, omits the phone field, gates instructions and address and offers fixed MD7 notification drafts only when coordination is allowed. directions builds a private mock Mapbox request from the recorded dispatch pickup and eligible destination. No live navigation launch, ETA or routing charge. The existing assignment workspace is the manual fallback.
- incident records a restricted audit report for delay, recipient, address, package or vehicle assistance. No automatic contact, status change or support dispatch. Use package_issue for a custody hold. out_for_delivery and delivered use the driver command service under order, profile and assignment locks. Completion requires physical handoff confirmation, an allowed recipient category and a supplied private photograph. earnings is limited to the driver's own market-scoped MD9 statements, up to 100 entries, distinguishing recorded transfers from instructions. No payout authority.

### Confirmation and recovery

Use prepare with the exact ACTIONS schema, resource ID and UUID4. The resource is an assignment ID for procurement and drivers, inspection plan ID for QA or collection UUID for MD10. Show proposed input and preview privately. Call confirm with the same input, resource, approval and matching evidence or discard the review. Recheck role, session, conversation, market, assignments, domain versions and evidence on each call. Five-minute expiry, ten proposals per minute, append-only audit and expiration recovery reuse A. Domain failures roll back the transaction. Refresh current assignments and retained evidence before retrying. No new migration or dependency.

## Batch E • Operations and channel continuity

- E.1–2. core_app/lumi/operations.py checks the active staff session, MFA, market and desk-specific capabilities before projecting bounded workload summaries. Management reporting does not imply financial access. Age and idle times indicate service pressure without defining a contractual SLA.
- E.3. Investigation drafts identify records for human review across inventory, procurement, quality, delivery and reconciliation. Catalog access requires separate grants. Findings never establish liability or trigger a financial adjustment.
- E.4. Buyer support drafts classify issues against owned orders, suggest responses and identify evidence. Case status is scoped to the requester. MD8 remains authoritative for case transitions.
- E.5–6. core_app/lumi/continuity.py uses eligible published MD10 references, comparable measurements and time windows for comparisons and seven-day history. Missing or withdrawn evidence cannot supply an estimate. Daily views require opt-in and role checks. Private seller and personnel records stay separate from public intelligence.
- E.7. MD8 mock intake accepts signed event, claim and intent metadata only. Product search, shopping lists, order and price inquiries, support and seller briefing continue in the authenticated PWA. Supply arguments there. The gateway stores no free-form message or continuation secret. No outbound delivery.
- E.8. Issue and resume require authenticated context. A single-use proof expires within 120 seconds and cannot extend the five-minute inbound window. Recheck identity, conversation, session, grants and source on resume. Failed dispatch rolls back consumption. Task references can follow an authorized user across devices. Transaction approvals stay on the originating session.
- E.9. Redacted queues expose ownership, elapsed time and pending work. Explicit confirmation and MD8 revision checks govern takeover and escalation. Independent review remains required. No automated resolution, refund or sanction.
- E.10. See CURRENT_PROGRESS for targeted PostgreSQL evidence. Browser and integrated provider-failure qualification remain in G.

## Batch F • Authenticated commerce screens

The founder approved the eight paired F.1 desktop and mobile boards and recommendations. F.2–F.10 use the existing private workspace and dock at /assistant/. Open a market or store from the synthetic workspace. Entry requires local MD11 mock configuration with the stop switch off, PostgreSQL and explicit MD12_SYNTHETIC=1. The workspace suspension key disables the MD12 panels. Role, action and channel suspensions still apply. Live providers remain disabled.

### User journeys

- F.2. The buyer can type “1 kg tomato, 1 kg onion” using actual catalog names, aliases or codes. Use the list editor or the scoped composer. Quantity buttons follow the catalog increment and refresh the list on the server. The budget uses the lowest eligible offers and estimated delivery. Reviewing one seller's line recalculates the actual cart including existing items. Each addition or removal requires confirmation. Checkout preview links to the ordinary cart. No payment control. Only approved product media are used in the scoped list.
- F.3. Owned stores expose private sales, pending orders, statement rows, availability and stock alerts. Review a listing to see effective price and eligible published references. A price proposal shows the old, new and effective prices before explicit confirmation. Remembering the market is optional and reversible. Private briefing selection does not subscribe the seller to messaging.
- F.4. Personnel queues recheck the current role and scope. Pick lists show commitments and remaining authorized spend. Receipt evidence, discrepancy submission and formal inspection use existing governed workspaces. QA can check inspection and packing lists. On-screen ticks are temporary. Drivers must affirm a safe stop for each request. Navigation validates the mock route without exposing provider parameters. Incident submission requires a separate review. Support reply drafts are unsent. Claiming or escalating a case requires revision and permission checks.
- F.5. Task Center switches between accessible, unarchived workspace chats. Each view lists up to 50 latest task heads with current and terminal states. A validated shopping draft retains normalized quantities, units, product codes and budget inside expiring encrypted chat storage. Resuming rechecks prices. Approval secrets and free-form shopping prompts are not saved in chat history. Expired or lost review screens require a fresh review.
- F.6. Signed short-lived review data are bound to the session guard and conversation. Buyer, seller and field changes re-enter their existing confirmation services. Case routing uses MD8 and a one-use audit correlation. Old MD11 acknowledgements cannot execute these commands.
- F.7. Workspace suggestions depend on the current role, task and available actions. Suggestions can be ignored. Sample chips remain labeled illustrations.
- F.8. A signed mock intent opens an authenticated, short-lived, single-use continuation. Enter details inside Market Day. Cancellation closes the task. A user must request a fresh mock event after expiry. No chat bodies, access links or authorization proofs in URLs. Communication preferences remain under MD8.
- F.9. Single-column dock and small-screen layouts, theme and text-only controls, focus restoration, loading and offline messages. Retry reloads the conversation without replaying the command. A local empty-state cart illustration is decorative. No offline mutation queue.
- F.10. Run core_app.md12_browser_acceptance explicitly with a local Chromium binary via MD1_CHROMIUM_EXECUTABLE. Fixtures use synthetic data and block external browser traffic. The earlier fulfillment fixtures run with payment execution disabled. Do not use these rehearsal checks as evidence of production readiness.

## Batch G • Synthetic acceptance and MD13 handover

F approved at 3fd90a1131257e1deb22424ed575712870e7f765. Use the draft qualification PR for the exact candidate SHA, final suite counts, Actions run and outstanding findings. A passing structural check alone never authorizes release.

### G.1–G.5 • Evidence matrix

| Principal | Authority rechecked | Acceptance evidence |
|---|---|---|
| Buyer | SELF, active market, owned order, cart version, session, quote | test_md12_buyer, test_md12_panels and test_md12_acceptance exercise discovery through synthetic checkout and reorder, stale approvals and cross-account denial |
| Seller | OWNED store, active listing, pricing and reservation revisions | test_md12_seller exercises stock contention, commercial isolation, orders, statement and price proposals |
| Errand | Approved market grant, MFA, live assignment, commitment and evidence | test_md12_personnel covers spending, receipt replay, exceptions and withdrawal |
| QA | Market grant, MFA, assigned plan and independent inspection | Inspection, package manifest, discrepancy and custody checks in test_md12_personnel and inherited MD6 |
| Driver | Active assigned driver, current dispatch and safe stop | test_md12_personnel and md12_browser_acceptance cover custody, mock directions, evidence and incidents |
| Operations | Market, staff MFA and explicit desk permissions | test_md12_operations covers scoped support, intelligence, discrepancies and separate finance review |
| Mock WhatsApp | Verified claim and signed intent, authenticated destination, single use | test_md12_operations and test_md12_panels cover replay, expiry, cancellation and session changes |
| Worker | Recovery only | md8_worker_acceptance checks duplicate mock delivery, Lumi idempotency and two expiry sweeps. No user mutation replay |

The deterministic G fixture passed seven intent labels, four valid and six clarifying quantity cases, one grounded order lookup and four unsupported or restricted requests. These are scripted cases. They do not estimate real-world model accuracy. MD11 intent tests separately cover entity extraction and ambiguous markets. MD12 plan tests cover capability restrictions, payload changes, concurrency, worker interruption and partial execution. Confirmations require their original scope even when a draft can be resumed elsewhere.

### G.6–G.9 • Reproduction and limits

Use isolated local PostgreSQL and mock settings. Apply all migrations. On an empty disposable copy only, migrate core_app back to 0057 and reapply 0058. On retained data the reverse guard must refuse. Run check_market_intelligence --integrated --require-complete-images --require-mock-config, check_lumi_foundation and check_lumi_tasks on a quiescent copy. The latter streams records using the original application signing configuration and checks trigger, constraints, sequence, transitions, linked audit records, seals and overdue heads. No repair writes. Diagnose failures before resuming workers.

Run the functional and browser labels in the qualification workflow, the explicit worker fixture with loopback Redis, the Mapbox Node contract, marketplace_acceptance --enforce-demo-budget and the unfiltered dependency audit. Preserve check_geospatial_integrity --require-postgis as a separate strict release check. CI uses plain PostgreSQL and a starter catalog. Verify approved media separately using the reviewed archive outside Git.

Local PostgreSQL 16.2 observations, single synthetic run under load. Order read 42 queries / 0.244 s, cart add 73 / 0.492 s and checkout 114 / 0.997 s including preview and confirmation. The read remains under 60 queries and two seconds. Five overdue drafts expired once across two Celery passes and a queue barrier in 0.196 s on loopback Redis 6.2.14. These observations are not sustained throughput or production percentiles. One mock usage unit for the grounded read, zero paid tokens or pesewas. No external model. Maintain request limits, timeout, circuit breaker and zero-cost controls. Retest with realistic data volumes before capacity claims.

### G.10 • Containment and private alpha proposal

1. Stop new requests with MD11_LUMI_STOP=1 and MD12_SYNTHETIC=0. Restart web and worker processes. Preserve database, keys and audit evidence. Revoke compromised grants and sessions independently.
2. Check scoped domain records and immutable task evidence against the last verified backup. Never replay approvals or delete history to force downgrade. Restore only to an isolated database for verification. Prefer a compatible forward fix on retained databases.
3. Require a remediated Pillow build with clean audit and a qualified PostGIS extension and spatial index before release. Retain real-device, screen reader, low-bandwidth, background GPS, Ghana map/provider, recovery, operating policy and staffing gates. No live traffic, funds, notifications, alpha invitations or merge authorized.
4. Proposed MD13 order after founder approval: reproduce exact candidate and clear blockers, rehearse restoration, run physical-device accessibility and low-connectivity journeys, stage a supervised internal synthetic pilot, then review incident response and entry criteria before any invitation. Separate authorization is required for real services or data.
