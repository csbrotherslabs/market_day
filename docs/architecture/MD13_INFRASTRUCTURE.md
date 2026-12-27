# MD13 B · Infrastructure and security

Founder approved [A and its recommendations](../roadmap/MD13_PRIVATE_ALPHA.md). This checkpoint implements a closed rehearsal profile. No invite, provider, host, production change or deployment is authorized.

## B.1 · Dependency security

[Upstream advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) identifies Pillow through 13.0.0 and names 13.1.0 as patched. The package index in this rehearsal still tops out at 13.0.0. Keep development reproducible. [Alpha requirements](../../requirements-alpha.txt) and the infrastructure command independently reject that version. Alpha builds must fail until the patch is available. Rebuild in a fresh environment, record hashes, run pip check, unfiltered pip-audit, upload/catalog regression and G. Never substitute an old wheel, ignore a finding or reuse the development image.

## B.2 · Spatial database

Run `sh scripts/md13_spatial.sh` from a clean local shell with Compose v2 and the project virtual environment. The [fixture](../../compose.md13.yaml) uses a random project, loopback port 55413, ephemeral storage and generated credentials. It migrates from zero, creates the expression index and runs strict checks before teardown. Only the disposable DB uses a privileged fixture account. For alpha use separate operator provisioning of the extension and reviewed index DDL. Verify the application role cannot create extensions or change schema. Retain strict index checks, Ghana distance reference, representative EXPLAIN ANALYZE plans, rollback and restore evidence in G. Never point the script at an existing DB.

## B.3 · Environment

[Profile](../../marketflow_project/alpha.py) requires DJANGO_ENV=alpha, DJANGO_ALLOWED_HOSTS=market.alpha.internal, no debug, no extra CSRF origins, HTTPS and a dedicated application database. Use db.alpha.internal port 5432, market_alpha, market_alpha_app and a trusted PostgreSQL root certificate with verify-full. Keep migration credentials outside application processes. The internal names are proposed deployment contracts. Their existence and isolation require independent network checks.

## B.4 · Secrets

Inject runtime-only values through an isolated secret manager. Use separate random Django signing (at least 50 characters), DB and Redis passwords (at least 32 characters), independent Fernet keys for every KEYS entry, and a 32-byte lowercase hex-encoded MD9 webhook key. Never export credentials to logs, source, build arguments or fixtures. Check both value uniqueness and role isolation. Rotate by closing ingress, draining workers, retaining encrypted backups, re-encrypting and verifying dependent records with controlled old-key access, invalidating sessions and pending challenges, rotating service identities, verifying access denial with old credentials, then retiring old keys after restore approval. A rotation rehearsal is outstanding.

## B.5 · Sessions and admission

Host-only secure cookies, strict same-site policy, a 30-minute session limit and existing generation checks remain in force. The HTTPS boundary rejects all HTTP application routes including both signup flows, administration and media. Plain HTTP redirects to HTTPS. ASGI rejects sockets before reading data. F must replace the blanket closure with reviewed invitation enforcement, atomic single use, 24-hour expiry, immediate revocation and session, worker and socket tests. Never remove it merely to facilitate a demo.

## B.6 · Application controls

Deny framing, resource execution, sensors and caching on closed responses. Keep HSTS at one hour on the single internal host. Django W005 and W021 remain visible pending subdomain and preload review. No blanket proxy trust. Strip forwarded headers at the trusted loopback ingress. Enforce request size and rate limits there before opening. Re-evaluate CSP against actual pages in D/F. Restrict outbound networking at the host to private dependencies. Configuration guards alone cannot prove egress containment.

## B.7 · Media

Mount /srv/market-alpha/private on a dedicated encrypted volume owned by UID 10013, directory mode 0700, files 0600. No static alias, public URLs or shared development mounts. The archive checker matches every expected group and slug, rejects duplicate or extra members and validates bounded 320×320 static WebP bytes in memory. It grants no approval. Recheck approved database references, unrelated-user denial, restore, retention and deletion policy before F access.

## B.8 · Redis and Celery

Use separate rediss connections to redis.alpha.internal port 6379 with worker ACL on DB 0 and tracking ACL on DB 1. Use independent URL-safe passwords. Enforce key and command isolation with server ACLs and private networking. DB numbers alone provide no security boundary. Require TLS validation and dedicated service credentials. The broker uses the md13.alpha queue and md13: prefix, JSON, prefetch one, 90/120-second limits, no result backend, remote control or periodic schedule. Keep workers stopped until duplicate delivery, timeout, credential rotation, isolation and replay tests pass. Configure MD8_COMMUNICATION_MODE and MD9_PAYMENT_MODE as mock with positive bounded MD8_DAILY_ATTEMPT_LIMIT and MD9_MOCK_ATTEMPT_LIMIT. Omit external credentials and flags. Mail is discarded. Existing local-only execution guards remain intact.

## B.9 · Hosting decision

[Alpha image](../../Dockerfile.alpha) runs non-root with a loopback WSGI listener for a same-network-namespace TLS proxy. No socket service is exposed. Require private access, deny-by-default egress, immutable reviewed image digests, encrypted backups outside the failure domain and a read-only root with separate writable runtime paths. Hetzner remains a candidate. Neither a shared development server nor a public app endpoint meets the isolation requirement. Before selecting a host, obtain Ghana latency and availability measurements, a 25-user 30-minute concurrency report, a restore within 60 minutes with at most 15 minutes of loss, and founder approval of region, recurring cost and operational ownership. No purchase or site qualification occurred.

## B.10 · Acceptance

Run `python manage.py check_md13_infrastructure --catalog-zip PATH` under the protected profile with migrated PostgreSQL. A pass is necessary and insufficient for release. Also require clean audit, actual TLS and network isolation, service integration, backups, authorization and G evidence. The command is read-only and does not enable access.

Focused local evidence on this change:

- 22/22 passed using `python manage.py test core_app.tests.test_md13_alpha core_app.tests.test_md8_foundation core_app.tests.test_md9_financial_foundation.FinancialFoundationTests`. Includes isolated process startup, negative settings, transport denial, worker configuration, malformed archive and independent version/spatial failures.
- 69/69 external archive identities and WebP files validated without extraction or database approval. Installed dependency consistency passed. Shell syntax passed.
- Fresh PostgreSQL 16.2 migration through 0058 succeeded. Strict plain database run correctly failed with extension 0 and qualified index 0. No populated query plan evidence. Docker unavailable here, so image build and positive spatial rehearsal remain pending.
- **NO-GO** for invitations or release. No full suite, CI, live integrations or merge in B.
