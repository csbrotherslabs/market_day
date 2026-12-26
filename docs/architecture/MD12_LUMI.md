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
