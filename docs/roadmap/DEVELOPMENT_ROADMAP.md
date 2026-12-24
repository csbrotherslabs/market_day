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
| MD7 | Intelligent Logistics, Navigation & Real-Time Delivery Tracking; geographic addressing, driver navigation, buyer live tracking, multi-stop routing, dispatch command center, assignment, evidence and recovery; scoped end-to-end acceptance |
| MD8 | Payments, settlements and ledger; sandbox reconciliation and replay tests |
| MD9 | Operations, support and notifications; scoped workflows and reliable delivery |
| MD10 | Market intelligence; validated observations and daily briefings |
| MD11 | Unified assistant; scoped orchestration and policy tests |
| MD12 | Role-specific assistant tools; confirmation and injection tests |
| MD13 | Private alpha; critical E2E, security and operational readiness |
| MD14 | Ghana pilot; real transactions after provider/compliance approval |
| MD15 | Commercial launch; founder go/no-go and operational evidence |
| MD16 | Advanced AI, voice and predictive intelligence |
| MD17 | Native mobile applications |
| MD18 | Regional expansion |
Targets: February 2027 private alpha, March Ghana pilot, April–May commercial launch; provisional, not commitments. Alpha limited AI read/draft, sandbox payments and supervised fulfillment. Pilot targets >=95% fulfillment, >=98% item accuracy, >=90% on-time, >=4/5 satisfaction; zero unresolved critical security defects, unexplained financial discrepancies or duplicate payments; critical journeys pass. Define denominators and observation window before pilot. Pilot city, provider, fees, funding, staffing and compliance pending. No public release without founder approval.

## MD7 — Intelligent Logistics, Navigation & Real-Time Delivery Tracking
Founder-approved expansion (2026-12-22). Preserve the original delivery assignment, proof, failed-delivery and recovery scope. See [MD7 architecture](../architecture/MD7_INTELLIGENT_LOGISTICS.md) for dependency, privacy and acceptance contracts.

| Batch | Scope |
|---|---|
| MD7.A | Geographic infrastructure, market pickup points, buyer digital addresses, map pins and serviceability |
| MD7.B | Driver navigation workspace, scoped assignments, pickup/drop-off sequence, proof and exception workflow |
| MD7.C | Real-time GPS tracking, active-delivery location sessions and resilient reconnect |
| MD7.D | Buyer live delivery maps, tracking freshness, ETA and approaching/delivered notifications |
| MD7.E | Multi-stop route optimization and dispatch planning |
| MD7.F | Logistics Command Center: active fleet, order progress, exceptions and operational performance |
| MD7.G | Connectivity, security, privacy, accessibility, scalability and end-to-end acceptance |

No provider purchase, location-retention policy, background tracking commitment or production release is authorized by this roadmap revision.

## MD5 — Intelligent Errand Procurement, Quality Assurance & Fulfillment Operations

Design baseline after founder acceptance of MD4 application candidate. See [MD5 procurement contract](../architecture/MD5_PROCUREMENT_FOUNDATION.md). Extend the existing MD4 seller-ready-to-QA path with governed procurement and handoff, without changing customer quote amounts or inferring prior collection. Full packaging/custody remains MD6; logistics MD7; provider payments, settlement and ledger MD8.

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

Operational food handling, labeling, cold-chain, storage/retention, custody staffing, partial fulfillment/recovery and financial policy remain approval gates. MD7 geography/tracking and MD8 financial settlement remain separate. No production activation, paid services, merge, or real handling authorized.
