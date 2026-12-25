# MD9 — Payments, Mobile Money, Financial Governance, Seller Settlements & Reconciliation

Founder-approved seven batches, ten subtasks each. See [ADR-009](decisions/ADR-009-PAYMENTS-FINANCIAL-GOVERNANCE.md). Starting checkpoint MD8 `423f211383441f894a055073984aef79b6d5bff2`, founder reported targeted MD8 B/C 31/31. A–F targeted validation only; G full acceptance; no discretionary CI, merge or production activation. MD9 replaces the original unassigned payments slot; earlier legacy MD9 operations/support scope is retained as a future scope (some delivered MD8), later numbering pending explicit roadmap review.

## A.1 Existing boundaries
| Source | Financial meaning and preserved contract |
|---|---|
| CheckoutQuote, Order, OrderItem; ordering.py, quotations.py, inventory.py | Durable quote, exact observed GHS amounts, locked creation/reservation and key replay, one market. A checkout is NOT proof of payment. No price or stock change. |
| SellerOrder, seller_orders.py | Immutable seller subtotal, independent preparation; not payable or actual settlement. |
| ProcurementAuthorization, ProcurementCommitment, ProcurementReceipt, ReceiptReview; procurement_spending.py | Authorized ceiling, commitment and receipt evidence, not provider transfers or actual settled cash. Separate advances, reimbursements and returns; do not double-pay sellers already paid by errand. |
| QA, packaging, custody, delivery | Observed quantities, exceptions and exact custody/delivery attestations determine future eligibility but do not move funds. |
| RoleGrant, OperationalCapability, staff authority/MFA | Explicit independent finance permissions; no implicit finance access for ops/admin/seller/QA/driver or phone OTP. |
| MD8 | Consent-redacted transactional notifications only after actual authorized financial events, no secrets or direct WhatsApp/Lumi money movement. |

## A.2 Provider and execution boundary
`core_app.payments.contracts` defines opaque UUID requests, operation/channel, exact minor amount/currency, refund collection linkage, distinct submission receipt vs observation, and paged synthetic statement. Mock provider is deterministic, accepts no network dependencies or account identifiers, bounds per-instance submissions, rejects conflicts, retains uncertainty and caps synthetic refunds including pending/unknown. A process-local bounded simulator is NOT a durable idempotency store, accounting proof, provider reconciliation or a shared budget. No HTTP, worker, live endpoint, hosted redirect or actual provider credential. C will add durable intents/webhooks, re-verification, deduplication and recovery; signed callbacks and independent server status/amount/currency/provider/merchant reference must all match. Provider verification is not bank settlement or payout eligibility.

## A.3 Qualification
See ADR candidate matrix. Obtain current exact Ghana provider capability/rates, legal entity approval, funds flow and evidence, verify settlement/refund/payout limits, support, card hosted checkout data boundary, email optional compatibility and Ghana network coverage with explicit budget/approval before live. No store of value, unlicensed custody, or real escrow design.

## A.4 Money
GHS only, exact two-decimal storage/external amounts, integer pesewas, reject floats/bools, nonfinite, overprecision, negatives and transaction amounts beyond existing 10-digit/2-decimal order limit. Exact conversion never rounds a mismatched provider amount. Explicit calculation half-up consistent with MD1/MD4; never recalculate historical price from live offer. Debit/credit sign represented by side, not negative amount. B will define larger bounded reporting aggregates separately. Allocate from original rounded line amounts; if approved proportional allocation needed, use integer pesewas with largest remainder and stable immutable key tie-break, sum exactly to original amount, no arbitrary rounding loss or refund over cap. No new rates.

## A.5 Lifecycle and posting contract
Independent collection graph initiated -> pending/uncertain -> verified or failed. Cancel/expire only before initiation to provider; pending/uncertain must reconcile, not retry blindly. Adjustment graph requested -> approved -> submitted/uncertain -> confirmed/failed; settlement graph held -> eligible -> prepared -> approved -> disbursement pending/uncertain -> settled/failed. Refund and payout each use independent records, not mutation of collection. Verification/status transition graph alone is not authorization. Reversals/corrections are linked new accounting entries. B: double-entry balanced per currency, immutable journals/lines, unique evidence refs, no journal posting for pending, deterministic lock ordering, atomic commit. Proposed accounts (subject to accountant qualification): external provider clearing, cash/settlement clearing, buyer unallocated/refundable liability, seller payable, procurement advance/expense, delivery/errand payable, approved revenue, provider fees. No ledger or opening balance inferred in A. Example collection debit provider clearing/credit buyer liability; actual allocation/recognition depends approved funds-flow and accounting rules.

## A.6 Commercial policy
Immutable versioned in-memory draft registry; names/fields for commission bps, fees, delivery/tax/refund/compensation/procurement/processing policy IDs and cadence. Missing differs from zero. Draft cannot calculate; only explicit complete synthetic fixture accepted, no active approved policy type, persistence/activation or calculation consumer. Later durable versioning and separate approval, no retroactive changes. Founder to approve rates, liable parties, funds flow, commission/fees/tax, cancellations/refunds, spending/advances, substitution differences, compensation, payout cadence, chargebacks, holds and cash-on-delivery before actual commerce.

## A.7 Authority
Migration 0045 extends capability choices/constraint; no grant issuance or data backfill. Existing governor issuance requires market scope, FINANCE_READ and at most one action code; dedicated gate rechecks verified email, active approved role/market Ghana, fresh MFA (<15 minutes), no incompatible duties, distinct previous actors/beneficiaries. Generic operations helpers intentionally cannot authorize finance. Later commands must load immutable actor IDs from authoritative evidence, not request input, lock actor(s) in canonical order and recheck scope/freshness. Status changes/approval references must be atomic with evidence. No new public endpoint.

## A.8 Security and privacy
Only synthetic opaque IDs; no credentials, contact, raw provider response, secret payment destination or personal data in service logs/diagnostics; no provider SDK added. Production config rejects mock and live. Future provider integration hosted payment/PIN, least-privilege environment secret store, signed webhook replay protection, transaction uniqueness, secure payouts, no sensitive browser caching, scoped exports, retention and privacy review. No AI or support override.

## A.9 Historical migration and future order integration
0045 capability constraint only, downgrade refuses retained finance capabilities. No order/stock/quote/payment/receipt/role rows written or inferred; prior historical orders unobserved, not certified paid. C will introduce immutable server-owned financial workflow version 0 legacy/1 payment-required, atomic durable intent and quote binding, separate pending order funding gate, lock and recheck confirmed funding before seller fulfillment/procurement/dispatch. Preserve MD4 stock and lifecycle guard; reservation expiry explicit under existing legal cancellation/stock rules, not blind restore on ambiguous payment. No retroactive version migration. Refund/cancellation require distinct authority; shipment, receipts and delivery not proof of collection. B+ migrations must be additive and refuse loss of retained evidence, with preflight/upgrade/concurrency tests.

## A.10 Operational and acceptance plan
`MD9_PAYMENT_MODE=disabled` default; `mock` with positive `MD9_MOCK_ATTEMPT_LIMIT` (max 10000 per simulator instance), optional `MD9_TRANSPORT_TIMEOUT_SECONDS` (1–30; future live deadline, no transport in A). `python manage.py check_payment_foundation` read-only. No production usage, no real funds and no new runtime dependencies; full integrity/regression and required CI deferred to G. Keep inherited Pillow advisory, PostGIS/field mapping, Ghana messaging/live provider and staffing gates visible.

## Approved ten-subtask plan by batch
| Batch | Ten workstreams (ordered .1–.10) |
|---|---|
| A | Existing architecture; provider interfaces; Ghana provider qualification; GHS precision; lifecycle; commercial policies; financial authority; security/privacy; additive historical preservation; documentation and tests |
| B | Chart of accounts; journals; balanced enforcement; atomic posting; immutable history; balances; allocation; reversals; concurrency/audit; integrity tests |
| C | Gateway/mock adapters; MoMo; durable intent; checkout funding gate; verification; signed webhooks; lifecycle; safe recovery; responsive payment/receipt; security tests |
| D | Exceptions; cancellation/refund rules; partial refund caps; quantities/price adjustments; consented substitution; QA rejection; provider refund confirmation; disputes/holds; buyer/refund workflow; integrity tests |
| E | Seller obligations; eligibility; fee policy; procurement advances/receipts/returns; compensation; payout destination verification; settlement batching; independent approval; payout/verification; reconciliation and duplicate-payment tests |
| F | Three-way reconciliation; statement ingestion; deterministic matching; exception queue; closing; financial command center; buyer receipts; seller/personnel statements; MD8 notices/scoped reports; mobile/PWA/privacy |
| G | Ledger integrity; end-to-end multi-seller payment; financial exceptions; settlement/compensation; reconciliation; concurrency/security; Ghana qualification gates; browser/PWA; full inherited regression and performance; release documentation/CI |

G proposed commands check_financial_integrity, check_payment_integrity, check_settlement_integrity, check_reconciliation_integrity and aggregate check_financial_readiness (not implemented in A). Zero imbalance, duplicate posting/payout, unauthorized movement, unexplained provider discrepancies; no real activity certified by empty demo. Live provider and business policy acceptance independent of sandbox technical acceptance.
