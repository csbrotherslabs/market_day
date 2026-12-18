# Current progress — MD1

Updated 2026-12-18. Branch: `feature/md1-core-architecture-pwa`, based on verified MD0 merge commit `d8e60c02fdfa5b790baab28cfd274810b59ebc42`.

## MD0 completed
Founder approved all four documentation-only batches. PR #20 successfully merged into `dev` on 2026-12-18. MD0 runtime checks, migrations, browser tests, dependency audits and unattended automation were **not** performed. MD0's static findings and business/design contracts remain in effect.

## MD1 Batch A — implementation checkpoint
Implemented on the feature branch:
- PostgreSQL-oriented environment configuration; strict secret, host and production checks, stronger password policy and secure cookies.
- Local PostgreSQL 16/Redis 7 Compose infrastructure, Celery wiring, bounded Python dependencies, Dockerfile, environment template and recovery instructions.
- Initial foundation test module and documented runtime/migration/security audit commands.
- Original business models and existing migrations retained.

**Verification:** GitHub commit/tree and diff inspected. Runtime dependency installation, PostgreSQL connection, six existing migrations, automated tests, vulnerability scans, Docker build, Celery worker, browser validation and CI are **unverified** until executed with recorded results. Requirements have compatible bounds but are not yet hash-locked. Any existing SQLite data requires an explicitly planned migration; changing database settings does not move data.

**Outstanding Batch A acceptance:** execute targeted PostgreSQL runtime checks and migrations; inspect dependency audit and Docker logs; verify existing functionality; capture exact commands/results and fix defects. Discretionary GitHub CI remains reserved for MD1 final acceptance.

**Next:** Batch B secure architecture, record-scoped permission foundations and audit logging (without implementing full MD2 onboarding); then B–E approval gates. No merge, deploy, paid infrastructure or governance change without explicit founder authorization. Unattended runner not configured.

## Batch A final hardening — 2026-12-18
Owner-reported evidence: Python 3.12.7 / Django 5.2.20, pip check clean, Django check clean, PostgreSQL and Redis connectivity, all migrations applied including canonical 0007 (commit 159e522), no model drift or pending migrations, five foundation tests ran without reported failures, Windows solo Celery task returned [10,20,30] SUCCESS. Audit completed by owner but outcome not supplied. Windows worker stopped.
Implemented configurable host ports, explicit development-only dotenv loading, local override exclusions, Python version marker, optional Linux worker and infrastructure smoke command. New changes are not yet runtime validated. Earlier unverified statements above describe the initial checkpoint, not this later evidence.
Acceptance remains open: verify new dependency install, migration/test checks, Linux worker smoke, audit outcome and production dotenv isolation. No discretionary CI, no merge.

## Automated security and compatibility acceptance
Owner logs after remediation commits f47dca1 and 7052f71: Windows and disposable Linux Python dependency audits both reported no known vulnerabilities; uncached worker build succeeded, pip 26.3.1 confirmed in Linux, PostgreSQL and Redis healthy, worker started, Django check clean, five foundation tests OK, infrastructure smoke passed. Exact installed Pillow version was not printed in the final logs. Audit scope is Python packages, not OS/container CVEs.
Added seven isolated regression tests in core_app.tests.test_security_compatibility (caab4e3): production dotenv isolation, missing secret, unsafe configuration, test mode isolation, development environment precedence, JPEG/PNG/WebP roundtrip and upload validation, invalid image rejection. Synthetic configuration and in-memory images only; no real secrets or database writes. Run on Windows and Linux before closing Batch A. These tests do not cover every application-specific upload workflow. No discretionary CI or merge.

## Batch A — accepted 2026-12-18
Owner supplied final Windows and Linux logs: Pillow 13.0.0 on both platforms; Windows 12/12 tests OK in 0.463s; Linux 12/12 tests OK in 0.153s; Django system checks clean; worker image rebuilt with unchanged dependency layers and healthy PostgreSQL/Redis, worker started. Combined with prior clean Python dependency audits, migration checks and asynchronous smoke evidence, Batch A acceptance is complete. Production isolation and image compatibility are verified within the automated test scope, not a production deployment or full business workflow review. OS vulnerability scanning, hash-locked dependencies, full PostgreSQL business/concurrency and browser regression remain later acceptance work. Next Batch B on same feature branch; no discretionary CI or merge.

## Batch B initial implementation — pending validation
Added explicit role policy and removed implicit decorator bypass; explicit legacy role lists remain except QA now requires QA role and active nonblank regional profile, pending order status, and locks order on POST. Region is interim, not assignment or country scope; QA without configured region sees no orders. Added Country/Currency/AuditEvent and Ghana seed migration 0008; existing Market.country remains legacy text pending mapping. Added scoped atomic seller price service with audit; not yet wired into existing seller views. Three DB-backed regression tests added. Run migrate, makemigrations --check --dry-run and full test suite on PostgreSQL (test DB creation permission required). No runtime validation yet. Remaining: review explicit legacy privileged role lists, integrate ownership policies and service into views, market FK mapping, API contract, audit coverage and role grants design; no claim of complete authorization or immutable audit. CI frozen, no merge.

## Batch B integration checkpoint
Owner confirmed 15/15 tests after fixture refresh a439f21 (0.214s). Integrated seller price validation and audit service, seller/driver workspace role restrictions and record scopes; administrative mutations now atomic with audit events and dispute choice validation. Added nullable Market.country_ref and migration 0009 mapping only explicit Ghana/GH labels. Added public read-only v1 country reference JSON endpoint and two regression tests (expected 17 total). Run migrations, drift check and full tests. New changes unexecuted. Remaining limitations: buyer shopping intentionally supports all existing roles; legacy admin operations still globally scoped to explicit ADMIN_STAFF, role grants and assignment scopes MD2+, seller aggregate order transitions and cross-seller visibility need MD4/5 redesign, audit is not immutable or comprehensive, country mapping nullable, API foundation is one endpoint not full REST platform. No CI or merge. Do not close until runtime evidence and remaining security scope reviewed.

## MD1 Batch C initial implementation
Owner reported 17/17 Batch B tests passing (0.233s); migration/drift output not supplied. Shared base now includes green/neutral design tokens, light/dark overrides, skip link, focus indicators, touch targets, reduced motion, responsive adjustments and role-aligned navigation. Added root manifest, worker, generated PNG icons, anonymous offline template and connectivity notice. Worker caches only offline document, never business responses; no offline writes. Two endpoint regression tests added (expected 19 total). Existing external Font Awesome and legacy page styles retained; full visual/browser acceptance, 320px overflow, contrast audit, actual install/offline behavior, asset budgets and assistant component integration remain unverified. Run full tests and browser review before acceptance. No dependencies or migrations added in C. CI frozen; no merge.

### Batch C refinement checkpoint
Owner reported 19/19 tests passing in 0.297s before refinement. Simplified shared header by removing inert search/notification/message controls; added system theme default, storage failure handling, focus restoration, location labels, deferred scripts and compact responsive CSS. Added unmounted role-aware assistant presentation component and MD1_DESIGN_SYSTEM.md acceptance guide. No new dependencies or migrations. Latest changes require full test rerun and browser review; no browser execution or measured bandwidth/contrast evidence available. Legacy CDN and page-specific styles remain. Batch C not accepted until browser evidence. CI frozen; no merge.
