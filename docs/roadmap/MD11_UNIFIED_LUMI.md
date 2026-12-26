# MD11 | Unified Lumi assistant architecture, intelligent orchestration and governance

Founder-approved implementation sequence. One assistant across workspaces. A through F authorized for implementation at this checkpoint. See [foundation decisions](../architecture/MD11_LUMI.md). Each subsequent batch requires founder approval. No paid or live providers. Founder approved all three F mockups and eight recommendations. MD12 owns role tools. MD16 owns advanced AI, local-language voice and prediction.

## A | Architecture, domain and infrastructure

- A.1 Review MD1–MD10 APIs, permissions, services, communication and Lumi boundaries.
- A.2 Separate conversation, orchestration, policy, provider, tool and response modules.
- A.3 Establish durable identities for conversations, messages, requests, executions, responses and evidence.
- A.4 Specify common structured request and response contracts for PWA and personnel, reserving future channels.
- A.5 Define interchangeable provider interfaces and deterministic mock operation.
- A.6 Enforce independent activation and stop switches and reject invalid configurations.
- A.7 Reuse Redis and Celery for bounded processing, recovery and expiration.
- A.8 Correlate lifecycle events, idempotent retries and outcomes.
- A.9 Enforce ownership, data minimization, audit linkage and historical preservation.
- A.10 Record migration and architecture decisions, structural checks, tests and checkpoint.

## B | Identity, conversations, context and memory

- B.1 Integrate MD2 authentication and MD8 phone identity.
- B.2 Resolve the active workspace and its current authority.
- B.3 Create, resume, retrieve, archive and expire conversations.
- B.4 Isolate accounts, roles, stores and assignments.
- B.5 Bind authorized market, catalog, cart, store, order and assignment references.
- B.6 Bound short-term context to the current authorized interaction.
- B.7 Support opt-in language, market, product and interaction preferences.
- B.8 Revalidate current records, grants and ownership before context reuse.
- B.9 Define content encryption, minimization, expiration and deletion separately from audit retention.
- B.10 Exercise switching, revocation, expiry, isolation, memory limits and recovery.

## C | Provider integration, intent recognition and orchestration

- C.1 Normalize provider inputs, outputs, usage and failures.
- C.2 Build reproducible mock scenarios for evaluation.
- C.3 Classify shopping, pricing, order, inventory, logistics, finance and support intents.
- C.4 Extract products, quantities, units, currencies, markets, dates and references.
- C.5 Clarify ambiguous entities, markets and actions.
- C.6 Plan bounded steps against registered capabilities.
- C.7 Coordinate dependent steps, intermediate results and safe termination.
- C.8 Ground answers in authorized records with timestamps, provenance and uncertainty.
- C.9 Bound tokens, costs, rates, timeouts, caching and circuit breakers.
- C.10 Test classification, ambiguity, malformed results, outages and unsupported requests.

## D | Governed tools, authorization and execution

- D.1 Inventory explicitly allowed capabilities.
- D.2 Validate schema, return type, required permissions and authority level.
- D.3 Restrict discovery to the current role.
- D.4 Check ownership, market, store, order participation and active assignment.
- D.5 Establish scoped read-only retrieval.
- D.6 Produce nonbinding previews without operational writes.
- D.7 Require version checks, locking, transactions and replay safety.
- D.8 Validate dependencies against unauthorized chaining and privilege escalation.
- D.9 Audit tool proposals, decisions, outcomes, failures and correlation IDs.
- D.10 Test invalid arguments, unknown tools, races, cross-account requests and partial failures.

## E | Security, privacy, confirmation and human governance

- E.1 Model threats to identity, conversation, retrieval, providers and tools.
- E.2 Treat all retrieved content and input as untrusted.
- E.3 Protect credentials, contacts, competitors, procurement and financial data.
- E.4 Require verified business facts for prices, inventory, payments and transactions.
- E.5 Bind confirmation to exact actor, scope, resource, action, payload, amount, version and expiration.
- E.6 Reuse stronger identity checks and MFA.
- E.7 Escalate disputes, ambiguous finance and exceptional requests to authorized humans.
- E.8 Preserve seller autonomy, financial controls and MD10 disclosure safeguards.
- E.9 Monitor redacted usage and support suspension and incident investigation.
- E.10 Exercise unwanted disclosure, untrusted instructions, replay, stale authorization and recovery.

## F | Premium assistant and omnichannel experience

- F.1 Review mobile and desktop mockups and establish shared Lumi design components.
- F.2 Build accessible, thumb-friendly mobile conversations.
- F.3 Build a collapsible desktop panel and expanded workspace.
- F.4 Support private history, search, creation and archive.
- F.5 Render structured product, comparison, order, delivery and operational cards.
- F.6 Preview synthetic actions, amounts, consequences, expiry, approval and cancellation.
- F.7 Establish contextual entries across authorized workspaces.
- F.8 Extend the MD8 synthetic inbound boundary with secure PWA handoff.
- F.9 Handle loading, offline use, errors, retries, screen readers and low bandwidth.
- F.10 Verify responsive layouts, focus, privacy and role changes.

## G | Integrated qualification and handover

- G.1 Exercise complete request, planning, policy and response lifecycles.
- G.2 Evaluate intents, entity extraction, clarification, grounding and refusals.
- G.3 Verify role, session, ownership, scope and MFA boundaries.
- G.4 Exercise controlled synthetic malicious-content and disclosure scenarios.
- G.5 Test confirmation, concurrent execution, expiry, replay and recovery.
- G.6 Run MD1–MD11 regression and inherited invariant checks.
- G.7 Qualify latency, query limits, worker recovery, cost ceilings and failures.
- G.8 Qualify mobile, desktop, role workspaces, mocked channels and accessibility.
- G.9 Rehearse migrations, PostgreSQL integrity, Redis/Celery, dependency audit and mandatory CI.
- G.10 Record evidence, rollback, limitations, open gates and MD12 readiness.

Preserve the inherited 690 tests. Require all MD11 tests to pass, zero cross-account disclosures, fabricated fixture facts, unauthorized or duplicate actions, confirmation bypasses, external model calls and AI expenditure. Real provider selection, cost acceptance and accuracy require independent approval and evaluation.
