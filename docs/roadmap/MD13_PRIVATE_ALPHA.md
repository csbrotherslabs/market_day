# MD13 · Private alpha, end-to-end qualification and operational readiness

[Architecture, capability inventory and privacy assessment A.1–A.6](../architecture/MD13_PRIVATE_ALPHA.md) · [Progress](CURRENT_PROGRESS.md)

**A.7–A.10 decision: NO-GO for invitations or release.** Only isolated synthetic engineering is in scope. An unresolved gate remains open until there is repeatable evidence against a named candidate. No exception for a deadline or a successful functional run.

## A.7 · Release and remediation register

P0 blocks release or access to affected functionality. P1 blocks the proposed external cohort. P2 blocks the later live pilot or launch. Owners below are proposed functions, not named appointments. All rows are open. A failed check is distinguished from missing evidence.

| ID | Priority and status | Finding | Owner · batch | Required closure evidence | Tests |
|---|---|---|---|---|---|
| R01 | P0 failed | Pillow 13.0.0 CVE-2026-137940, sole MD12 audit failure | Security · B.1/G.8 | Qualify a remediated build, image regression, unfiltered clean audit and CI. No suppression or unverified downgrade | T09 T11 T18 |
| R02 | P0 failed | Plain PostgreSQL in Compose and CI. Strict local PostGIS extension and qualified index absent | Database · B.2/G.5 | Extension and valid md7_location_geog_gist, representative query plans, correct distances, strict command and migration rehearsal | T02 T11 |
| R03 | P0 missing | No approved alpha environment, secrets boundary or external provider containment evidence | Platform · B.3–B.5 | Negative startup matrix, isolated database, broker, sockets, storage, cookies, no live egress and tested rotation | T01 T16 T17 |
| R04 | P0 missing | Parallel enrollment paths, no proven alpha admission, expiration or global revocation | Identity · B.5/F.2 | One policy across both signup routes, session and worker revocation, duplicate redemption denied | T01 T16 T20 |
| R05 | P0 unverified | One continuously funded multi-seller journey with refusal, delivery and reconciliation | Commerce and finance · C | Linked event trail, no premature fulfillment, duplicate journal or inventory delta, exceptions resolved or visibly blocked | T05 T06 T07 T08 T09 T10 T11 T12 T13 T17 |
| R06 | P0 unverified | Populated database, evidence and encryption-key restoration | Platform · E.5–E.7 | Restore to clean target, verify manifests and all guards, measure recovery, demonstrate safe rollback refusal | T19 |
| R07 | P1 partial | Media approval depends on external archive. Private upload retention and access need rehearsal | Security and QA · B.7/F.3 | Reproduce 69/69 approved images, deny unrelated private reads, verify redaction and approved retention | T03 T07 T09 T11 |
| R08 | P1 unverified | Physical Android/iOS, accessibility, Ghana address accuracy and spotty networks | Product and logistics · D | Device and assistive-technology evidence with GPS denial, interrupted checkout, background/reconnect behavior and fixes | T02 T04 T11 T18 |
| R09 | P1 missing | Alert ownership, support coverage and operational decision policies | Operations and founder · E | Named primary and backup, tabletop records, escalation and dispute, substitution, packaging and handling decisions | T08 T10 T12 T19 |
| R10 | P1 unverified | Capacity, hosting, cost limits and isolation under concurrency | Platform and founder · B.9/D.8 | Compare Hetzner with requirements, size using measured load and recovery evidence, approve budget before provisioning | T05 T11 T17 T19 |
| R11 | P1 partial | Daily intelligence, assistant drafts and consent across revoked accounts | Intelligence and support · C.9 | Suppress stale/private references, reject expired confirmations and prove consent withdrawal stops pending sends | T14 T15 T16 |
| R12 | P1 missing | Founder UAT, defect register and tester support process | Founder and QA · F/G | All 15 groups accepted on the named candidate, recovery retests and documented owner sign-off | T01 T15 T20 |
| R13 | P2 deferred | Ghana PSP, WhatsApp/SMS, mapping, funds flow, real data and commercial approvals | Founder and domain reviewers · MD14 | Written provider, compliance, accounting and commercial qualification before real use. No external calls in MD13 | T05 T13 T14 |

## A.8 · Decision rules and measurable criteria

**Inherited or mandatory.** Require zero unresolved authorization, privacy, financial integrity or irreversible data-loss defects. Both R01 and R02 must pass. Require all applicable regression, integrity, browser and worker checks and a successful required CI run at the exact candidate. Do not convert a skip to a pass. Preserve the 48-offer demo budgets of at most 11 queries and 64 KiB HTML for home and 6 queries and 100 KiB for the collection. Preserve the grounded order test of at most 60 queries and under 2 seconds. The MD12 counts are historical baselines, not a cap on coverage.

**Proposed thresholds for founder review.** These are planning targets, not measured MD13 results or contractual service levels.

| Area | Proposed pass rule | How to measure |
|---|---|---|
| Function and safety | 15/15 founder groups accepted, all 20 scenarios exercised, zero open P0/P1 issues | Attach signed result or named reviewer, defect disposition and retest to the exact SHA |
| Security and money | 100% negative controls reject, zero duplicate postings or cross-user disclosures, zero external transmissions | Compare before/after domain records, journal balance, outbound capture and redacted audit |
| Performance | 25 concurrent synthetic users for 30 minutes after warm-up, p95 reads ≤2 s and writes ≤3 s, unexpected server errors <1% | Fixed mixed workload, at least 100 observations per operation class, report retries and deliberate denials separately |
| Device access | All critical journeys usable on representative Android and iOS devices plus desktop. Zero task-blocking accessibility issues | Test seven widths, both themes, 200% text zoom, keyboard, TalkBack and VoiceOver. Review applicable WCAG 2.2 AA criteria |
| Recovery | Restore within 60 minutes, at most 15 minutes of synthetic data exposure to loss, zero unexplained financial variance | Timestamp fixture writes and backup boundary. Measure from declared failure to validated service, reconcile before resumption |
| Operations | Test incident acknowledged in 15 minutes, containment demonstrated in 30 minutes | Timed alert drill with on-duty owner and backup. Record detection, response and recovery separately |

GO means eligible for founder consideration after evidence review. CONDITIONAL permits only bounded internal mock rehearsals with documented residual risks. NO-GO blocks invitations and release. Treat missing evidence as unverified. Keep R13 operations disabled even if synthetic alpha is approved. No status authorizes deployment or invitations.

## A.9 · Acceptance traceability

T01–T15 map one-to-one to the approved founder scenario groups in F.7. T16–T20 add cross-cutting controls. **All are planned MD13 checks, unexecuted in A.** The final column names real inherited Python modules to extend or reuse. They do not prove the proposed combined scenario. Run focused tests in the owning batch and all suites in G.

| ID | Journey and test mode | Actor and denial boundary | Expected outcome and record evidence | Risks | Starting module |
|---|---|---|---|---|---|
| T01 | Enrollment, OTP, fallback · integration + UAT | Invited buyer only, deny expired, wrong identity and concurrent reuse | One admission, PhoneIdentity and consumed PhoneOTPChallenge, no duplicate account or automatic grant | R03 R04 R12 | core_app.tests.test_md8_otp |
| T02 | GPS and manual market · device + spatial | Buyer may deny GPS, reject invalid coordinates and out-of-zone address | Manual selection works, GeoLocation and DeliveryZone agree, strict index plan recorded | R02 R08 | core_app.tests.test_md7_geolocation |
| T03 | Compare offers · browser + UAT | Public offers only, hide inactive sellers and unapproved files | Same-unit comparison, CatalogProduct, Product and OfferPriceEvent unchanged | R07 | core_app.tests.test_catalog_governance |
| T04 | Fractional cart · concurrency + UAT | Cart owner only, reject invalid increments and stale revisions | ShoppingCart totals use exact GHS and correct units, no orphan StockMovement | R08 | core_app.tests.test_cart_governance |
| T05 | Multi-seller checkout · integration + load | Buyer confirms current quote, reject stale prices, duplicate callback and unposted funds | One Order per submission, SellerOrder groups, CheckoutQuote, PaymentIntent and balanced LedgerJournal | R05 R10 R13 | core_app.tests.test_md9_checkout |
| T06 | Seller accept and reserve · concurrency | Owned store only, race a stock edit with acceptance | Correct OrderItem and StockMovement once, other seller inaccessible | R05 | core_app.tests.test_seller_orders |
| T07 | Procurement and receipt · integration | Assigned worker with MFA, reject excess, expired authority and duplicate receipt | ProcurementCommitment, ProcurementReceipt and independent review agree with authorized budget | R05 R07 | core_app.tests.test_procurement_spending |
| T08 | Shortage and substitution · UAT | Buyer controls substitution response, deny unapproved replacement | ProcurementException and ProcurementSubstitutionResponse trace decision, refused line excluded | R05 R09 | core_app.tests.test_procurement_exceptions |
| T09 | QA inspection · integration | Independent assigned inspector, deny self-review and unrelated media | InspectionObservation, InspectionSubmission and rejection evidence block release | R01 R05 R07 | core_app.tests.test_md6_inspection |
| T10 | Consolidation and custody · UAT | QA release and assigned driver, reject broken seal and missing line | PackageAllocation, PackageSeal, PackageRelease and CustodyReceipt reconcile to accepted units | R05 R09 | core_app.tests.test_md6_custody |
| T11 | Delivery, tracking and proof · device | Parked assigned driver, revoke prior driver during route | DeliveryAssignment and DeliveryEvidence agree, stop old tracking, duplicate completion has no effect | R01 R02 R05 R07 R08 R10 | core_app.tests.test_md7_tracking |
| T12 | Wrong item and refund request · UAT | Buyer owns order, support cannot authorize refund | SupportCase and SupportCaseEvent visible to authorized staff, no automatic FinancialAdjustment | R05 R09 | core_app.tests.test_md8_support_experience |
| T13 | Settlement and reconciliation · integration | Separate prepare, authorize and reconcile scopes, reject self-approval | SettlementLine and LedgerLine balance, ReconciliationRun and decision preserve discrepancies | R05 R13 | core_app.tests.test_md9_reconciliation |
| T14 | Daily prices and consent · integration | Opted-in subscriber only, revoke before dispatch | Suppress withdrawn reference, inspect CommunicationConsent, CommunicationOutbox and CommunicationAttempt | R11 R13 | core_app.test_md10_briefings |
| T15 | Lumi and mock WhatsApp · browser | Signed claim and original session for mutation, reject expired and replayed proof | LumiInboundIntent and LumiTaskEvent show one continuation, no transported approval | R11 R12 | core_app.test_md12_operations |
| T16 | Role switch and emergency close · security | Suspended account, revoked grant, expired MFA and prior socket | RoleGrant, session generation and AuditEvent show revocation, no later private reads or execution | R03 R04 R11 | core_app.tests.test_md2_qualification |
| T17 | Interrupt worker after acknowledgement · recovery | Worker has no authority to approve, duplicate queued task | Replay only eligible work, one logical outbox attempt and no repeated stock, journal or task effect | R03 R05 R10 | core_app.md8_worker_acceptance |
| T18 | Shared handset, offline and accessibility · device | Second user after logout, deny cached evidence and pending offline writes | Only anonymous offline fallback, no stale private media or additional domain records | R01 R08 | core_app.lumi_browser_acceptance |
| T19 | Restore and escalation · operations drill | Isolated recovery operator and reviewer, deny destructive downgrade | Compare backup manifest, evidence counts, LedgerJournal and LumiTaskEvent, verify alarms and all guards | R06 R09 R10 | core_app.tests.test_md9_release |
| T20 | Cohort dry run and removal · founder UAT | Founder-only admission, deny uninvited signup or privilege elevation | Proposed membership and defect records, AuditEvent, signed decisions and removal preserve history | R04 R12 | core_app.tests.test_identity_experience |

**Fixture and evidence protocol.** Use synthetic identities, two markets, two sellers in one market, a foreign store, independent staff, one reassigned driver and distinct finance reviewers. Run a happy path through T01–T15, then branch fresh fixtures for rejection, cancellation, shortage, timeout, dispute and replay. Keep mock funding enabled from checkout through reconciliation. Compare actor, role, reference, version, approved amount, stock quantities and before/after counts. Trace one order across service boundaries with non-sensitive correlation identifiers. No real people, transfers or deliveries.

For each run record SHA, fixture revision, environment, mock settings without keys, scenario ID, role, browser/device, network, command, expected and observed state, elapsed time, redacted evidence, reviewer, defect ID and retest SHA. Record PASS, FAIL, BLOCKED or UNVERIFIED. Store no raw identities, addresses, OTPs, receipts or approval proofs in public artifacts. A browser emulator cannot sign off physical device acceptance.

## A.10 · Recommended sequence and decisions

1. **B first.** Reassess Pillow from authoritative advisories and qualify a candidate only if available. Build disposable PostGIS qualification alongside ordinary PostgreSQL. Preserve strict checks even if a fix is unavailable. Design the private profile, mock egress lock and startup tests before considering any host.
2. **C.** Link the funded synthetic journey across domain services and resolve record discrepancies. Stop any affected path on security or financial integrity failure.
3. **D.** Present eight desktop/mobile design pairs for material changes before implementation. Preserve established navigation. Validate 320, 360, 390, 412, 768, 1024 and 1440 px and gather real-device evidence separately.
4. **E.** Prove restoration, monitoring and emergency response with synthetic data. Establish incident owners and rehearse stop/restart without replaying business approvals.
5. **F.** Build enrollment and simulation controls disabled by default. Run founder UAT one group at a time after isolation and relevant gates pass. Obtain explicit authorization before inviting anyone.
6. **G.** Run complete regression, integrity, deployment checks and mandatory CI. Publish the gate-by-gate decision and evidence before any MD14 proposal.

**Founder review requested.** Confirm the proposed private profile direction, invitation lifetime and A.8 targets or revise them. Decide cohort size, market, operating hours and budget before provisioning or enrollment. Keep the initial one-market, 23-person suggestion provisional. No commercial policy, vendor, staffing assignment or real participant has been approved by this assessment.
