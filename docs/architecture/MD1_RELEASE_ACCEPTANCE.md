# MD1 C.24 — Final integrated acceptance and release readiness
Date: 2026-12-22. Candidate branch: feature/md1-core-architecture-pwa.
Parent: 3dd9844cc5ba49e08c7a7977f18296605a57d9d0.
MD1 is a development-branch qualification, not permission for a production release or real transactions.

## C.23 baseline accepted
Founder PostgreSQL 93/93 (16.449s), 3/3 browser tests (84.660s following harness correction). Marketplace 219/121 ms, 11 SQL, 56,118 bytes; listing 62/52 ms, 6 SQL, 87,575 bytes. Browser coverage includes the five roles, 320/390/768/1024/1440 widths, two themes, cart/checkout, buyer support, and offline navigation/guard. Real-device aesthetics and install behavior are separate manual observations.

## C.24 consolidated corrections
- Replace email-only direct development password mutation with Django signed, expiring one-hour reset links; generic response for unknown/ambiguous email; invalid and consumed tokens rejected. Existing configured email backend used; no proof of delivery from this test. Do not send reset links for multiple eligible accounts sharing an email. MD2 retains identity verification, account enumeration/timing and abuse-rate controls, MFA, durable unique identity and legacy duplicate remediation.
- Sign out only on CSRF-protected POST; accessible drawer button and familiar styling.
- Validate account fields, bounded actual image file, current password for email changes and duplicate address checks; atomic database profile/user edits. Existing media storage and historical identities unchanged; durable uniqueness and verification of changed email remain MD2. A failed DB write may leave an orphan upload; storage lifecycle remains separate qualification.
- Replace obsolete Seller Account link on operations/staff profiles with role-appropriate workspace navigation.
- Location input: finite in-range coordinates before any reverse geocoder call, bound submitted text lengths, recoverable provider failure, no stale coordinates after selecting a manual city, no-store success response, offline dialog message. Existing provider retained; no new geolocation/tracking feature or provider purchase.
- Recovery screens use existing accessible light/dark tokens; mobile focus/44px action check in optional browser test, no change to approved marketplace cards or layouts.
- Add opt-in fail-closed seeded demo performance budgets (home <=11 SQL and <=64 KiB HTML, all products <=6 SQL and <=100 KiB HTML). Two runs per route; timings reported but not hard-gated because of hardware variability. Budgets are only for the fixed 48-offer demo, not production capacity claims.
- Nine focused regressions for reset, CSRF/logout, malformed coordinates, manual selection, provider failure, account writes and demo gates. Additional browser module checks recovery layout and actual authenticated signout at mobile width.

## Candidate evidence
Django 5.2.20, isolated SQLite scratch: 102 discovered / 98 passed / 4 PostgreSQL-only tests skipped; subsequent focused 9/9 after bounded upload validation refinement. Django check and migration dry-run clean; no schema change. Python dependency consistency (pip check) passed; not a current CVE scan. Synthetic production settings with no real credentials passed deployment checks except W021 HSTS preload not enabled. HSTS remains enabled in production; no preload enrollment or arbitrary silence. Evaluate preload separately with actual domain/HTTPS governance; production not authorized.
Fresh isolated synthetic marketplace 48 offers / 3 markets / 6 stores: 89/48 ms, 11 SQL, 54,933 HTML bytes; listing 19/18 ms, 6 SQL, 86,053 bytes. +48 bytes/page vs C.23 scratch, due to bounded location form input attributes. Budgets passed; timings illustrative. Browser executable absent from scratch: latest C.24 rendered checks not executed. Python compilation and changed JS syntax passed.

## Final founder qualification (run on the current feature branch)
1. Pull with --ff-only; verify git branch and HEAD. No pending migrations or unrelated work.
2. python manage.py check
3. python manage.py makemigrations --check --dry-run
4. python manage.py test core_app.tests --noinput
   Expected 102 passes on local PostgreSQL, with all four row-lock tests actually executed.
5. python manage.py marketplace_acceptance --enforce-demo-budget
   Use existing confirmed demo dataset. Do not seed or reset real data.
6. python manage.py test core_app.workspace_browser_acceptance core_app.shopping_browser_acceptance core_app.buyer_browser_acceptance core_app.release_browser_acceptance --noinput
   Expected four passing browser tests. Existing C.23 three passed on parent, not the new candidate.
7. python -m pip check; run pip-audit if installed, recording vulnerability findings on target environment. Earlier MD1 A clean audits are historical, not the current candidate. Repeat infrastructure_smoke in configured local development PostgreSQL/Redis/Celery if available; do not connect prod or change services blindly.
8. Check real desktop/mobile in both themes with approved images present; inspect navigation, account recovery, seller cards, checkout, order tracking, actual install affordance on supported browser. For email local console/locmem only; production mail delivery not qualified.
9. Record results and fix failures without weakening tests. After founder approval, open/review development PR and run only required final CI on the exact candidate, including Linux/PostgreSQL if configured. Verify repository merge requirements and required checks, no bypass. Separate founder merge approval required; no deploy.

## Remaining roadmap gates (not MD1 release blockers unless they compromise development contract)
MD2 role grants, personnel onboarding, identity uniqueness/verification, staff MFA and scoped administration; MD3 seller lifecycle; MD4 quote/serviceability/checkout policies; MD5 procurement; MD6 package/custody and storage governance; MD7 route/navigation and live delivery tracking; MD8 payments/refunds/settlement/ledger; MD9 internal governance and support; MD10 market intelligence; MD11/12 assistant; MD13 alpha and operational readiness. No public commerce, pilot or production until those gates and founder approvals. Dependencies hash-locking, OS/container CVE audit, ingress/HTTPS, production email, private storage, backup/restore, compliance and real device acceptance must be qualified before actual deployment.

## C.24 browser correction
Founder reported 3/4 browser tests passing in 90.025s, with the release sign-out check failing an immediate `is_visible()` snapshot. Reproduced locally before changing the test. A diagnostic run confirmed the drawer expanded, was no longer inert, and contained an accessible POST sign-out button; waiting for the browser to process that state eliminated the failure. The test now explicitly waits for expanded state, visible drawer, non-inert state and the exact accessible Sign Out button, then verifies the 44px touch target, clicks, and confirms protected profile access redirects to login. No application/security code or selectors weakened; no unconditional sleeps. With disposable Chromium 158.0.8127.0, Django 5.2.20 and SQLite scratch, corrected test passed three consecutive runs (3.633/3.511/3.939s); consolidated four browser tests passed in 49.243s; nine release-boundary tests passed in 2.021s. Founder Windows/PostgreSQL final acceptance and required final CI remain open. No repository dependency added, no discretionary CI, merge or deployment.

## Founder browser acceptance
Founder reports all four browser tests passed in 88.843s on the Windows local environment after correction 28a23ef01bf384d4f5145f916d2e65c7b7215c9e. Automated browser acceptance is closed. Current C.24 PostgreSQL 102-test result, enforced demo budgets, package/audit and manual visual/installation review remain to be explicitly confirmed; previous C.23 results are not substitutes. Final required CI and merge still require founder approval.

## Founder C.24 functional and performance acceptance
Founder reports 102/102 functional tests passed in 19.453s (no skips reported), homepage 259/105 ms, 11 SQL, 56,166 HTML bytes; listing 44/56 ms, 6 SQL, 87,623 HTML bytes, with enforced demo budgets passed. Both pages increased 48 HTML bytes against the founder C.23 baseline with unchanged SQL counts. `python -m pip check` reported no broken requirements. Combined with 4/4 browser tests in 88.843s, the automated local functional, browser, demo performance and package consistency gates are accepted. Latest local check/migration output, current dependency vulnerability audit, manual real-device visual/install review and final required CI remain unreported; prior scratch checks passed. No discretionary CI, merge, production deployment or new application changes.
