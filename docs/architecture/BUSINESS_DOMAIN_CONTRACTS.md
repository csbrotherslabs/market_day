# MD0 Batch B — Business workflows and domain contracts
Status: proposed engineering baseline; implementation and runtime validation pending. Roadmap V2 governs scope.

## Operating model
Buyer, seller, errand, fulfillment, delivery and internal operations workspaces. Seller independently sets price and availability. Assisted seller management requires explicit delegation, revocation and audit. Reference market prices are informational; never automatically impose prices or reveal confidential competitor data.

## Workflow and state boundaries
Customer cart -> validated quote -> checkout/payment authorization -> seller-specific procurement tasks -> QA -> packaging -> delivery -> reconciliation. Initial pilot limits geography and market coverage; cross-market fulfillment requires explicit serviceability rules. Each aggregate has its own state machine:
- Order: draft, awaiting_payment, confirmed, fulfilling, ready, delivering, delivered, cancelled; partial fulfillment and disputes tracked separately.
- Procurement task: pending, assigned, accepted, collecting, submitted, verified, exception, cancelled.
- Fulfillment: pending, inspecting, exception, verified, packed, released.
- Delivery: pending, assigned, accepted, collected, in_transit, delivered, failed, returned.
- Payment: initiated, pending, confirmed, failed, reversed; refunds tracked independently.
- Settlement: accrued, eligible, approved, submitted, paid, failed, reconciled.
Names are proposed, not final schema. Explicit transition commands enforce actor, prior state, ownership, prerequisites and evidence. Aggregate customer status derived from subordinate states; no arbitrary status writes. Cancellation after procurement requires exception workflow and financial reconciliation. Preserve immutable event history.

## Domain boundaries
Modular Django monolith; reuse existing apps; domain services for identity, marketplace/catalog, pricing, orders, procurement, fulfillment, delivery, payments/ledger, settlements, support, market intelligence, notifications, assistant and audit. PostgreSQL, Redis/Celery, object storage and REST API proposed for MD1. No new paid services authorized.
Core entities: Country, Currency, Market, ServiceArea, FulfillmentCenter, User, RoleGrant, Seller, Store, Product, Unit, PriceHistory, Inventory, Quote, Order, OrderLineSnapshot, SellerOrder, ProcurementTask, SpendingAuthorization, ProcurementReceipt, SubstitutionApproval, QAInspection, Package, CustodyEvent, DeliveryAssignment, DeliveryEvidence, PaymentAttempt, ProviderEvent, LedgerAccount, LedgerEntry, Refund, Settlement, ReconciliationRun, Dispute, AuditEvent. Entity names and migrations subject to MD1+ design review.
Country/market/center scopes explicit. Ghana GHS and Africa/Accra initial configuration; currency precision, local time and address conventions configurable. Store timestamps in UTC. No cross-country order in pilot.

## Pricing and procurement
Seller price authoritative at quote; revalidate expiry, stock, unit and service area at checkout. Snapshot currency, quantity, unit, seller, price, discount, fees and tax treatment. Decimal/minor-unit money, never floats. Reserve stock atomically where applicable; release on expiry/cancellation. Procurement task has item/quantity/vendor, spending cap and receipt evidence. No silent price increase or unapproved substitution. Customer preferences and explicit consent govern alternatives; unavailable items trigger partial fulfillment/refund or cancellation per approved policy. Record actual cost separately from sale price. Prevent duplicate procurement claims and concurrent assignments.

## QA, packaging and delivery
Verify item identity, quantity, quality and approved substitutions; rejected items enter exception/replacement flow. Package records link verified order lines and custody events. Release only verified packages; scan or equivalent evidence at handoffs. Driver accesses assigned deliveries only; customer address exposed only as necessary. Delivery completion requires approved evidence; failed delivery/return follows exception process. Food handling, cold chain and evidence retention policies require local operational approval.

### MD7 geographic and live delivery contract
Revised founder-approved scope (2026-12-24): shared geospatial infrastructure, user-confirmed current-GPS/search/map-pin selection, saved addresses and seller/market/facility locations; geographic marketplace serviceability before dispatch, navigation and buyer live tracking. Confirmed destination is separate from shopping location and GPS observations. Future checkout snapshots remain immutable. Batch A is internal development/test only; no new public endpoints or real provider activation. See the revised seven-batch plan for boundaries.
Founder-approved MD7 expansion: driver navigation and multi-stop routes, buyer live delivery tracking, internal Logistics Command Center, Ghana digital addressing and pin/landmark support. Treat observed GPS, route estimates and order/custody events as distinct evidence; GPS alone never completes delivery or changes money. Scope precise location to the active assignment, owner and authorized operational remit; do not disclose other buyers' stops or off-duty location. Display last update, stale/unavailable states and uncertain ETA explicitly. PWA foreground tracking first, with external navigation/manual fallback; continuous background tracking requires platform and consent qualification. See [MD7 architecture](MD7_INTELLIGENT_LOGISTICS.md). Provider selection, licensing, service coverage, retention, consent details and operating thresholds remain subject to qualification and approval.

## Financial integrity
Provider-neutral payment interface; Mobile Money target, sandbox alpha. Signed provider callbacks, replay protection, idempotency keys, provider transaction uniqueness, server-side amount/currency checks. Never trust client payment success. Atomic balanced append-only ledger entries per currency; corrections via reversals. Distinguish seller payable, customer funds, platform revenue, procurement expense, delivery payable and refunds. Reconcile provider statements, ledger and settlements; discrepancies block affected payout. Segregate payout initiation and approval; no AI autonomous payout. No raw payment credentials stored. Fees, settlement cadence, custody of funds, tax and provider choice require founder/local compliance approval.

## Authorization and security
Deny by default, least privilege, explicit role grants and object/market scope; no blanket staff bypass. Buyer owns order; seller sees own store/order lines; errand sees assigned tasks; fulfillment sees assigned center; driver sees assigned delivery; operations access scoped by responsibility. Multi-role users select active context. Enforce server-side on every request and service command, including assistant tools. Staff MFA target; secure sessions, CSRF, rate limits, private media, expiring access, audit trail, data minimization and retention. No secrets or customer data in public repo. Audit actor, action, object, timestamp, reason and correlation ID; redact sensitive fields. AI cannot bypass policy; sensitive actions require confirmation and financial limits.
Use atomic transactions, row locking or optimistic versions, unique constraints, idempotency and transactional outbox for durable events; retries bounded, dead-letter and reconciliation paths. External calls outside long DB transactions. Test cross-role access, IDOR, replay, races, rollback, partial failure and recovery.

## Acceptance and open decisions
MD0 design acceptance requires consistent workflow, ownership and state boundaries; runtime acceptance deferred to relevant milestones. MD1 secure configuration and test foundation; MD2 access; MD3 seller autonomy; MD4 checkout; MD5 procurement; MD6 QA; MD7 delivery; MD8 phone-first identity and communications; MD9 payments and financial governance; remaining operations scope retained pending numbering review; MD10 intelligence; MD11/12 assistant.
Founder decisions pending: pilot city/market, vendor contract and procurement funding model, pricing/fee and substitution tolerances, cancellation/refund policy, payment provider and settlement terms, local food safety and privacy/compliance, staffing and operating hours. No commercial commitments implied.


MD9: [ADR-009](decisions/ADR-009-PAYMENTS-FINANCIAL-GOVERNANCE.md) and [financial architecture](MD9_PAYMENTS_FINANCIAL_GOVERNANCE.md) are authoritative for payment/settlement boundaries. No historical payment inferred, no actual money moved until provider/funds-flow/commercial qualification.
