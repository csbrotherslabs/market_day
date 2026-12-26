# MD13 D · Responsive private-alpha experience

The founder approved the eight [D.1 pairs](../roadmap/CURRENT_PROGRESS.md) and recommendations at 07106c6. Keep the existing server-rendered forms, role checks, price ownership, financial posting requirements and scope filters. All data in rehearsals is synthetic. These changes grant no access to the closed alpha.

| Scope | Implementation |
|---|---|
| D.2 Navigation and consistency | Preserve role menus and the Lumi dock. Shared test-mode presentation on public, identity and workspace pages. Lumi shows its own test label. Desktop order and case views include bounded queues, mobile retains the return links. |
| D.3 Mobile | Local discovery precedes the product rail. Cart and checkout repeat the actual delivery fee at the action bar. Procurement shows the remaining authorized balance and product thumbnails. QA shows inspection, packaging and release stages. |
| D.4 PWA | Offline shell v3, root registration, manifest and icon checks. No account, map, draft or transaction cache. GET navigation alone may fall back to the public shell. |
| D.5 Network | Explicit data saver skips optional homepage and seller imagery on subsequent requests, suppresses decorative imagery immediately and pauses autoplay. Only a display flag persists. No mutation replay. |
| D.6 Accessibility | Visible keyboard focus, native progress, text stages, reduced motion, zoom controls and safe-area spacing. Support review resets on edit. Driver handoff requires an explicit parked acknowledgment in the form and resets when hidden. This is a UI safety prompt, not proof of vehicle state. |
| D.7 Performance | Select one approved image per visible category, eager-load procurement product relations, limit queue previews and status history, pause off-screen rail movement and reserve product image dimensions. Keep the 48-offer SQL and HTML budgets. |
| D.8 Capacity | Separate client sessions with a synchronized post-warmup start. Assert cart ownership, revisions, quantities and no stock mutation. Same-session contention separately requires one stale edit rejection. |
| D.9 Recovery | Bound cart and Lumi waits, preserve the original checkout label on history restore, prevent repeat checkout submission and prompt users to check state after uncertain outcomes. Lumi basket estimates remain drafts. |
| D.10 Acceptance | Local Chromium with synthetic PostgreSQL, both themes, offline fallback and focused role tests. Real devices and sustained performance remain outstanding. |

## Design and data boundaries

- No sample deadline, pickup coordinate, payment verification, receipt, delivery fee or support milestone is fabricated. Seller verification requires posted funding. Support sees a filtered lifecycle summary, never an unrestricted link to delivery evidence.
- The authorized driver preview uses the local coordinate grid and recorded destination, plus market coordinates when available. It provides no street directions, route calculation or live ETA. The address remains available without the map. No live provider was added.
- QA leaves the condition unselected. Handoff and evidence remain separate from inspection. The support form reviews the existing chosen action before submission. Changing the message or action invalidates review.
- The eight boards guide hierarchy and behavior. Retain existing imagery, role navigation and transaction stages where they differ from illustrative content.

## Reproduction and remaining acceptance

Use the project test settings, PostgreSQL, Playwright and a local Chromium executable via MD1_CHROMIUM_EXECUTABLE. Run these modules explicitly. They do not trigger CI.

~~~text
python manage.py test core_app.md13_browser_acceptance core_app.tests.test_pwa
python manage.py test core_app.md13_capacity core_app.tests.test_cart_governance.CartConcurrencyTests
python manage.py test core_app.tests.test_merchandising.SeededMarketplaceBudgetTests
~~~

The browser matrix checks home, cart and checkout at 320, 360, 390, 412, 768, 1024 and 1440 CSS pixels in both themes. Existing role modules use their own viewport subsets. The offline scenario checks cache contents, interrupted interaction, reconnection and offline checkout navigation. Real Android and iOS installation, device keyboard, screen reader, outdoor use, constrained Ghana network and GPS behavior require field evidence.

Default capacity execution uses three isolated synthetic sessions for a smoke check. Only in G, set MD13_SUSTAINED=1 for 25 sessions over 1,800 seconds after warm-up, with at least 100 observations per operation, p95 read/write limits of 2/3 seconds, no automatic retries and failure on any unexpected response. This measures Django and database cart work. It does not qualify a host, ingress, external services or total marketplace throughput. Preserve the broader [A.8 criteria](../roadmap/MD13_PRIVATE_ALPHA.md).
