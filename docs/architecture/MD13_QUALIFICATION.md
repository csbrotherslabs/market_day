# MD13 G · Qualification and handover

**Decision — NO-GO for external access.** [Draft PR 27](https://github.com/csbrotherslabs/market_day/pull/27) tracks the exact candidate and final Actions results. Keep the feature branch unmerged, synthetic profiles isolated and admission closed. A green test run cannot authorize a release.

## Evidence boundaries

The F parent is 6ac6676b141d4700f48b74b6481f454615b3b7e2. Local regression, recovery, demo and browser runs started from that checkout during G development. The independent event checks, founder replay and keyboard check were also exercised separately. The first G commit is 83d217abfcc9fa5fb3a7e40aef70d5eb2043b658. Use the head-specific CI log for final test counts. Never add reruns or overlapping suites to the total.

| Work | Evidence and disposition |
|---|---|
| G.1 Regression | Run the complete functional and PostgreSQL concurrency selection in the [workflow](../../.github/workflows/md1-qualification.yml). Includes migrations from legacy states and retained evidence rollback refusals. Check migration drift and the synthetic production settings check. |
| G.2 Marketplace | Rehearsed synthetic OTP registration, multi-seller fractional checkout, funding, procurement, independent inspection, sealed custody, delivery, settlement, reconciliation and removal. The [founder exercise](MD13_FOUNDER.md) ran with 36 fixture identities, 51 offers and 69 images. No human decisions recorded. |
| G.3 Security | Checked identity mismatch, reissue, simultaneous claims, expiry, disabled admission, session suspension, emergency close, immutable evidence and disabled guard detection. Independent history replay rejects manual decisions before a simulation. Closed profile W005 and W021 remain visible pending domain review. |
| G.4 Integrity | Integrated check passed on separate seeded demo data with 69/69 approved images, 18/18 MD8 guards and 11/11 MD9 E/F guards. Six demo contacts lack phone claims. No auto-linking. Demo finance tables are empty. Use the separate funded scenario for positive evidence. |
| G.5 Infrastructure | Local PostgreSQL 16.2, Redis and Celery smoke, mock communication and Lumi worker test passed. Encrypted recovery matched 146 tables, 1,890 schema/sequence entries and 69 files. Restore took 5.68 s at 0.66 s snapshot age. Disposable same-host results only. |
| G.6 Browser | 31 local Chromium tests passed after replacing a missing system executable. Mapbox overlay contract passed with a mock. Focused rerun covered keyboard data saving at doubled root text size, seven widths, two themes and private offline behavior. No physical device or assistive technology certification. |
| G.7 Capacity | Local sustained test ran 1,806.795 s including setup. 25 independent sessions completed 16,312 cart reads and 16,312 writes. Nearest-rank p95 was 1.963 s and 2.161 s respectively. No unexpected responses, no stock movement. Read margin is 37 ms. Repeat on target hardware under mixed traffic. |
| G.8 Supply chain and CI | Unfiltered local requirements audit reported Pillow 13.0.0 CVE-2026-137940. [Upstream](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) specifies 13.1.0. The rehearsal index offered only 13.0.0 at the top of the 13.x series. No suppression or downgrade. [Initial spatial job](https://github.com/csbrotherslabs/market_day/actions/runs/52005668186/job/160795946868) passed on PostGIS 3.5.2 with a qualified index. Local plain PostgreSQL correctly failed strict spatial checks. |
| G.9 Alpha decision | 0/15 founder groups accepted. T01–T20 remain governed by the [acceptance matrix](../roadmap/MD13_PRIVATE_ALPHA.md). A simulated alert timeline, role fixtures and localhost tests cannot establish staffed incident response, live isolation or field readiness. |
| G.10 Handover | Keep R01–R13 tracked. The following sequence defines prerequisites for consideration by the founder. No MD14 execution or provider activation is authorized. |

## Repeatable checks

1. Follow the [disposable setup](MD13_OPERATIONS.md) and use the workflow's test settings and mock key generation. Never share keys between environments. Run `python manage.py check`, `python manage.py makemigrations --check --dry-run`, fresh migration, migration check, full functional selection and the separate worker, browser and JavaScript suites.
2. Seed only a clean development demo as in CI. For the additional local image pass, verify the exact F archive digest first, stage the reviewed tree under static/images/catalog and import only in the isolated database. With test mode, debug off, mock limits and synthetic keys, run `python manage.py check_md13_integrity --require-complete-images`. Run on a quiescent copy. It delegates to the existing MD1–MD12 integrity commands and checks the history trigger and decision sequence. A run with no operator events reports zero founder passes.
3. Use `python manage.py md13_rehearse --catalog-zip <reviewed-zip>` and the [F simulation](MD13_FOUNDER.md) on separate fixtures. Run `MD13_SUSTAINED=1 python manage.py test core_app.md13_capacity --noinput` on an isolated test database. CI also runs the shorter concurrency smoke.
4. Run `sh scripts/md13_spatial.sh` on a disposable Compose host. Beyond extension and GiST detection, the populated check inspects the actual MD7 prefilter plan on a 10,000-point grid, compares exact results with a full scan, checks spheroid distance and rolls back rows. No sequential scan overrides. This grid does not establish real road coverage.
5. Review every job for the exact SHA, including the audit even when another job fails. Keep the target-profile `check_md13_infrastructure --catalog-zip <reviewed-zip>` mandatory. A positive spatial fixture never waives that check.

## Before MD14 or any external pilot

- Security and platform must qualify a patched Pillow build with clean audit and repeat image processing. Database owners must verify PostGIS, index plans and distances on the intended environment. Keep both gates mandatory.
- Platform and identity must prove restricted ingress, runtime secrets, revocation at every boundary, scoped private evidence and off-host restore with independent keys. Repeat isolation and recovery under representative load.
- Operations must name primary and backup owners and time an escalation drill. Product and QA must qualify physical devices, network interruptions, screen readers, Ghana address accuracy, consent withdrawal and the founder scenarios. Preserve signed evidence and close all outstanding critical defects before requesting a decision.
- Founder review comes before any cohort, market, hosting or spend commitment. Future Ghana payment, messaging, mapping and financial arrangements need independent technical, commercial and compliance qualification. Keep all real transactions and notifications disabled.
