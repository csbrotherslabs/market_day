# MD10 | Market intelligence

Approved sequence, ten subtasks per batch (70 total). A covers architecture, governance and infrastructure. B covers field collection and personnel UX. C covers validation and independent verification. D covers reference prices, analytics and comparison. E covers daily briefings and notification orchestration. F covers premium buyer and internal workspaces. G covers integrated acceptance, integrity and release readiness. Only A is implemented here. Prediction remains MD16 and Lumi orchestration remains MD11–12.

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
