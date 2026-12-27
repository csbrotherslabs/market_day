# MD10 | Market intelligence

Approved sequence, ten subtasks per batch (70 total). A covers architecture, governance and infrastructure. B covers field collection and personnel UX. C covers validation and independent verification. D covers reference prices, analytics and comparison. E covers daily briefings and notification orchestration. F covers premium buyer and internal workspaces. G covers integrated acceptance, integrity and release readiness. A through G are implemented here. Qualification is distinct from production clearance. Prediction remains MD16 and Lumi orchestration remains MD11–12.

## A.1–A.2 | Integration map

MD3 Product is a seller offer. OfferPriceEvent is a revision snapshot, not a transaction or proof of a prevailing price. MD7 Market and catalog_policy.ghana_markets supply the scope. No GPS, new map calls, spatial tables or changes to Mapbox/PostGIS. Keep the master catalog and 69 approved images in place. MD8 communications.briefings.generate samples recent offers in the Ghana morning. Its low/high sample and notifications.fanout_briefing remain separate from MD10. Never import those summaries as observations. Future E must recheck preferences, consent, current authority, template eligibility and expiry through MD8. No new templates, public routes, admin registration, PWA cache entries or API writes.

Inside core_app.intelligence, observations captures, verification records decisions, analytics evaluates private coverage, publication and notifications deny release even for authorized staff. No seller price mutation, order inference, procurement import, payment evidence access, automatic history or provider calls.

## A.3–A.7 | Write contract

- Trusted service calls only. A UUID identifies each observation. One current MD3 retail event per offer revision, matched against stock, store, market, seller, active catalog, current revision, price and discount. Replays return the existing observation if still eligible. Offer changes must originate in MD3.
- Field input means a public retail quote from a registered active seller at that market. The collector attests to origin. A number alone cannot prove public origin. B must design attestation, capture replay keys and abuse handling before exposing input. No arbitrary source, notes, contacts, exact locations, credentials, receipts, costs or ledger fields. External is reserved and database-rejected. No external ingestion.
- MD2 two-governor provisioning, one PRICE_COLLECT, PRICE_VERIFY, PRICE_PUBLISH or PRICE_ADMIN duty per approved ADMIN_STAFF market. Recheck active identity, verified email, session MFA, expiry, market and conflicting duties under actor lock. No legacy, global, country or superuser bypass. No grants seeded.
- One canonical kg, litre or piece only. Identity conversion only. Reject bags, other quantities, mixed units, zero, floats, fractional pesewas and non-GHS inputs. Reuse MD3 measurement and MD9 exact money. Accept aware timestamps within the last 24 hours only. Preserve original time through corrections.
- Pending means no review. One immutable verified, rejected or outlier outcome per row. Verification excludes the seller, original offer actor and all collectors in the correction chain. Field corrections append a single successor, invalidate predecessor coverage immediately and require fresh review. No editing past evidence. Capture, correction and review append correlated AuditEvent entries in the same transaction. No purge or automatic retention expiry.
- PostgreSQL and SQLite triggers reject update/delete, including bulk writes. Inserts, source attribution and authorization depend on trusted application services. Direct SQL, bulk inserts, DDL and TRUNCATE must stay outside operator permissions. Restrict database roles and backups before rollout. No public read path.

## A.8 | Proposed D methodology, pending qualification

Coverage returns only suppressed or candidate internally. Group by market, stable catalog identity and code, canonical unit, GHS, source and rolling 24-hour window. Count distinct active seller profiles after verification, excluding superseded rows. Suppress below five sellers or above the 500-row processing bound. Candidate never grants permission to publish.

Before D, validate economic independence across related accounts and stores, grade, retail basis, availability, sample bias and comparability. Revalidate eligibility at calculation and release. Use latest eligible observation per distinct offer or field quote within a fixed window, collapse duplicates, take each independent seller's median and then the median across sellers. Keep intermediate Decimal precision and round once half-up at display. Never pool offers with field quotes. Flag anomalous values for independent review, quarantine unresolved anomalies and rerun thresholds after exclusions. Never impute, carry forward or expose seller values, extremes, small subgroups or differencing queries.

Proposed coverage labels are limited (5–9), moderate (10–19) and broad (20+), descriptive only. Show observation window and freshness, expire on loss of coverage, suppress disputed cohorts and withhold publication until C/D validate thresholds and privacy. No statistical confidence interval or recommendation is implied.

## A.9–A.10 | Operations and acceptance

Apply core_app.0051_intelligence_foundation after 0050_financial_reconciliation. The migration extends the capability check, creates two empty tables, cohort and recent indexes, and preservation triggers. No changes to historical rows or financial guards. Schedule constraint validation with an appropriate lock window. Reverse only when empty and no PRICE_ grants remain. Otherwise roll forward. Never discard retained records for rollback.

Celery discovers check_recent through core_app.tasks. Disabled unless MD10_AUDIT_ENABLED is boolean True. No beat schedule, provider, result or broker payload. Read-only latest 100 capture audit check, 10/15 second limits and two transient database retries with backoff. Investigate missing evidence manually. Rerun safely after recovery. This is a sample, not exhaustive reconciliation.

Run python manage.py test core_app.test_md10_foundation and python manage.py makemigrations --check --dry-run. G must qualify actual migration replay and rollback, PostgreSQL concurrency, PostGIS, Celery/Redis recovery, privacy and permissions, full regression, browser/performance budgets, all inherited gates and required CI. Pillow 13.0.0 CVE-2026-137940 blocks release. No dependency waiver, live activation, deployment or merge.

## B | Daily collection and personnel experience

Development and test only. Open /adminops/market-intelligence/ in an approved ADMIN_STAFF workspace with current MFA. Select a market. Each market route and mutation rechecks duty independently. There are no fixture credentials, live providers, task schedules, public estimates or notifications.

| Step | Contract and acceptance |
|---|---|
| B.1 Seller prices | Check offers pulls at most 25 matching retail revisions under collector authority, newest first within 24 hours. Recheck against current MD3 eligibility under offer lock. One event, one observation. Never create field receipts, edit a listing or infer prices from stock or orders. |
| B.2 Collector authorization | Reuse MD2 and A's verified identity, active approved market grant, MFA and duty segregation. PRICE_ADMIN assigns and monitors. PRICE_COLLECT captures. Production and wrong workspaces are denied. |
| B.3 Assignments | An administrator chooses an eligible collector, registered local stall and active catalog item. One immutable visit per Ghana day, market, seller and item. The assigning administrator and collector must be different and neither may own that stall. Maximum 60 assignments per collector per market per day. No silent reassignment. Unfinished visits expire at midnight and remain in history. |
| B.4 Mobile capture | Open Record, enter whole measured quantity, unit, GHS total and actual Accra time to the minute. Confirm public retail origin. Only today's assigned collector can submit. No free text, receipts from purchases, coordinates or client-selected sources. |
| B.5 Conversion | The new adapter accepts kg or g, litre or ml and whole pieces. Convert using exactly 1,000 g per kg or 1,000 ml per litre. Enforce product minimum and increment through MD3. Require an exact positive pesewa price per canonical unit. Example: GHS 5.50 for 500 g becomes GHS 11.00/kg. No inferred bag weights, densities or rounding. A still receives one canonical unit. |
| B.6 Provenance | Receipt records the original measure, total and public-retail-v1 attestation, assignment and observation links, actor and recording time. Reuse A review and correction chains. A receipt proves submission only. Fraud and misclassification remain C risks. |
| B.7 Location assistance | Market city and region provide context. MD7 scoped_locations may add the confirmed market landmark with MARKET_READ. No buyer or store address, live GPS, map service or proximity claim. |
| B.8 Low bandwidth | Server-rendered HTML with native form fallback and a small progressive enhancement. Retry on connection loss using the assignment UUID. Same payload returns the receipt under lock. Conflicts cannot overwrite it. No persistent offline queue or browser storage. Keep the page open during an outage. Refresh, session expiration or midnight may require checking the queue. |
| B.9 Monitoring | Private daily completion counts and paginated visit states. Administrators see staff and stalls without submitted prices. Collection and independent verification are separate. Bounded pickers show the first 100 collectors, 100 matching stalls and 200 products. Validate limits before pilot. |
| B.10 Acceptance | Run python manage.py test core_app.test_md10_foundation core_app.test_md10_collection and migration drift checks. Test unauthorized users, suspended staff, CSRF, conflicting retries, exact conversions, duplicate visits, bulk mutations, private responses and location suppression. Validate the four views at 320/390/768/1440 px in both themes and simulate a lost submission response. |

### Migration and recovery

Apply core_app.0052_collection after 0051. Adds CollectionAssignment and CollectionReceipt, queue index, uniqueness, constraints and PostgreSQL/SQLite guards. PostgreSQL reuses the 0051 preservation function. No seeds, new grants, dependency changes or backfill. Reverse only with empty assignment history. Roll forward otherwise. Keep the service boundary trusted and database writers restricted as in A. Use the assignment receipt to reconcile retries. Never delete a visit to force replay. The collection screens do not approve evidence or publish results.

## C | Validation, evidence review and exceptions

Development and test only. Enter /adminops/market-intelligence/ with an approved market duty in ADMIN_STAFF and current MFA. Reviewers inspect one submission at a time. Collectors see their requested corrections. Administrators see source-level activity. The screens use server-side forms with CSRF and no-store responses. No provider, public API, estimate, seller mutation or worker schedule is introduced.

| Step | Implementation and boundaries |
|---|---|
| C.1 Structural validation | Recheck active catalog identity, unit and category, GHS, positive amount, active seller and 24-hour freshness. Verify the capture audit link. Missing or mismatched evidence blocks confirmation. |
| C.2 Duplicate detection | Preserve event and assignment uniqueness. A second matching seller, amount and source within 15 minutes of a verified observation in the same comparable group cannot be confirmed. Same-market review decisions lock the market and target row. |
| C.3 Anomaly detection | For a given market, catalog, canonical unit, currency and source, take the latest current-window verified observation per other active seller profile. At least five peers are required for the check. Flag absolute deviation above the larger of 25% of the peer median and six median absolute deviations. The relative floor handles zero MAD. No peer prices are returned. |
| C.4 Consistency | Recheck MD3 eligible offer, revision, store, actor separation, current price, discount and timestamp. For field evidence reconcile assignment, collector, seller, Ghana day, original measure, exact normalized total, attestation and linked audit records. Legacy field records without receipts cannot be verified. |
| C.5 Independent review | PRICE_VERIFY only. Exclude seller, offer actor, assignment creator and every collector in the chain. Recompute at decision time. A clear or limited finding permits human confirmation. Limited means there were too few peers to run anomaly detection. Confirmation does not establish publication eligibility. |
| C.6 Correction | A verifier may return an original field quote for wrong price. Only the original collector can append one changed public total within the original window. Keep original quantity, measure, timestamp and receipt. Recalculate canonical price and require new independent review. Wrong measure, expired evidence and additional mistakes require fresh collection. MD3 owns offer changes. |
| C.7 Monitoring | PRICE_ADMIN sees rolling 24-hour counts by recording time for non-replaced submissions, pending, confirmed under current rules and held. Older approvals without C evidence are retained but excluded from current confirmations. No personal rankings or seller prices. |
| C.8 Exceptions | Pending and held queues use 20 rows per page. Inspect the finding and choose confirmation, rejection with controlled reason, return for correction or outlier quarantine. Held decisions are final for that row. Superseded evidence remains in the database. No free-text competitor data. |
| C.9 Manipulation | Six distinct seller profiles with an identical field price from one collector in a rolling two-minute span trigger a group hold. Recheck even after prior approvals. A suspected-abuse rejection also blocks its group. These holds age out with the 24-hour cohort. Preserve existing decisions. Bound scans at 500 rows and fail closed on overflow. |
| C.10 Acceptance | Run python manage.py test core_app.test_md10_foundation core_app.test_md10_collection core_app.test_md10_quality and python manage.py makemigrations --check --dry-run. Exercise screen changes between display and POST, actor conflicts, audit failure, duplicate offers, late bursts, immutable outcomes, corrections, role separation and inaccessible production routes. |

### Persistence and qualification

Apply 0053_quality_decisions after 0052_collection. QualityDecision stores the retail-v1 rule, finding, peer count and reason alongside the immutable PriceReview. QuoteCorrection preserves the amended total separately from the original receipt. Both use the existing PostgreSQL preservation function or SQLite triggers. No backfill or historical rewrite. Reverse only with both tables empty. Otherwise roll forward.

Thresholds are provisional engineering controls, not calibrated Ghanaian market statistics. Repeated legitimate round prices may trigger holds. Limited samples and seller-profile independence require additional D validation. D must recheck current eligibility, grade and economic independence, late risks, freshness and minimum coverage before producing any estimate. Avoid treating a historical confirmation as automatic clearance. Prediction remains MD16. Full application, migration history, race, device and performance acceptance remain G gates.

## D | Private reference prices and comparative intelligence

Development and test only. The release path remains disabled. Start at /adminops/market-intelligence/ with the approved ADMIN_STAFF workspace, verified identity and current session MFA. Use synthetic records only.

1. A PRICE_ADMIN opens Reference prices from the market's assignment page and selects one product and source. Supply the same local group number for all seller profiles under common control. Confirm standard retail grade and comparable terms using authorized evidence. If independence, grade, availability or representativeness cannot be established, do not create a sample. Group numbers are specific to the snapshot. No automatic identity resolution or collector-supplied ownership assertion.
2. A distinct PRICE_PUBLISH user opens Preview controls, checks ownership and comparability independently and approves a private preview or withdraws the snapshot. Contributors cannot approve their own sample. Withdrawal is final, hides history and leaves the evidence intact. No preview can publish, contact a customer, start a worker or change any offer.
3. The PRICE_ADMIN returns to Reference prices for the current aggregate, completed-day history, category coverage and an optional comparison against another authorized market. Seller and membership details are excluded from report projections. Private governance screens show stall identifiers and group assignments without individual prices.

| Step | Contract |
|---|---|
| D.1 Reference engine | Standard-retail-v1 uses the current Africa/Accra calendar day from midnight to the server cutoff. This is a narrower subset of C's rolling 24-hour window. Recheck current catalog, unit, GHS, source, verification, audits, field normalization and eligible latest MD3 retail revision. No procurement, transaction or external input. |
| D.2 Seller balance | Latest eligible evidence per field seller or distinct offer, then the median within each explicitly attested economic group, then the median across groups. Require at least five groups. Keep Decimal precision until one half-up pesewa rounding. Suppress the cohort if a group median falls outside the greater of 25% of the median or six MAD. This rechecks early limited-sample decisions. |
| D.3 Evidence | One immutable snapshot per market, catalog, source and Ghana day. Preserve exact private member links, group numbers, method, counts, cutoff, expiry, category and actor. Creation and its audit are atomic. No manual date selection or re-sampling on withdrawal. |
| D.4 Confidence | Limited 5–9, moderate 10–19 and broad 20+ economic groups. These describe coverage, never statistical confidence intervals. Report cutoff and midnight expiry. Recheck membership at approval and current access. Changed eligibility or membership can make the day's reference unavailable until a new day. |
| D.5 History | Display actual approved completed days only. Thirty days by default and 90 maximum. No interpolation, backfill or change calculation across missing dates. History describes as-of evidence, not present stock. Recheck withdrawal, abuse, outlier and burst holds for historical dates. |
| D.6 Market comparisons | Require scope on every requested market, same product, source, unit, method and Ghana day. Compare 2–8 markets with cutoffs at most two hours apart. Show GHS and percentage differences from the first market. No ranking when data are missing. Excludes delivery costs. |
| D.7 Category movement | Median of product-level percentage changes over the last two completed, consecutive Ghana days. Require three or more matched catalog items. Never average prices across incompatible units. |
| D.8 Disclosure | Only a separate preview decision permits internal projection. No arbitrary subset or date filters, individual values, exact sample sizes, extremes or seller lists in projections. No public endpoints or MD8 fanout. D does not qualify external disclosure. |
| D.9 Availability | Missing and suppressed return the same unavailable state. Report available products against active category size. Bound current categories at 50 products, history scans at 100 snapshots and 5,000 risk rows, individual calculations at 500 verified rows. Exceeding a bound withholds the affected result. |
| D.10 Acceptance | Exercise group collapse, rounding, anomalous votes, low coverage, amended samples, approval separation, late holds, withdrawals, immutable evidence, exact historical gaps, matched category movement and market scope. Test the private workflow and both supported database guard paths. |

Apply core_app.0054_reference_snapshots after 0053. ReferenceSnapshot, ReferenceMember and ReferenceDisposition use the PostgreSQL preservation function from 0051 or SQLite triggers. No seed, external data, new dependency or historical rewrite. Reverse only when all three tables are empty, otherwise roll forward. Snapshot and disposition writes are trusted-service operations. Restrict direct database writers.

Before external use, validate ownership evidence, grade and sampling bias against Ghana field data, qualify time and sample thresholds, review inference risk, and measure query budgets and locking under concurrent refresh and withdrawal. E must keep delivery disabled until separately governed consent, template and channel checks. F retains premium UX. G retains full migration, regression, browser and infrastructure qualification and all inherited security gates.

## E | Daily briefings and mock delivery

| Scope | Decision and acceptance boundary |
| --- | --- |
| E.1 Generation | A scoped PRICE_PUBLISH user with MFA separately schedules the market's daily edition from their approved D previews. Freeze up to 100 per source and fail closed on overflow. Recheck eligibility before use. Exclude missing and suppressed estimates. |
| E.2 Watchlists | At /accounts/market-watch/ a buyer can save or stop up to ten product watches for the selected market. Keep field and offer evidence separate. |
| E.3 Preferences | Reuse MD8 market choice and channel preferences. A watch grants no channel consent. Require the same watch version and market selection from edition creation and verified identity and opt-in by event time for external simulation. |
| E.4 Accra clock | One edition per market per Africa/Accra day. Default 06:00, selectable whole hours through 11:00. Late approval starts immediately before noon. Close generation and transport at noon. No catch-up tomorrow. |
| E.5 WhatsApp | Reuse MD8 synthetic English market_briefing v1, generic notice only. No SMS fallback for price_digest. Keep products, prices and seller information out of the payload. |
| E.6 Inbox | Owner-only details through MD8 notification preferences with current-day, watch, grant, source and freshness rechecks. Show market, product, GHS, unit, source, coverage and time. |
| E.7 Movement | Compare only yesterday's approved same market, catalog identity, code, category, unit and source. Exact absolute Decimal change at or above 1–100% (default 5%) qualifies. Round for display only. Missing comparison yields no alert. |
| E.8 Seller | Private aggregate context for eligible products the seller offers. No competitor identities, seller messages or price writes. |
| E.9 Reliability | Lock edition and commit recipient cursor with digest evidence. At most three editions per tick and ten recipients per edition per tick. One digest per buyer/day. Reuse MD8 projection, outbox, opt-out rechecks and budget controls. |
| E.10 Acceptance | core_app.test_md10_briefings covers mock acceptance, consent timing and withdrawal, suppression, channel isolation, cost limits, visibility, threshold, cutoff, page recovery, revocation and evidence preservation. |

### Rehearsal and recovery

Apply 0055_morning_digests after 0054. This creates mutable PriceWatch and five append-only evidence tables, extends the notice kind and wraps the PostgreSQL source validator, delegating previous kinds to the inherited function. No historical backfill. Reversal refuses populated watch or edition tables. Disable the flag and roll forward to repair. Keep the existing MD8 briefing workflow separate.

Use synthetic fixtures only in test or development with MD10_MOCK_BRIEFINGS=1 and MD8 mock notifications configured. Default off. Schedule through the publisher preview. Invoke python manage.py shell -c "from core_app.intelligence.jobs import morning_tick; morning_tick.run()" during the window. Repeat for more pages or after an interrupted transaction. Use MD8 project on pending notice IDs and gateway.process on due mock outbox IDs. Never manually resend accepted attempts. No periodic schedule installed. Disabling the flag blocks new generation and hides digest details. Allow MD8 to suppress stale work. Verify live-server authorization, historical migration chain, concurrency, throughput, broker recovery and full regression at G before any release decision.

## F | Private intelligence workspaces

The premium experience adds no subscription, entitlement or billing rules. No schema changes after 0055. No provider SDK, public API, service worker storage or automatic job. Buyer and seller access requires E's mock switch in a test or development environment and the existing role checks. All new pages require authentication, GET and no-store responses. Staff desks use the separate B–D development/test authorization contract and require a fresh MFA session, verified staff identity and exactly one matching approved price duty in the selected market.

| Scope | Entry point and acceptance |
| --- | --- |
| F.1 Buyer center | From Notifications or Market watch open /accounts/market-intelligence/. Default to the existing briefing market. Browsing changes no consent or watch. |
| F.2 Discovery | Choose a market and source. Search active products by name, aliases or category. Filter to personal watches. Eight products per page with approved catalog images only. Market selector capped at 200. |
| F.3 Product | Show rechecked eligible edition prices with GHS unit, Ghana cutoff, expiry and breadth. Seven completed Ghana days use dated meters with explicit gaps. Require a retained edition with an active publisher and D historical screening. Suppress movement across a missing prior edition. |
| F.4 Comparison | Explicit second market, same current catalog identity, unit and source. Both samples must pass revalidation within two hours of each other. Difference and signed percentage use the first market as baseline. No missing-price substitution. |
| F.5 Seller | Same URL routes sellers to E's own active retail assortment projection, up to ten market/product pairs. No individual competitor data, buyer watches or offer edits. |
| F.6 Collection | My markets → Visit planner. Own daily completion, next five open visits, quote entry and corrections. |
| F.7 Review and publication | Separate verification and publication desks. Outstanding and held counts cover unreplaced evidence. Daily snapshot status and schedule link to existing independent preview controls. No authority added by a navigation link. |
| F.8 Command | PRICE_ADMIN only. Today's assignments, preview dispositions, edition and scan status, plus rolling 24-hour quality counts. Scan closure does not establish delivery. No recipient list. |
| F.9 Responsive | Server-rendered, no additional JavaScript. Reuse collection tokens, light/dark styles, native controls and labeled meters. Refresh after reconnect. No offline copy of private evidence. |
| F.10 Acceptance | core_app.test_md10_workspaces uses synthetic E fixtures and checks role and scope isolation, MFA, no-store, closed states, edition timing, late withdrawal, history gaps, approved imagery, paging, seller autonomy, comparable markets, field navigation and scan privacy. |

For G, measure worst-case eight-card source revalidation, historical screening and seller queries under concurrent withdrawal. Test the full URL stack, storage-backed approved images, service worker behavior, keyboard and screen readers, physical devices and complex Ghana market names. Maintain all release gates.

## G | Integrated qualification and handover

Release decision remains **NO-GO** until signed acceptance and resolution of every mandatory gate. Preserve the MD9 ancestry and the independent MD10 feature branch. No public estimates, messaging activation, financial execution or deployment. Synthetic evidence only.

| Gate | Evidence required |
| --- | --- |
| G.1 Observations | Exercise field visits, receipts, approved offer events, reviewed corrections and historical preservation. Detect missing capture and review audit links. |
| G.2 Statistics | Replay the fixed sample, seller grouping, Decimal median, dispersion and membership checks. Reject missing groups, wrong product, source, unit and day. Keep withdrawal distinct from data corruption. |
| G.3 Security | Scoped grants, fresh MFA, independent reviews, private owner access, no-store, suppression and 14 append-only PostgreSQL triggers. Never print identities or samples during inspection. |
| G.4 Briefing | Simultaneous workers race the same edition. Assert one digest and notice, correct provenance, opt-out enforcement, cancellation and mock-only broker delivery. |
| G.5 Regression | Run core_app.tests plus every MD10 test module. Include inherited downgrade/reapply tests, commercial and financial invariants. |
| G.6 Experience | Run the full live browser suite with local-only traffic. Buyer drill-down and withdrawal, collection, verification, publication and command at four widths in both themes. |
| G.7 Performance | Preserve marketplace_acceptance --enforce-demo-budget. Bound the synthetic 101-product discovery probe to eight cards, 80 SQL calls and 32 KiB HTML. These are regression ceilings, not production capacity estimates. |
| G.8 Integrity | Run check_market_intelligence --integrated against migrated, quiescent local PostgreSQL. It delegates MD1–MD9 first, then runs a read-only repeatable-read inspection. Separate components do not share a database-wide snapshot. |
| G.9 Qualification | Require exact candidate CI including browser, dependency audit, mock workers and Mapbox. An empty database is insufficient evidence of behavior. Retain populated tests. |
| G.10 Handover | Record exact results, SHA and open gates in the qualification report. Stop before merge or activation. |

### Operator sequence

Use the synthetic settings and test labels in .github/workflows/md1-qualification.yml. Run Django check, makemigrations --check --dry-run, migrate and migrate --check. Use a disposable database only for migrations and demo seeding. Run python manage.py check_market_intelligence --integrated. For release evidence add --require-complete-images --require-postgis --require-mock-config with the authorized media library, spatial index and explicit MD8/MD9 synthetic configuration. Preserve any failures. Re-run after resolving discrepancies on a separate candidate. No command repairs evidence.

On failure disable MD10_MOCK_BRIEFINGS, stop scheduling and preserve all ledgers, attempts, samples, decisions and watches. Use a forward fix or verified backup rehearsal. Never downgrade populated evidence or bypass guards. Human seller independence, retail comparability, privacy calibration, Ghana field validation, physical devices, real-world scale and inherited operational gates remain independent requirements. Pillow 13.0.0 CVE-2026-137940 blocks release until a qualified fix passes audit and image acceptance.
