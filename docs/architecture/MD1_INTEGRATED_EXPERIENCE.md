# MD1 C.23 — Integrated experience and PWA acceptance

Baseline: C.22 founder acceptance, branch feature/md1-core-architecture-pwa (5b66c751ebc983d70a9d8b80bd52d86af16e37aa).

## Consolidated scope
1. Shared role-to-workspace navigation metadata, without modifying access decorators or role grants.
2. Direct mobile marketplace workspace entry for sellers, QA, drivers and operations; buyers go to their buyer account. Existing desktop marketplace, search, collections and approved imagery remain.
3. Internal sidebar role links and current-page indication; account navigation uses the same metadata. Keep shopping for existing shopper roles; no new capabilities.
4. Mobile off-canvas navigation and account panel keyboard focus, Escape, inert closed panels, focus return and breakpoint-specific changes rather than closing on every viewport resize.
5. Shared saved theme/system default, visible mobile theme toggle, compact navigation, 44px targets, safe-area spacing, reduced motion, scrollable longer role menus.
6. Location dialog focus and error handling, manual input remains available after permission denial. No new location data or providers, no automatic reopening after denial.
7. Progressive native install action only if the browser offers beforeinstallprompt; manifest shortcuts to public marketplace and browsing. Other browsers retain their native installation behavior.
8. Connection status and capture-phase offline mutation form protection (not an offline transaction engine). No automatic retry or background sync. Network loss after submit is still ambiguous: review order state before retrying. Server-side authorization, CSRF, idempotency and transition guards are authoritative.
9. Dynamic HTML receives no-store/private headers, except the explicit anonymous offline document. Worker performs network-only navigation with no-store fetch; only the anonymous self-contained offline document is placed into Cache Storage, using credential omission and exact public header validation. Other resources and POSTs are not intercepted. Cache version v2 removes previous Market Day offline shell caches on activation. Browser-native history/bfcache behavior is not treated as authentication or a privacy boundary.
10. Integration tests exercise all five roles, role visibility/denial and private navigation headers; actual HTTP cart/checkout through two sellers, QA, packing, dispatch, driver proof and buyer timeline, with Decimal line totals, stock and PII assertions. Optional Chromium acceptance covers 320/390/768/1024/1440 widths, both themes, cross-workspace links, drawer focus, offline mutation guard, cache inventory and reconnect.

## Qualification
Scratch Django 5.2.20 SQLite: 93 discovered, 89 passed, 4 existing PostgreSQL row-lock tests skipped. Django system check and migration dry run passed; no schema change. Modified JS parsed with node --check. Isolated demo fixture (48 offers/3 markets/6 stores): home 79/50 ms, 11 queries, 54,885 bytes; all products 19/23 ms, 6 queries, 86,005 bytes. Each adds 149 HTML bytes over C.22 scratch due to navigation and location accessibility; unchanged SQL count. No new dependencies.

Browser executable absent in scratch; browser acceptance is prepared, not passed. Founder Windows acceptance:
- git pull --ff-only origin feature/md1-core-architecture-pwa
- python manage.py check
- python manage.py makemigrations --check --dry-run
- python manage.py test core_app.tests --noinput
- python manage.py marketplace_acceptance
- If Playwright is absent: python -m pip install playwright; python -m playwright install chromium
- python manage.py test core_app.workspace_browser_acceptance core_app.shopping_browser_acceptance core_app.buyer_browser_acceptance --noinput

Visual review on real mobile devices, installation in supported browser, and PostgreSQL suite remain required before declaring integrated experience accepted. Browser install UX is opportunistic, not a promise of support on every platform. No driver maps/live location tracking (MD7), offline orders, payment changes, pricing, inventory policy, commercial rules, CI, merge or deployment.

## Founder acceptance and browser harness remediation
Founder local PostgreSQL: all 93 tests passed (16.449s). Homepage 219/121 ms, 11 SQL, 56,118 bytes; listing 62/52 ms, 6 SQL, 87,575 bytes. Integrated browser acceptance passed; shopping and buyer suites hit Django's SynchronousOnlyOperation during synchronous ORM assertions inside the Playwright context. Persisted-state assertions moved after context exit, without disabling Django async safety. All three browser tests must be rerun to confirm the correction; no browser executable in scratch and no new application changes.
