# MD4 — Order architecture and transaction integrity
## Batch A: discovery and baseline (2026-12-23)
Branch: `feature/md4-order-transaction-foundation`, directly based on accepted MD3 candidate `19f719d1e86c743013454bf2073656d731fd728d`. This batch is read-only discovery, diagnostics and synthetic tests. No new schema, checkout behavior, dependency, payment, commercial policy, workflow change, deployment or merge.

### Existing contracts (retain, not reimplement)
| Boundary | Current implementation | MD4 obligation |
|---|---|---|
| Cart | `buyers_app/views.py`, `core_app/ordering.py`: session dictionary indexed by offer ID; decimal strings; server checks catalog, quantity, price and stock; no reservation merely for cart | Validate malformed/stale cart and concurrent edit semantics, preserve fractional measurement rules and CSRF/role checks |
| Quote | Signed timestamped buyer-bound token, random checkout key, lines sorted by offer, includes offer/store/seller/market/unit/qty/effective price and total; 900-second expiry | Durable contract/version and explicit invalidation; do not change expiration, fee or seller price by assumption |
| Checkout | `place_order` atomic; actor lock followed by ordered store then offer locks; rechecks shopper grant, key, delivery fields, live quote and one market; order + creation event + lines + reserve movements commit together | Preserve rollback and same-key replay. Verify concurrent last-stock attempts on PostgreSQL; no external provider call inside lock/transaction |
| Price | Decimal exact calculation, per-line half-up currency rounding; current fixed GH₵15 delivery fee; snapshot line price/unit/qty/line total, order subtotal/fee/total | Distinguish quote, final charge, actual procurement and settlement; never reconstruct old financial facts from current offers |
| Stock | Available stock reduced at order creation; recorded RESERVE, RELEASE or actual LEGACY_RELEASE; sorted locked offers; post-QA reserve not automatically returned | No automatic expiry/restock/consumption without approved policy; seller available stock is not physical on-hand |
| Seller orchestration | OrderItem.seller_stage PENDING/CONFIRMED/READY; order-wide aggregate only after applicable lines; seller view locks order and scopes own lines | Explicit seller group identity/workflow, cross-seller isolation and aggregate concurrency; no new financial allocation rules |
| Lifecycle | `set_order_status` records customer-safe event but validates status membership, not transition graph; caller locks and gates transitions | Centralize transactional command authority and state prerequisites; preserve existing historical status display |
| QA/packing/driver | QA inspection and packaging are separate; partial/rejected cases held; dispatch assigns versioned driver; pickup/handoff evidence rules | Preserve MD6/7 boundaries, no fabricated completion or location data |
| Support/cancellation | Buyer requests case; authorized seller (single seller) or operations cancellation only pre-QA; repeated cancel releases once | Explicit scoped exception workflow, no implicit refund or stock credit |
| Security | Scoped grants, actor checks, no-cache account/role workspaces; buyer order ownership and scoped seller/QA/driver/operations | Recheck grant and scope inside commands; privacy, no addresses/phones in aggregate diagnostics |

### Actual lifecycle graph
- CREATED -> SELLER_CONFIRMED when all seller lines confirmed or ready; -> QA_PENDING when all ready. Existing historic confirmed line fallback preserved.
- CREATED / SELLER_CONFIRMED -> CANCELLED with actual reservation release. Multi-seller seller cancellation denied; operations handles request.
- QA_PENDING -> QA_APPROVED / QA_PARTIAL / QA_REJECTED. Only fully approved, explicitly packed order -> DRIVER_PENDING_ASSIGNMENT.
- DRIVER_PENDING_ASSIGNMENT -> DRIVER_ASSIGNED -> OUT_FOR_DELIVERY -> DELIVERED (assignment acceptance/pickup and evidence gates). Decline -> DRIVER_PENDING_ASSIGNMENT; exception -> DISPUTED. Scoped operations can dispute non-cancelled orders.
- No unconditional terminal-state promise: operations currently permits dispute after delivery. Do not invent historic events or infer settled/refunded status from fulfillment state.

### Risk register and implementation sequencing
| Risk | Discovery finding | Planned mitigation |
|---|---|---|
| High: checkout replay | Exact token replay resolves existing order only after signature/expiry and current grant checks; distinct fresh keys can place separate orders; session clear is outside DB transaction | B/C: define cart revision and idempotency boundary; test duplicate submission, expiry, lost acknowledgment and stale session; no speculative dedup of intentional separate orders |
| High: monetary limits | Decimal arithmetic already in service, but aggregate totals can exceed database precision; durable currency/fee policy and immutable display identity snapshots absent | C: explicit bounded quote validation; snapshot approved facts, preserve old rows, reject overflow without partial commit |
| High: concurrency | Session read-modify-write can lose updates; checkout locks actor/store/offer, cancellation locks order/line/offer; direct seller command relies on caller locking | B/D/E: specify global lock order per command, test contention and retries explicitly; avoid lock inversion; service-level scope checks |
| High: historical integrity | Order buyer CASCADE and market SET_NULL; line FK PROTECT, tracking CASCADE; monetary rows not protected by MD3's price/stock triggers | C/E: retention and protection design with founder review; no deletion/backfill or guessed snapshots. No change to user deletion policy in A |
| High: order decomposition | No persisted seller-order aggregate or immutable seller/store/catalog display identity; line seller can differ from current mutable listing context | D: proposed seller order identity and per-seller state, deterministic grouping; historical migration preflight and no inferred identity |
| High: exceptions | Partial/rejected QA, disputes, failed delivery, reservation consumption and refunds not fully reconciled | E + MD5–8: preserve explicit hold and human review, independent financial ledger; no silent substitution/refund |
| Medium: observability | Tracking is customer-safe, not full immutable command/actor history; absent legacy events possible | E/G: append-only transition evidence and reconciliation, distinguish historical unknowns from factual drift |
| Medium: scale | Session cart lacks explicit offer count budget; diagnostics scan quiescent data; no order load certification yet | B/G: bounded requests, indexed reads, realistic concurrent and browser scenarios |

### Read-only discovery command
Run `python manage.py check_order_integrity` on a quiescent migrated database. Aggregate-only output, no buyer IDs/contact fields, no mutations. Nonzero exit for keyed orders without lines/market, duplicate keyed offer groups, unknown keyed status/stage, or cancelled keyed lines with positive reservation. These represent current checkout structure, not a general historical correctness verdict. Review-only: unkeyed history, missing creation/tracking evidence, latest event mismatch, QA quantity above requested, current seller drift. These may reflect legacy/imported records and require investigation, never automatic repair; check missing market against historical market deletion. Run `check_marketplace_readiness --require-postgresql --require-complete-images` separately for monetary/stock/catalog integrity. A clean empty data report is not validation of real transactions; synthetic tests exercise actual checkout and cancellation plus deliberate inconsistencies.

### Remaining batches (proposed bounded scope; approve each before implementation)
B — intelligent shopping cart and quantity governance: canonical bounded cart, decimal validation, stale/revision behavior, isolation and usable feedback.
C — dynamic checkout, quotes and order validation: durable versioned quote proposal, financial bounds, explicit snapshots, atomic checkout/replay/rollback.
D — multi-seller orchestration and decomposition: seller order grouping, state synchronization, scoped retrieval and concurrent transitions.
E — lifecycle, cancellation and exceptions: transition policy, audit/history, cancellation safety, operational escalation and downstream handoff contracts.
F — premium buyer and seller transaction UX: mobile-first cart/checkout/order pages, readable breakdown and state guidance, accessible light/dark experience.
G — integrated acceptance: PostgreSQL concurrency and recovery, financial reconciliation, role boundaries, responsive browser acceptance, demo budgets and mandatory release gates.

### Founder policy gates (not decided by discovery)
Retain one-market checkout, fixed GH₵15 delivery fee and 15-minute quote expiry until explicit changes are approved. Cross-market availability, delivery fee formula, tax/commission, rounding allocations, quote/reservation expiry and release, per-seller cancellation, substitution and partial fulfillment, actual procurement price variance, retention/deletion, payment authorization/refund/settlement sequencing require product decisions before any such behavior is implemented. Payment provider and monetary movement belong to MD8; physical procurement MD5, QA/custody MD6, navigation/tracking MD7. No provider integration, synthetic production records or real fund movement.

Inherited MD3 release blockers: unresolved Pillow 13.0.0 advisory reported by pip-audit (no fix listed in recorded output); qualification workflow expansion not published; required CI, branch protection and production governance review outstanding. Founder approved development continuation, not production readiness. Freeze discretionary CI and do not merge.
