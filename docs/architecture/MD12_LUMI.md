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
