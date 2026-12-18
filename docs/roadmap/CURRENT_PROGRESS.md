# Current progress — MD1

Updated: 2026-12-18. Milestone: MD1, Batch A — Development Environment, Dependencies & PostgreSQL Foundation.

## MD0 final disposition
MD0 Batches A–D were documentation-only and approved. PR #20 merged into `dev` on 2026-12-18. Verified merge/starting `dev` SHA: `d8e60c02fdfa5b790baab28cfd274810b59ebc42`. Prior MD0 feature-branch commit history and baseline findings remain in BASELINE_ASSESSMENT.md. MD0 runtime, browser, dependency and CI evidence were not collected. Unattended development is **not configured**.

## MD1 execution
Feature branch: `feature/md1-core-architecture-pwa` created from the SHA above. Founder-authorized MD1 Batches A–E; no merge into `dev` or `main`, infrastructure purchases, production deployment, or commercial-policy changes authorized.

### Batch A
In progress. Scope: reproducible Python/PostgreSQL/Redis/Celery/Docker development environment; safe environment-driven configuration; conservative dependency constraints and audit instructions; existing migration and application baseline validation; local setup and recovery documentation. Existing data, migrations, role flows and storefronts must remain intact.

**Evidence boundary:** GitHub contents can be inspected and committed, but command execution within the user's environment is not established. Do not mark install, migration, PostgreSQL concurrency, browser, audit, or CI checks passed without logs. No discretionary CI until final milestone acceptance.

### Next
Run targeted local checks on PostgreSQL; capture exact command outputs and migration checks before declaring Batch A accepted. Then proceed through MD1 B–E on the same feature branch. Correct A01 and A07 without weakening deny-by-default expectations. Resolve legacy role/checkout issues within their approved roadmap scopes. At MD1 final acceptance, consolidate CI and request explicit founder approval before merging.
