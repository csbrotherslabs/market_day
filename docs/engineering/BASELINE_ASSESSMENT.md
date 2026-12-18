# MD0 Batch A — Engineering baseline

Date: 2026-12-18. Status: static discovery; runtime acceptance pending.

## Baseline
- dev: ea78e8a260501f5ec63b67e4ee2394994569fbcf.
- main was 194 commits behind dev at initial inspection.
- Existing account-information-and-seller-account, account-menu-drawer and role-aware-navigation branches have zero unique commits relative to dev (74, 82, 86 behind respectively). Preserve branches; no merge required.
- Repository public; dev reported unprotected. Founder approval required before changing repository settings or merging.
- Tree: 139 entries; six numbered core migrations. No dedicated tests, CI workflows, Docker configuration or AGENTS.md identified in tree.

## Retain and modernize
Retain Django modular monolith, existing seller storefront templates, product merchandising, authentication and marketplace UI as starting assets. Upgrade role and object authorization, checkout, order lifecycle, QA, driver assignment, disputes and internal operations. Add procurement, packaging/consolidation, payments and reconciliation, price intelligence, role-specific assistant capabilities and mobile-first PWA.

## Static findings and acceptance obligations
| ID | Priority | Finding | Required remediation |
|---|---|---|---|
| A01 | Critical | settings.py debug enabled, wildcard hosts, fallback development secret, empty password validators | MD1 environment-specific fail-closed production configuration and security tests |
| A02 | Critical | checkout creates order and items without visible atomic boundary or idempotency | MD4 atomic checkout, validation, immutable price snapshots and replay tests |
| A03 | High | checkout uses fixed delivery fee and first product market | MD4 explicit service-area and market rules, configurable fee quote |
| A04 | Critical | broad ADMIN_STAFF bypass in role_required; QA review retrieves unrestricted order | MD2 least privilege and object/market scope tests |
| A05 | Critical | driver and QA actions lack explicit lifecycle guards; delivery proof optional | MD6/7 transition enforcement, evidence and concurrency tests |
| A06 | Critical | no dedicated procurement or financial ledger model in inspected core models | MD5/8 procurement authority, immutable ledger and reconciliation |
| A07 | High | SQLite default; no dedicated test or CI files identified | MD1 PostgreSQL, reproducible local setup and targeted test infrastructure |
| A08 | High | product and user deletion cascades can remove order history | MD4/8 retention-safe references and immutable transaction snapshots |

Sources: core_app/models.py, core_app/decorators.py, buyers_app/views.py, qa_app/views.py, drivers_app/views.py, marketflow_project/settings.py, README.md and recursive dev tree at baseline SHA.

## Guardrails
No application changes, discretionary CI, protected-target merges or production deployment in this discovery batch. Do not publish secrets or personal data to this public repository. Static findings are not runtime-confirmed defects. Full source review, dependency audit, migration checks, application execution, browser validation and tests remain outstanding. Record evidence before claiming acceptance.

## Release planning
Roadmap V2 targets private alpha February 2027, Ghana pilot March 2027 and commercial launch April–May 2027, conditional on capacity, security, payments and local operational readiness. Seller-controlled pricing, morning market reference briefings, unified role-aware assistant and mobile-first PWA are approved product direction. Pilot city, fees, providers and operating policies remain open.
