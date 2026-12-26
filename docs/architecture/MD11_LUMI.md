# MD11 A | Lumi foundation

[Approved 70-subtask plan](../roadmap/MD11_UNIFIED_LUMI.md) · [Assistant policy](PWA_INTELLIGENCE_ASSISTANT.md) · [MD8 boundary](MD8_IDENTITY_COMMUNICATIONS.md)

## A.1 Integration decisions

One Django service coordinates all workspaces. MD1 supplies the PWA and existing manual navigation. MD2 resolves the trusted Django actor, selected workspace, current grants, session generation, verified staff email and MFA. MD3 owns product identity, measurements and seller-controlled pricing. MD4 owns quotes, stock, orders and status. MD5 and MD6 own procurement, inspection, custody and independent decisions. MD7 owns Mapbox, scope and delivery location. Driver interaction needs safe-stop review before any UI. MD8 remains the sole consent, communication, signed inbound and phone identity boundary. Its metadata-only PWA_REQUIRED disposition cannot authenticate a conversation. MD9 alone owns exact GHS calculations, accounting evidence, charges, settlements and human approvals. MD10 alone supplies governed reference data. No domain read or write tool is registered in A.

## A.2–A.5 Interface and storage

Use core_app.lumi.orchestration.submit with a trusted authenticated Django actor and an envelope containing exactly key (canonical UUID4), channel (pwa or personnel) and topic (guide or limits). Background processing is for pwa only. No new HTTP endpoint, webhook, session or application UI. Future channels need an authenticated adapter. No free-form prompt, model credentials, business payload, tool name, role or owner ID can enter the envelope.

The conversations service locks the current actor, enforces policy and creates one isolated turn. The response contract exposes server-issued request, conversation, message and optional response IDs, status and fixed text. Read through conversations.response with the authenticated actor and request UUID. MockProvider receives only the topic and must echo the matching code. Unexpected output never becomes user-facing content. Tools always deny. The immutable execution ID is internal. No suggestions or generated facts.

## A.6–A.9 Controls

- Default disabled and stopped. A local test/development process needs both MD11_LUMI_MODE=mock and MD11_LUMI_STOP=0. Production rejects mock mode. Stop and restart all app and worker processes with MD11_LUMI_STOP=1 to disable submission, reading and processing. This setting is process-local, not a distributed live toggle. No external credentials or paid operations.
- Require one unambiguous active grant for the selected workspace. PWA uses buyer SELF or seller OWNED. Personnel uses approved DRIVER ASSIGNED or an approved active market grant with current staff MFA and verified email. No legacy staff fallback. Revalidate at response access. Do not issue personnel tasks to background workers.
- Treat account, grant, generation, topic and timing as restricted internal metadata. No transcripts or raw provider output. Retain requests, outcomes and redacted audit links under separate server-generated request correlation IDs. Protected ownership links prevent silent deletion. Before real users, establish retention and account erasure procedures in B. Never import earlier conversations.
- Serialize acceptance and processing by actor. Bind replay UUID to actor, generation, grant, role, channel and topic. Identical retries reuse evidence, conflicts deny. Reuse MD2 counters for 10 new requests per actor and 200 globally per fixed minute. One execution per request. Named outcomes are guide, limits, failed, denied or expired. No provider retry for malformed output.
- Publish only an opaque request UUID after commit. Lost publication leaves durable pending work. Local Redis/Celery uses JSON, late acknowledgement, ignored results, two operational database retries and 15/20 second soft/hard limits on supporting pools. Five-minute deadline. Recovery scans at most ten eligible pending rows per call. No periodic task installed. On an isolated mock instance run python manage.py shell -c "from core_app.lumi.jobs import recover; recover.run()" until the backlog drains. Expired requests get an expired outcome without invoking a provider. Rehearse process death and saturated queues again at G.

## A.10 Migration and verification

Apply core_app.0056_lumi_foundation after 0055. Adds LumiRequest, LumiExecution, constraints, recovery index and append-only guards. No data migration. Reverse only when both tables are empty. Otherwise stop processing and use a forward repair or qualified backup recovery. Never delete evidence to permit downgrade.

Run python manage.py check_lumi_foundation on quiescent migrated PostgreSQL. The read-only repeatable-read inspection checks both triggers, actor and grant binding, audit linkage, terminal outcome timing and overdue work. It does not reconstruct past permissions, certify AI quality or authorize deployment. SQLite checks are supplemental. No changes to the MD10 qualification workflow until G.

Mandatory inherited gates include Pillow 13.0.0 CVE-2026-137940, PostGIS, field evidence, device tests, privacy, staffing, commercial and financial approval. No provider activation, merge or deployment.
