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

## B | Private conversation context

B.1–B.2. Only trusted Django callers provide the actor, selected workspace, channel and current server session. Reuse A's actor lock, live grant, session generation and privileged MFA checks. Bind the current MD8 mock OTP claim and revision when present. Legacy accounts without claim history can use their existing login. Retired claims fail closed. No lookup by phone, inbound authentication, message delivery or identity mutation.

B.3–B.6. Use lumi.context.start to obtain a private UUID. Pass it to retrieve, resume, append, archive or forget. Append returns the stable conversation UUID with A's per-turn message, request and response IDs. A retains independent single-turn evidence. Allow ten unexpired conversations per user including archives, thirty minutes absolute lifetime and six recent topic/result pairs with request IDs. Exact retries within that window reuse the original result. Reject displaced or unrelated replay keys. Archives remain readable until expiry and cannot resume. Only synthetic guide and limits topics reach the mock. No prompt text, order details, amounts, images or contact fields enter context.

B.5 and B.8. References are fixed at creation. Bind active market and catalog identifiers, buyer-owned order, owned seller store or assigned active driver/errand work. Require the matching market for store, order and assignment. For cart=True supply the trusted session object on every access. Bind a keyed digest of its cart and revision. Never persist the session key. Revalidate records and principal before reuse. Start a fresh conversation when changing references. These checks confer no authority for future domain tools.

B.7. preferences reads by default. Explicit opt_in=True replaces only the supplied allowlisted language, market, product and brief/detailed interaction choices for that workspace. Preferences expire after thirty days. False withdraws immediately. No MD8 consent or language changes and no implicit personalization.

B.9. Apply 0057 after 0056. Supply an independent randomly generated Fernet MD11_CONTEXT_KEY only in isolated mock settings. Scope and expiry are authenticated inside each ciphertext. Restore the same key after configuration loss. Never fall back to plaintext. Key rotation and backup retention require qualification before live use. Forget and withdrawal need current workspace authority but work without decryption. The expiry task core_app.lumi.jobs.expire_memory removes up to 100 due rows per invocation without decryption. Run repeatedly until drained. No periodic schedule activated. Reads enforce deadlines independently. Retain separate metadata audit events and A's immutable synthetic request and result records. Never reverse a populated table. Restore compatible code and retain the schema during recovery.

B.10. Run core_app.test_md11_context with core_app.test_md11_foundation and the MD8 signed boundary on isolated PostgreSQL. Wrap A's failed downgrade rehearsal in an outer transaction so the intervening empty B table is restored after the expected refusal.

## C | Mock intent orchestration

C.1–C.3. Internal orchestration.interpret accepts a trusted actor, workspace channel, private conversation UUID, prompt and optional server session. It reuses B authorization before and after classification. The local English grammar sends one category signal to MockClassifier. Seven reproducible SCENARIOS cover shopping, pricing, orders, inventory, logistics, finance and support. Exact response schema, category agreement, one usage unit and zero pesewas are mandatory. Raw prompts never enter audit, cache, broker or provider. A's two synthetic topics remain compatible.

C.4–C.5. Rehearse “price 2 kg tomatoes GHS at Makola 2026-12-25” or “order #12”. Recognize positive decimal quantities up to three fractional places, kg/litre/piece, GHS, ISO dates, numeric references and product or market phrases. Ask for one action or a matching selection when ambiguous. Dates and quantities are parsed only. No historical lookup, quantity conversion, charge or price inference.

C.6–C.8. The internal registry allows guide or match followed by describe. A missing prerequisite stops the plan before description. Only current conversation references can be matched. Sources identify validated rows and checked_at records the verification time, never a market observation time. Uncertainty is explicit. Responses establish context only. No tool invocation, operational status, financial data or private response cache. D owns governed retrieval.

C.9–C.10. Cap ASCII input at 256 characters and 32 whitespace tokens. Ten requests per actor and 200 globally per minute through the existing database throttle. A one-second elapsed deadline discards late results from the in-process mock. This does not interrupt a blocking call. Network timeouts must be qualified before any future live integration. Three failures in a 30-second cache window open the breaker until expiry. Breaker scope follows the configured Django cache, process-local by default. No retries. Rehearse with core_app.test_md11_intents. Keep real providers and public entry points disabled.

## D | Governed tool rehearsal

D.1–D.4. Call lumi.tools.discover with the authenticated actor, channel and private B conversation UUID. Supply the trusted server session for cart-bound conversations. Discovery returns names only for bound, currently accessible resources. Execution independently resolves the active grant and conversation and checks live ownership, market and assignment before and after locking. No administrator override or provider-initiated dispatch.

| Workspace | Names | Maximum disclosure |
|---|---|---|
| Buyer | order.read, order.preview | Own order state |
| Seller | store.read, store.preview | Owned active store availability |
| Driver | delivery.read, delivery.preview | Assigned or accepted delivery state |
| Errand | collection.read, collection.preview | Open matching collection assignment state |

D.5–D.6. Call execute with an empty dictionary for reads. A preview accepts exactly read (successful read UUID) and version (returned digest). Each invocation requires its own UUID4 key. A typed receipt contains the key, capability, allowlisted state, version and nonbinding flag. Preview text describes a manual workspace review. No mutation, money, contact, free-form content, external request, generic query or customer route. C classification alone grants no access.

D.7–D.9. PostgreSQL only. Actor locking serializes replay checks. Keep tool audit records for at least the full context lifetime. Replays fail closed and fresh reads require new keys. A keyed digest binds the projected state and relevant revisions to the actor, grant, conversation, channel, resource and market. A preview rechecks the original successful read event and current digest. No preview chains. A nested savepoint rolls back partial decisions on failure. Authenticated proposals, decisions, failures, replays and successes share the request correlation ID. Unknown tool names use a fixed label. No raw arguments in evidence. Invalid transport keys and failed authentication are rejected before proposal creation. Database outages can prevent audit persistence. Never treat a receipt as authority for a future write.

D.10. Run core_app.test_md11_tools on isolated PostgreSQL with A–C tests. Cover two concurrent callers, unauthorized access, malformed output, stale versions and dependency substitution. Use synthetic fixtures only. Keep MD12 business operations disabled.

## E | Safety and incident response

### E.1–E.4 and E.8 | Threat model

| Threat | Enforcement |
|---|---|
| Stolen session, changed grant or phone | Recheck B scope, generation, active claim and personnel MFA. Suspend the actor during investigation. |
| Prompt injection, malicious retrieved names or private data | Screen before classification. Reject risky phrases and unexpected label formats. Only category signals can reach the mock. Neither source text nor model prose can become a tool instruction or answer. |
| Fabricated prices, inventory, payment or transaction claims | C can confirm reference matches only. D exposes verified allowlisted status codes. No price, stock count, settlement or payment fact surface exists. Do not infer missing facts. |
| Competitor disclosure and unauthorized writes | No offer changes, private procurement terms, financial mutations or raw MD10 samples. Existing seller, finance and publication policies remain authoritative. |
| Forgery, replay, scope change or stale confirmation | Require a successful scoped preview, actor lock, fresh D read, exact payload, stronger identity and single-use audit event. |

English screening is conservative and can reject legitimate names. It is supplemental to strict structured outputs, role checks and closed tool registration. No arbitrary provider output or unrestricted prompt path is enabled.

### E.5–E.6 | Confirmation rehearsal

Use safety.acknowledge with the preview UUID and exactly action, state, version, amount_pesewas (integer zero only) and currency (GHS). The server checks the preview receipt, resource-bound version, current actor, grant, workspace, conversation and fresh state. The deadline is the earlier of context expiration and two minutes after preview. Buyer requires the current MD8 mock OTP claim. Other roles require valid MFA and are unavailable without it. One acknowledgement per preview under the actor lock. Retain the keyed evidence digest and correlation UUID. Never reuse this acknowledgement for business authorization or a monetary operation.

### E.7 and E.9 | Human review and containment

Market-bound interpretation produces redacted usage and triage events. Finance review requires FINANCE_REVIEW, support disputes and exceptions require CASE_READ plus CASE_DECIDE, and incidents require AUDIT_READ. Require approved market staff, verified email and MFA. Exclude self-review. The latest 50 matching events within seven days expose only timestamp and correlation UUID. Authorized reviewers use safety.review and existing governed workflows for investigation. No automatic case creation or messages. Without market scope, direct the user to manual support without guessing a destination. Blocked input takes precedence over routing. safety.usage returns 24-hour market aggregates for audit personnel.

Set MD11_SUSPENDED_USERS to comma-separated positive decimal account IDs without spaces. Restart web and worker processes together. Malformed entries deny access. For global containment use MD11_LUMI_STOP=1. Investigate linked audit events, revoke affected sessions or grants through MD2, and remove suspension only after review. Restart and verify with synthetic fixtures. Denied queued executions remain terminal. No automatic retry or production activation.

### E.10 | Verification

Run core_app.test_md11_safety with the four prior Lumi modules on PostgreSQL. Preserve the MD8 OTP fixture and database guards. The finance scenario now expects zero provider units and human review. Full security, integrated worker and browser qualification remain in G.

## F | Approved Lumi workspace

F.1–F.3. The founder approved the expanded desktop view, contextual panel, mobile designs and eight recommendations. The shared entry in base.html and public_base.html opens a native dialog with the same private form as /assistant/. Mobile and docked layouts use compact navigation. The expanded desktop view exposes search, chat and context together. The theme follows the existing preference or operating system and can be switched locally. No third-party requests are required by the Lumi page.

F.4–F.5. Keep B's limits and encrypted storage. Search the topic labels of up to ten current conversations, including archives. Retain at most six structured display turns per conversation. No raw prompt history. Demo cards are controlled illustrations using local catalog images. Synthetic Makola prices, fictional offers and the sample timeline are independent of live seller, MD10 and order records. User-entered questions go through C and E. Text-only mode suppresses product image loading. The brief preference compacts cards.

F.6–F.7. Where a page provides the relevant order, store or delivery assignment, offer contextual review. Otherwise select a record by market and resource ID in settings. B and D independently revalidate ownership and scope. Never trust launch attributes. Only a current D receipt can enter preview. The signed ticket expires within two minutes and binds the workspace session, conversation and exact E payload. Cancellation invalidates the acknowledgement. No price change, charge, dispatch, external approval or business write. Driver views instruct the user to park safely. QA and internal staff receive guidance only.

F.8. Signed MD8 mock metadata can surface as a private continuation for five minutes for an authenticated eligible buyer with the same active mock OTP claim. A locked POST records consumption once and opens an empty private conversation with a topic hint. No bearer link, customer communication, automatic login or import of WhatsApp text.

F.9–F.10. Keep the feature disabled by default. Local mock switches and a distinct context key are required. Private no-store responses, CSRF, current grant and session binding, generation checks and conversation expiration apply. No offline queue or local chat persistence. Failed refresh offers a GET retry without replaying POST. The UI uses keyboard-accessible controls, focus restoration and live regions. Rehearse with core_app.test_md11_workspace and core_app.lumi_browser_acceptance alongside E and the MD8 signed boundary. Full device, assistive technology, all-role and integrated acceptance remain in G.

## G | Qualification and handover

G.1–G.5. Run the seven core_app.test_md11_* modules against the real migration chain. The acceptance module links classification, scoped reference, D read and preview on a buyer-owned order. Reject mismatched references and unsafe input, verify unchanged order fields and exercise the real MD5 accepted collection fixture with loss of MFA. Retain A–F concurrency, malformed response, stale grant, acknowledgement, redaction, suspension and handoff tests.

G.6–G.9. The MD1 qualification workflow now includes Lumi regression, PostgreSQL metadata and trigger checks, live Chromium layouts and duplicate execution on the same isolated synthetic worker queue as the communication test. Use the existing database and loopback broker safeguards. Rehearse broker interruption with committed requests and duplicate recovery. The local mock order interpretation budget is at most 60 SQL statements, under two seconds, one classifier unit and zero pesewas. This is a regression ceiling, not a production latency forecast. Run check_lumi_foundation after check_market_intelligence --integrated --require-complete-images --require-mock-config with synthetic configuration. Run strict PostGIS separately. Keep dependency scanning unsuppressed.

G.10. Disable MD11_LUMI_MODE and set MD11_LUMI_STOP=1 across web and worker services for containment. Preserve PostgreSQL, private encryption keys, evidence and existing expiry cleanup. Revert application code to a schema-compatible version without reversing populated migrations. After review, recheck grants and provider switches, drain overdue mock requests via recover and verify both integrity guards. No migration introduced in G. MD12 planning may use these contracts only after founder review. No business mutations, production communications, deployment or release approval. Outstanding gates include Pillow 13.0.0 CVE-2026-137940, PostGIS, device and assistive technology validation, privacy and retention approval and live provider qualification. Record final checks against the draft PR head.
