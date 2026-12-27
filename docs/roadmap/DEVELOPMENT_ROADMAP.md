# Market Day roadmap — V2 baseline
Ghana-first traditional market commerce: independent seller pricing, coordinated procurement/QA/packaging/delivery, financial reconciliation, daily market reference briefings, role-aware assistant, mobile-first PWA. Expansion after validated pilot.
| Milestone | Scope and exit gate |
|---|---|
| MD0 | Discovery, contracts, engineering framework; founder acceptance |
| MD1 | Secure core, PostgreSQL, reproducible environment, test/CI foundation, PWA shell; baseline checks pass |
| MD2 | Identity, role and personnel onboarding; scoped authorization tests |
| MD3 | Marketplace, catalog, seller pricing/inventory; ownership and pricing tests |
| MD4 | Cart, checkout, order orchestration; atomicity and replay tests |
| MD5 | Errand procurement; spending limits, receipts and exceptions |
| MD6 | QA, packaging and custody; verified release gates |
| MD7 | Geospatial intelligence, location management, intelligent delivery and live tracking; geographic addressing, driver navigation, buyer live tracking, multi-stop routing, dispatch command center, assignment, evidence and recovery; scoped end-to-end acceptance |
| MD8 | Phone-number-first identity and WhatsApp-first communications; WhatsApp OTP, SMS fallback, email optional for ordinary accounts, verified consent and provider-independent messaging gateway |
| MD9 | Payments, Mobile Money, ledger, financial governance, seller settlement and reconciliation; sandbox integrity and replay tests |
| Operations / support (legacy MD9 numbering pending review) | Remaining scoped operational and support workflows; MD8 delivered communication/support foundation; no scope removed |
| MD10 | Market intelligence; validated observations and daily briefings |
| MD11 | [Unified assistant](MD11_UNIFIED_LUMI.md); scoped orchestration and policy tests |
| MD12 | Role-specific assistant tools; confirmation and injection tests |
| MD13 | [Private alpha](MD13_PRIVATE_ALPHA.md) · critical E2E, security and operational readiness |
| MD14 | Ghana pilot; real transactions after provider/compliance approval |
| MD15 | Commercial launch; founder go/no-go and operational evidence |
| MD16 | Advanced AI, voice and predictive intelligence |
| MD17 | Native mobile applications |
| MD18 | Regional expansion |
Targets: February 2027 private alpha, March Ghana pilot, April–May commercial launch; provisional, not commitments. Alpha limited AI read/draft, sandbox payments and supervised fulfillment. Pilot targets >=95% fulfillment, >=98% item accuracy, >=90% on-time, >=4/5 satisfaction; zero unresolved critical security defects, unexplained financial discrepancies or duplicate payments; critical journeys pass. Define denominators and observation window before pilot. Pilot city, provider, fees, funding, staffing and compliance pending. No public release without founder approval.

## MD7 — Geospatial Intelligence, Location Management, Intelligent Delivery, Route Optimization & Live Customer Tracking
Founder-approved revised plan (2026-12-24), seven batches of ten subtasks. See [MD7 architecture and full subtask plan](../architecture/MD7_INTELLIGENT_LOGISTICS.md).

[ADR-007 — approved Mapbox and PostgreSQL/PostGIS architecture](../architecture/decisions/ADR-007-MAPBOX-GEOSPATIAL.md) governs this and future milestones. A/B retained; C local discovery/zone/quote; D Directions/Matrix/Optimization; E consent-based foreground navigation and Redis/WebSockets; F GL JS buyer/operations maps and search adapter refinements; G Ghana accuracy, coverage, costs, licensing, privacy, PostGIS and device qualification. No live credentials or provider spending in automated tests. Hetzner is preferred pending qualification.

| Batch | Scope |
|---|---|
| MD7.A | Geospatial architecture, infrastructure and location governance foundation |
| MD7.B | Intelligent location selection, adjustable pins and address management |
| MD7.C | Geographic marketplace discovery, service coverage and delivery zone governance |
| MD7.D | Intelligent dispatch, driver assignment and multi-stop route optimization |
| MD7.E | Premium driver navigation, real-time GPS tracking and delivery execution |
| MD7.F | Premium buyer live tracking, logistics intelligence and internal command center |
| MD7.G | Integrated geospatial, logistics and delivery integrity and release readiness |

No paid provider, background GPS guarantee, production activation or merge authorized. MD6 owner acceptance and advisory remain release gates. G adds the integrated read-only readiness commands; Ghana Mapbox, PostGIS, real Redis/WebSocket, physical-device and security/commercial qualification remain explicit release gates.

Founder-approved MD8 follows MD7: phone-number-first, WhatsApp OTP primary with SMS fallback and optional email for ordinary accounts; stronger verified identity/MFA for sensitive and staff actions. Meta WhatsApp Cloud API preferred pending qualification, Ghana SMS provider evaluation, provider-independent gateway, consent/template governance, order/price/delivery/support notifications and future Lumi foundations. Advanced conversational actions and local-language voice remain phased; payment and settlement functionality is preserved as a separate milestone. Remaining milestone numbering is not silently shifted.


## MD8 — WhatsApp-first identity, authentication and intelligent communications
Founder approved 2026-12-24, seven batches with ten subtasks each on `feature/md8-whatsapp-identity-communications` from accepted MD7 candidate. See [ADR-008](../architecture/decisions/ADR-008-WHATSAPP-IDENTITY-COMMUNICATIONS.md) and [full MD8 implementation contract](../architecture/MD8_IDENTITY_COMMUNICATIONS.md).

| Batch | Scope |
|---|---|
| MD8.A | WhatsApp architecture, communication infrastructure and governance foundation |
| MD8.B | Phone-first identity, account registration and lifecycle |
| MD8.C | WhatsApp OTP, SMS fallback and authentication security |
| MD8.D | Intelligent communication gateway, templates and reliable delivery |
| MD8.E | Marketplace, operational and market price notifications |
| MD8.F | Premium identity/communication experience, support and Lumi foundation |
| MD8.G | Integrated identity/communication integrity and release readiness |

Mock-only, disabled by default, preserve all MD2–MD7 contracts. No paid API, new deployment, production activation or dev merge. Batch G integrates structural readiness and the full inherited regression contract; production/live acceptance remains conditional on the separate Ghana SMS selection, Meta onboarding, privacy/retention, cost policy, dependency and infrastructure gates in the architecture/runbook.

## MD5 — Intelligent Errand Procurement, Quality Assurance & Fulfillment Operations

Design baseline after founder acceptance of MD4 application candidate. See [MD5 procurement contract](../architecture/MD5_PROCUREMENT_FOUNDATION.md). Extend the existing MD4 seller-ready-to-QA path with governed procurement and handoff, without changing customer quote amounts or inferring prior collection. Full packaging/custody remains MD6; logistics MD7; provider payments, settlement and ledger remain a separate future milestone.

| Batch | Scope |
|---|---|
| MD5.A | Procurement architecture and operational discovery |
| MD5.B | Errand personnel, task assignment and scoped workflow foundation |
| MD5.C | Spending authorization, purchase execution and private receipts |
| MD5.D | Quantity discrepancies, substitutions and exception control |
| MD5.E | Procurement verification, QA handoff and packaging integration |
| MD5.F | Premium errand and operations workspaces and downstream status experience |
| MD5.G | Integrated procurement integrity, concurrency and release acceptance |

No live purchase, funding model, commercial limits, substitutions, provider or production activation authorized by this design.

## MD6 — Intelligent Quality Assurance, Packaging & Chain of Custody Management

Founder-approved MD6.A design initiation from MD5.G candidate. See [MD6 architecture](../architecture/MD6_QA_PACKAGING_CUSTODY.md). Extend procurement intake through measured QA, exact multi-seller package manifests and independent driver pickup custody, without rewriting historical orders or changing price, funds, reservations, or public checkout. Proposed versioned synthetic development path; production disabled.

| Batch | Scope |
|---|---|
| MD6.A | QA, packaging and custody architecture and operational discovery |
| MD6.B | Intelligent product inspection and quality standards |
| MD6.C | Quantity verification, quality discrepancies and rejection management |
| MD6.D | Multi-seller order consolidation and packaging |
| MD6.E | Chain of custody, package identification and driver handoff |
| MD6.F | Premium QA and fulfillment operations experience |
| MD6.G | Integrated QA acceptance, integrity and release readiness |

Operational food handling, labeling, cold-chain, storage/retention, custody staffing, partial fulfillment/recovery and financial policy remain approval gates. MD7 geography/tracking and financial settlement remains separate. No production activation, paid services, merge, or real handling authorized.

## MD9 — Payments, Mobile Money, Financial Governance, Seller Settlements & Reconciliation
Founder-approved 2026-12-24, seven batches of ten subtasks on `feature/md9-payments-financial-governance`. See [ADR-009](../architecture/decisions/ADR-009-PAYMENTS-FINANCIAL-GOVERNANCE.md) and [MD9 full implementation contract](../architecture/MD9_PAYMENTS_FINANCIAL_GOVERNANCE.md).
A architecture/governance; B ledger and financial integrity; C Mobile Money checkout/verification; D refunds and financial exceptions; E settlements/procurement/compensation; F reconciliation and premium financial experience; G integrated financial readiness. No fees or provider selection, custody of actual funds, live transactions or dev merge authorized. Remaining legacy operations scope and later milestone numbering pending founder review; no silent deletion or renumbering. A–F targeted checks only, G full regression and mandatory CI.

MD9.G integrated operator commands and mock-only release gates are documented in the architecture contract, section G. Completion of software acceptance is separate from live Ghana PSP qualification, commercial/accounting/legal approval, strict PostGIS, staffing/MFA and dependency/required CI acceptance. No dev merge or live activation authorized.
