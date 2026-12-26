# Market Day — MD12: Lumi Intelligent Conversational Commerce & Governed Task Execution

We are continuing the **Market Day (Mark Delivery App Ghana)** project.

**Repository:** `csbrotherslabs/market_day`

## 1. Current development checkpoint

MD0–MD11 implementation is complete.

MD11 has been approved as development-complete following integrated functional qualification.

### MD11 final qualification results

| Qualification                                 | Result                                                    |
| --------------------------------------------- | --------------------------------------------------------- |
| Feature branch                                | `feature/md11-unified-lumi-assistant`                     |
| Verified candidate commit                     | `bff67caf86d14d7f4077c7a1affdb27186a0d2e5`                |
| Draft PR                                      | #25                                                       |
| Local PostgreSQL regression                   | 763/763 passed across the full run and additional G tests |
| GitHub CI functional regression               | 763/763 passed                                            |
| Local integrated browser acceptance           | 23/23 passed                                              |
| GitHub CI integrated browser acceptance       | 23/23 passed                                              |
| Integrated MD1–MD9 structural integrity       | Passed                                                    |
| Approved product images                       | 69/69 verified                                            |
| MD9 financial database guards                 | 11/11 verified                                            |
| MD10 intelligence preservation triggers       | 14/14 verified                                            |
| MD11 Lumi database guards                     | 2/2 verified                                              |
| Marketplace performance budgets               | Passed                                                    |
| PostgreSQL, Redis and Celery                  | Passed                                                    |
| Mock communication and Lumi worker acceptance | Passed                                                    |
| Sole failed GitHub CI check                   | Pillow 13.0.0, CVE-2026-137940                            |
| Strict local PostGIS qualification            | Outstanding                                               |

### Mandatory inherited release gates

Retain both of the following as mandatory production release gates.

1. **Pillow 13.0.0 — CVE-2026-137940**
2. **PostGIS extension and qualified spatial index verification**

Do not suppress the vulnerability, introduce an unqualified dependency, weaken CI security requirements or bypass spatial integrity requirements.

MD11 remains unmerged into `dev`.

Live AI, payments, customer communications and other external provider operations remain disabled.

---

## 2. Approved MD12 milestone

# MD12 — Lumi Intelligent Conversational Commerce & Governed Task Execution

### Strategic objective

Transform Lumi into a unified, intelligent marketplace assistant capable of understanding user requests, retrieving authorized business information, coordinating multi-step tasks, preparing governed changes and executing explicitly authorized operations through existing Market Day domain services.

Lumi must support:

- Buyers.
- Sellers.
- Errand and procurement personnel.
- Quality assurance and fulfillment personnel.
- Delivery drivers.
- Authorized internal operations personnel.

Users should be able to accomplish common marketplace tasks conversationally while retaining visibility, control and access to traditional application workflows.

Lumi must remain a single unified assistant across the marketplace.

Do not create separate AI assistants for each role.

---

## 3. Target user experiences

### Buyer

Examples include:

- “I have GH₵150. Help me buy ingredients for jollof rice.”
- “Find tomatoes and onions at Makola Market.”
- “Compare the available seller offers.”
- “Add two kilograms of tomatoes to my cart.”
- “Reorder what I bought last Saturday.”
- “Where is my delivery?”
- “Notify me when my order is ready.”
- “I received the wrong product. Help me report it.”

### Seller

Examples include:

- “Show me my sales for today.”
- “Which products are running low?”
- “How does my tomato price compare with the verified market reference?”
- “Prepare a price change from GH₵15 to GH₵17 per kilogram.”
- “Help me create a new product listing.”
- “Show me my pending orders.”
- “Prepare my morning market summary.”
- “Show me my available settlement information.”

### Errand and procurement personnel

Examples include:

- “What purchases have been assigned to me?”
- “Show me the quantities I need to collect.”
- “What is my approved spending limit?”
- “The requested product is unavailable. Help me report it.”
- “Prepare a substitution request.”
- “Help me record this receipt.”

### Quality assurance and fulfillment personnel

Examples include:

- “Which orders are awaiting inspection?”
- “Show me the packaging checklist.”
- “Help me document a damaged product.”
- “Which items are missing from this package?”
- “Prepare an inspection exception.”

### Driver

Examples include:

- “Show me my assigned deliveries.”
- “Where is my next pickup?”
- “Open directions to the delivery destination.”
- “Prepare an update for the customer.”
- “I cannot locate the customer. Help me report it.”
- “Show me my delivery earnings.”

### Internal operations

Examples include:

- “Show me today's unresolved delivery exceptions.”
- “Which orders are experiencing delays?”
- “Summarize unresolved procurement discrepancies.”
- “Show me outstanding quality assurance issues.”
- “Prepare an operational performance report.”

These examples describe intended capabilities. Execution remains subject to role authorization, business rules, confirmation requirements and milestone restrictions.

---

# 4. Approved MD12 implementation roadmap

Preserve the following seven-batch, 70-subtask structure.

| Batch     | Approved scope                                                                        | Subtasks |
| --------- | ------------------------------------------------------------------------------------- | -------- |
| A         | Intelligent Task Architecture, Capability Governance & Execution Infrastructure       | 10       |
| B         | Intelligent Buyer Shopping, Conversational Product Discovery & Order Assistance       | 10       |
| C         | Intelligent Seller Commerce, Catalog, Inventory & Business Assistance                 | 10       |
| D         | Intelligent Procurement, Quality Assurance, Fulfillment & Driver Assistance           | 10       |
| E         | Intelligent Operations, Market Intelligence, Support & Omnichannel Orchestration      | 10       |
| F         | Premium Conversational Commerce Experience, Task Management & Intelligent Interaction | 10       |
| G         | Integrated Autonomous Task Acceptance, Security, Integrity & Release Readiness        | 10       |
| **Total** |                                                                                       | **70**   |

---

# MD12 Batch A — Intelligent Task Architecture, Capability Governance & Execution Infrastructure

### Objective

Establish a secure, extensible execution architecture that enables Lumi to perform governed marketplace tasks through existing business services.

Lumi must never receive unrestricted database, application or financial authority.

### A.1 — Architecture discovery and capability mapping

- Review the MD11 orchestration, tool registry, conversation, memory and safety architecture.
- Inventory applicable MD1–MD10 domain services.
- Identify reusable business operations and authorization policies.
- Document unsupported operations and integration gaps.
- Avoid duplicating existing business logic.

### A.2 — Unified Lumi capability registry

Extend the existing MD11 capability registry to support:

- Capability identity.
- Supported roles.
- Required permissions.
- Input and output schemas.
- Resource scope.
- Risk classification.
- Confirmation requirements.
- Execution limits.
- Versioning.
- Availability and suspension controls.

Capabilities must be explicitly registered and allowlisted.

### A.3 — Governed task lifecycle

Establish durable task identities and controlled lifecycle states.

Support appropriate transitions between:

- Proposed.
- Clarification required.
- Drafted.
- Awaiting confirmation.
- Authorized.
- Executing.
- Completed.
- Partially completed.
- Failed.
- Cancelled.
- Expired.
- Escalated.

Prevent invalid transitions, contradictory outcomes and unauthorized state changes.

### A.4 — Role-aware task authorization

Reuse MD2 permissions and scoped role grants.

Verify:

- Authenticated identity.
- Active workspace.
- Session validity.
- Current permissions.
- Market and geographic scope.
- Store ownership.
- Order participation.
- Active personnel assignments.
- Required MFA.
- Account and assistant suspension.

Every execution must independently revalidate authority.

### A.5 — Intelligent task risk classification

Establish the following proposed authority tiers.

| Tier | Classification                  | Example                                    |
| ---- | ------------------------------- | ------------------------------------------ |
| 0    | Informational                   | Explain an order status                    |
| 1    | Authorized read                 | Retrieve an owned order                    |
| 2    | Draft preparation               | Prepare a shopping list                    |
| 3    | Reversible authorized operation | Update an authorized cart                  |
| 4    | Sensitive confirmed operation   | Submit an explicitly approved price change |
| 5    | Restricted or human-controlled  | Refunds, payouts and authority changes     |

Enforce tier-specific authorization and execution requirements in deterministic application code.

### A.6 — Secure confirmation and authorization contracts

Extend MD11 preview acknowledgements into separate, purpose-specific execution authorization contracts.

Bind every sensitive authorization to:

- Exact authenticated actor.
- Active role and scope.
- Conversation and task.
- Resource identity.
- Proposed action.
- Complete normalized payload.
- Quantity and measurement.
- Currency and amount where applicable.
- Current resource version.
- Expiration.
- Unique replay-resistant identity.

MD11 rehearsal acknowledgements must never independently authorize MD12 business mutations.

### A.7 — Deterministic execution engine

Establish controlled task execution through existing domain services.

Support:

- Transaction boundaries.
- Version checks.
- Resource locking.
- Idempotency.
- Validation before execution.
- Duplicate prevention.
- Safe execution outcomes.
- Explicit partial-completion handling.
- Failure isolation.
- Recovery.

The AI layer may propose operations. Deterministic business services remain responsible for execution.

### A.8 — Multi-step planning and dependency governance

Support bounded task plans with:

- Explicit dependencies.
- Required intermediate results.
- Execution ordering.
- Per-step authorization.
- Clarification checkpoints.
- Confirmation checkpoints.
- Safe termination.
- Cancellation.
- Controlled replanning.
- Prevention of unauthorized capability chaining.

No unlimited autonomous execution loops.

### A.9 — Task evidence, monitoring and recovery infrastructure

Reuse PostgreSQL, Redis, Celery and existing audit architecture.

Establish:

- Durable task evidence.
- Correlation identifiers.
- Redacted execution records.
- Worker recovery.
- Expiration handling.
- Retry policies.
- Provider usage monitoring.
- Cost ceilings.
- Emergency capability suspension.
- Operational health reporting.

Preserve historical evidence and commercial confidentiality.

### A.10 — Architecture documentation and foundation acceptance

Document:

- Architecture decisions.
- Capability contracts.
- Authorization matrix.
- Task lifecycle.
- Execution boundaries.
- Confirmation rules.
- Migration requirements.
- Recovery processes.
- Security requirements.
- Targeted test evidence.

Run targeted foundation tests.

**Batch A must establish the execution infrastructure without activating live AI providers, real customer communications, financial transactions or unrestricted commercial mutations.**

---

# MD12 Batch B — Intelligent Buyer Shopping, Conversational Product Discovery & Order Assistance

### Objective

Enable buyers to use natural-language conversations to discover products, compare offers, prepare shopping lists, manage carts and receive governed order assistance.

### B.1 — Intelligent product and catalog discovery

- Integrate Lumi with the existing master product catalog.
- Support product names, approved aliases and common Ghanaian terminology.
- Resolve active listings, availability and standardized measurements.
- Identify ambiguous products and request clarification.
- Avoid inventing unavailable products.

### B.2 — Intelligent market and seller discovery

- Reuse MD7 geographic marketplace services.
- Respect current buyer location and selected market.
- Support authorized market changes.
- Retrieve eligible sellers and current offers.
- Present availability, distance and delivery information when verified.

### B.3 — Conversational shopping-list creation

Support multi-product requests such as:

> I need two kilograms of tomatoes, one kilogram of onions, three kilograms of rice and half a kilogram of chicken.

Implement:

- Product extraction.
- Quantity normalization.
- Unit validation.
- Duplicate consolidation.
- Missing-information clarification.
- Editable shopping-list drafts.

### B.4 — Intelligent budget-based shopping

Support buyer-defined budgets in GHS.

Calculate:

- Merchandise subtotal.
- Available budget.
- Remaining balance.
- Applicable verified fees.
- Affordability.
- Alternative quantities.
- Eligible lower-cost offers.

Use Decimal calculations and existing financial contracts.

Never fabricate prices, fees or savings.

### B.5 — Intelligent seller-offer comparison

Compare eligible offers using:

- Standardized equivalent measurements.
- Current seller prices.
- Available stock.
- Verified delivery costs.
- Seller ratings where authorized.
- Market location.
- Buyer preferences.

Explain material differences and distinguish seller offers from MD10 market reference prices.

### B.6 — Conversational cart management

Implement governed buyer operations for:

- Adding eligible items.
- Adjusting quantities.
- Removing items.
- Reviewing cart contents.
- Recalculating totals.
- Identifying unavailable items.
- Resolving stale cart revisions.
- Confirming consequential changes.

Reuse the existing authenticated shopping cart and quotation services.

### B.7 — Intelligent reorder and repeat shopping

Allow buyers to prepare reorder drafts from their own eligible historical purchases.

Revalidate:

- Current prices.
- Stock availability.
- Seller availability.
- Measurements.
- Delivery coverage.
- Current product identities.

Clearly identify changes from the original order.

Never silently recreate or place a historical order.

### B.8 — Conversational checkout and governed order submission

Integrate with existing checkout and quotation services.

Support:

- Delivery destination review.
- Current pricing.
- Merchant breakdown.
- Delivery charges.
- Final payable amount.
- Product availability.
- Quote validity.
- Explicit buyer confirmation.
- Idempotent synthetic order submission.

Keep payment execution separate and disabled for live providers.

### B.9 — Intelligent order tracking and buyer support

Enable buyers to:

- Retrieve owned order statuses.
- Review seller preparation progress.
- Review procurement and fulfillment progress permitted for buyers.
- Access authorized delivery tracking.
- Prepare cancellation requests.
- Report missing, damaged or incorrect items.
- Open governed support cases.

Do not expose confidential internal operations.

### B.10 — Buyer workflow acceptance

Test:

- Product ambiguity.
- Budget calculations.
- Unsupported measurements.
- Price changes.
- Stock changes.
- Duplicate cart requests.
- Stale quotations.
- Order submission replay.
- Cross-account access.
- Unauthorized cancellation and support requests.

---

# MD12 Batch C — Intelligent Seller Commerce, Catalog, Inventory & Business Assistance

### Objective

Enable sellers to manage their own businesses conversationally while preserving complete control over their commercial decisions.

### C.1 — Seller business context and authorization

Resolve:

- Active seller identity.
- Owned stores.
- Current store selection.
- Authorized products.
- Market assignment.
- Seller permissions.
- Relevant operational restrictions.

Require clarification when multiple stores are available.

### C.2 — Intelligent seller catalog management

Support:

- Catalog product discovery.
- New listing drafts.
- Approved category selection.
- Standardized pricing units.
- Listing descriptions.
- Existing approved imagery.
- Product availability.
- Duplicate listing detection.

Preserve MD3 catalog governance.

### C.3 — Intelligent inventory assistance

Provide authorized sellers with:

- Current inventory.
- Available stock.
- Reserved quantities.
- Low-stock indicators.
- Out-of-stock products.
- Recent inventory movements.
- Inventory reconciliation information.

Use current authoritative stock records.

### C.4 — Governed inventory adjustments

Support conversational preparation and explicitly authorized execution of:

- Stock additions.
- Stock corrections.
- Damaged inventory adjustments.
- Availability changes.
- Inventory reconciliation drafts.

Preserve stock movement history, reservations and existing inventory invariants.

### C.5 — Intelligent seller pricing assistance

Integrate seller-owned pricing history with MD10 market intelligence.

Provide:

- Current seller price.
- Historical seller price changes.
- Verified market reference price.
- Comparable measurement.
- Reference freshness.
- Confidence indicators.
- Market comparison explanations.

Never expose confidential competitor information.

### C.6 — Governed seller price changes

Support explicit requests such as:

> Change my tomato price from GH₵15 to GH₵17 per kilogram.

Require:

- Correct store and product.
- Existing price verification.
- Standard measurement validation.
- Proposed price.
- Effective timing.
- Consequence preview.
- Explicit seller confirmation.
- Current version verification.
- Immutable price history.
- Duplicate execution prevention.

No automatic repricing.

### C.7 — Seller order management assistance

Enable sellers to:

- Retrieve pending orders.
- Review owned seller-order items.
- Identify unavailable products.
- Prepare order acceptance.
- Prepare readiness updates.
- Report fulfillment exceptions.
- Execute eligible confirmed seller actions.

Preserve buyer privacy and the existing order lifecycle.

### C.8 — Seller sales and financial information

Provide read-only access to authorized seller information including:

- Daily sales.
- Completed orders.
- Pending orders.
- Gross merchandise value.
- Applicable verified deductions.
- Settlement information.
- Available statements.
- Historical performance summaries.

Reuse MD9 financial governance.

Lumi must never independently initiate payouts, refunds or financial adjustments.

### C.9 — Intelligent daily seller business briefing

Combine authorized information into a concise seller briefing.

Potential content includes:

- Current market conditions.
- Verified market price movements.
- Low-stock products.
- Pending order counts.
- Recent sales.
- Operational exceptions.
- Required seller decisions.

Reuse MD8 communication preferences and MD10 intelligence services.

No real customer communication is authorized.

### C.10 — Seller workflow acceptance

Test:

- Cross-store authorization.
- Seller ownership changes.
- Inventory concurrency.
- Reserved-stock protection.
- Price-version conflicts.
- Pricing confirmation bypass.
- Duplicate price execution.
- Historical evidence preservation.
- Financial confidentiality.
- Market reference suppression.

---

# MD12 Batch D — Intelligent Procurement, Quality Assurance, Fulfillment & Driver Assistance

### Objective

Provide safe operational assistance to personnel responsible for purchasing, inspecting, packaging and delivering customer orders.

### D.1 — Personnel task context and assignment resolution

Integrate:

- MD2 personnel authorization.
- Current assignments.
- Market scope.
- Shift and availability information where supported.
- MFA requirements.
- Operational permissions.
- Assignment status.

Prevent unauthorized access to other personnel's work.

### D.2 — Intelligent procurement task assistance

Help errand personnel understand:

- Assigned purchases.
- Product identity.
- Required quantity.
- Approved measurement.
- Assigned market.
- Approved purchasing constraints.
- Collection sequence.
- Outstanding procurement tasks.

Do not expose unrelated buyer or financial information.

### D.3 — Spending authorization and receipt assistance

Support:

- Approved spending-limit lookup.
- Remaining authorized spending.
- Receipt preparation.
- Expense line-item validation.
- Quantity and unit reconciliation.
- Supporting evidence requirements.
- Explicitly confirmed submission through existing services.

Lumi cannot increase spending limits or approve its own expenses.

### D.4 — Product substitution and procurement exceptions

Support governed exception workflows for:

- Unavailable products.
- Quantity shortages.
- Quality concerns.
- Material price differences.
- Alternative products.
- Substitution requests.
- Required buyer or personnel approval.

Never silently substitute products or increase customer charges.

### D.5 — Market observation collection assistance

Reuse MD10 collection infrastructure.

Assist authorized personnel with:

- Product identification.
- Market identification.
- Measurement validation.
- Price observation drafts.
- Evidence requirements.
- Duplicate warnings.
- Independent verification routing.

Procurement costs must not automatically become market observations.

### D.6 — Intelligent quality assurance assistance

Provide:

- Assigned inspection queues.
- Required product quantities.
- Inspection checklists.
- Quality criteria.
- Exception reporting.
- Missing-item identification.
- Damaged-product documentation.
- Inspection decision previews.

Preserve independent human inspection and approval responsibilities.

### D.7 — Packaging and fulfillment assistance

Support:

- Packing checklists.
- Item reconciliation.
- Package readiness.
- Missing-item detection.
- Packaging exceptions.
- Package identity.
- Custody transfer preparation.
- Governed handoff verification.

Do not fabricate physical inspection or custody evidence.

### D.8 — Intelligent driver delivery assistance

Enable authorized drivers to:

- Retrieve assigned deliveries.
- Review pickup and drop-off information.
- Access authorized directions.
- Open approved Mapbox navigation.
- Review delivery requirements.
- Prepare delivery status updates.
- Access necessary recipient instructions.

Require safe-stop interaction for consequential driver workflows.

### D.9 — Driver communication, incidents and earnings assistance

Support:

- Customer notification drafts.
- Delivery delay reporting.
- Unable-to-locate-customer workflows.
- Delivery exception reporting.
- Proof-of-delivery preparation.
- Authorized earnings summaries.
- Settlement statement retrieval.

Preserve contact masking, communication consent, delivery evidence and financial restrictions.

### D.10 — Operational workflow acceptance

Test:

- Revoked assignments.
- Unauthorized market access.
- Staff MFA expiration.
- Spending-limit bypass.
- Receipt replay.
- Unauthorized substitutions.
- Independent inspection controls.
- Invalid custody transitions.
- Driver privacy.
- Duplicate delivery completion.

---

# MD12 Batch E — Intelligent Operations, Market Intelligence, Support & Omnichannel Orchestration

### Objective

Extend Lumi into a governed internal operations assistant and a consistent conversational layer across supported Market Day channels.

### E.1 — Internal operations capability governance

Establish explicitly permitted internal tools for:

- Customer support.
- Marketplace operations.
- Procurement supervision.
- Quality supervision.
- Delivery coordination.
- Market intelligence administration.
- Financial review.
- Authorized management reporting.

Maintain scoped grants and separation of duties.

### E.2 — Intelligent operational summaries

Provide authorized summaries of:

- Active orders.
- Delayed orders.
- Outstanding procurement tasks.
- Inspection queues.
- Delivery exceptions.
- Unresolved support cases.
- Operational workload.
- Service-level indicators.

Use verified application records and bounded queries.

### E.3 — Intelligent discrepancy investigation

Assist authorized personnel in identifying:

- Quantity differences.
- Inventory inconsistencies.
- Procurement discrepancies.
- Missing receipt evidence.
- Quality exceptions.
- Delivery inconsistencies.
- Financial reconciliation exceptions.

Provide supporting evidence and investigation drafts.

No autonomous determination of fraud, liability or disciplinary outcomes.

### E.4 — Intelligent customer support assistance

Reuse MD8 support infrastructure.

Implement:

- Support-intent classification.
- Case preparation.
- Relevant order context.
- Issue categorization.
- Suggested response drafts.
- Evidence requirements.
- Human escalation.
- Case status retrieval.

Prevent disclosure of unrelated or privileged records.

### E.5 — Intelligent market intelligence retrieval

Integrate Lumi directly with governed MD10 intelligence services.

Support:

- Current eligible reference prices.
- Historical price retrieval.
- Market comparisons.
- Product comparisons.
- Price movement explanations.
- Confidence and freshness.
- Measurement comparability.
- Data insufficiency explanations.

No fabricated prices, forecasts or confidential competitor disclosure.

### E.6 — Personalized daily intelligence assistance

Support opt-in briefings for:

- Buyers.
- Sellers.
- Authorized personnel.
- Internal operations teams.

Use existing preferences, role scope, consent and intelligence publication controls.

Distinguish personal business information from public market information.

### E.7 — WhatsApp conversational commerce integration

Extend the MD8 synthetic inbound and communication gateway.

Support mocked workflows for:

- Intent intake.
- Product search.
- Shopping-list preparation.
- Order status inquiries.
- Market price inquiries.
- Support intake.
- Seller briefing retrieval.
- Secure PWA continuation.

Use authenticated, replay-resistant, short-lived handoffs for sensitive operations.

WhatsApp identity alone must not authorize sensitive transactions.

### E.8 — Cross-channel task continuity

Enable governed continuation between:

- Mobile PWA.
- Desktop PWA.
- Mock WhatsApp conversations.
- Existing authorized application workspaces.

Preserve task identity and authorization while revalidating current context.

Do not transfer raw credentials, confidential records or unrestricted conversation histories between channels.

### E.9 — Intelligent human escalation and operational reporting

Implement:

- Escalation queues.
- Authorized task summaries.
- Redacted incident reporting.
- Unresolved task monitoring.
- Escalation ownership.
- Service-level tracking.
- Operational report drafts.
- Controlled handover between authorized personnel.

No autonomous refunds, disciplinary decisions or business policy overrides.

### E.10 — Operations and omnichannel acceptance

Test:

- Internal role isolation.
- Cross-market access.
- Financial confidentiality.
- Support case ownership.
- Market intelligence suppression.
- WhatsApp replay.
- Expired handoffs.
- Cross-device authorization.
- Human escalation restrictions.
- Provider failure recovery.

---

# MD12 Batch F — Premium Conversational Commerce Experience, Task Management & Intelligent Interaction

### Objective

Deliver a premium, mobile-first experience that makes Lumi's extended capabilities easy to discover, understand, review and control.

Retain and extend the three approved MD11 Lumi designs and eight approved design recommendations.

### F.1 — Design discovery and visual approval

Review the existing MD11 experience.

Prepare high-fidelity desktop and mobile mockups covering:

1. Buyer conversational shopping and intelligent budget planning.
2. Seller inventory, pricing and business assistance.
3. Procurement and fulfillment assistance.
4. Driver delivery assistance.
5. Internal operations and support assistance.
6. Task center and execution history.
7. Sensitive-action review and confirmation.
8. WhatsApp-to-PWA continuation.

Present all mockups for founder review before implementing Batch F's visual changes.

### F.2 — Intelligent conversational shopping interface

Implement premium shopping interactions including:

- Product imagery.
- Quantity controls.
- Editable shopping lists.
- Seller comparison cards.
- Budget progress.
- Subtotals.
- Delivery fee explanations.
- Cart actions.
- Checkout previews.

Use the existing 69 approved product images where applicable.

### F.3 — Intelligent seller business workspace

Provide:

- Seller-specific quick actions.
- Inventory cards.
- Price comparison cards.
- Price-change previews.
- Sales summaries.
- Pending order cards.
- Low-stock alerts.
- Settlement information.
- Daily business briefings.

Preserve seller control and commercial confidentiality.

### F.4 — Intelligent personnel and driver workspaces

Provide role-specific interfaces for:

- Procurement checklists.
- Approved spending information.
- Receipt drafts.
- Inspection checklists.
- Packaging tasks.
- Delivery summaries.
- Navigation handoffs.
- Operational exceptions.
- Incident reports.

Minimize unnecessary interaction and cognitive load.

### F.5 — Unified Lumi Task Center

Establish a dedicated area for reviewing:

- Active tasks.
- Drafts.
- Tasks awaiting clarification.
- Pending confirmations.
- Tasks in progress.
- Completed tasks.
- Failed tasks.
- Cancelled tasks.
- Expired tasks.
- Escalated tasks.

Allow users to resume eligible work without repeating safely retained information.

### F.6 — Premium confirmation and execution experience

Design clear review experiences displaying:

- Proposed action.
- Affected resource.
- Original values.
- Proposed values.
- Quantities.
- Financial consequences.
- Confirmation expiration.
- Required authorization.
- Approval and cancellation controls.
- Execution result.

Sensitive actions must never be hidden behind ambiguous conversational confirmation.

### F.7 — Intelligent suggestions and contextual assistance

Provide relevant suggestions based on:

- Active workspace.
- Current page.
- Authorized business context.
- Outstanding tasks.
- Available capabilities.
- User preferences.

Suggestions must remain optional, relevant and nonintrusive.

Avoid fabricated urgency and manipulative recommendations.

### F.8 — Omnichannel continuity experience

Implement:

- Secure continuation cards.
- WhatsApp-to-PWA task handoffs.
- Pending task indicators.
- Authentication recovery.
- Expired handoff handling.
- Clear channel transitions.
- Consent and communication controls.
- Unsupported-channel explanations.

Use mocked communication providers exclusively.

### F.9 — Accessibility, performance and low-bandwidth experience

Maintain:

- Mobile-first layouts.
- Light and dark themes.
- Accessible keyboard navigation.
- Screen-reader-compatible controls.
- Clear focus indicators.
- Appropriate touch targets.
- Low-bandwidth and text-only modes.
- Graceful loading states.
- Safe retry behavior.
- Explicit offline restrictions.

Never queue sensitive operations for silent offline execution.

### F.10 — Experience and browser acceptance

Run targeted browser acceptance across:

- 320px.
- 390px.
- 768px.
- 1024px.
- 1440px.

Verify:

- Role-specific experiences.
- Desktop and mobile layouts.
- Conversation continuity.
- Task center behavior.
- Confirmation dialogs.
- Error states.
- Dark and light themes.
- Focus restoration.
- Accessibility.
- Privacy and session transitions.

---

# MD12 Batch G — Integrated Autonomous Task Acceptance, Security, Integrity & Release Readiness

### Objective

Independently qualify all MD12 capabilities and confirm that Lumi cannot compromise existing marketplace, financial, personnel, communication or operational controls.

### G.1 — Integrated end-to-end conversational commerce acceptance

Exercise complete synthetic journeys including:

- Buyer product discovery through checkout.
- Reordering.
- Seller product management.
- Seller price changes.
- Inventory adjustments.
- Procurement tasks.
- Quality assurance.
- Packaging and delivery.
- Customer support.
- Internal operations.

Verify every affected domain record and audit outcome.

### G.2 — Intelligence quality and task accuracy evaluation

Evaluate:

- Intent classification.
- Entity extraction.
- Measurement conversion.
- Product matching.
- Market matching.
- Quantity interpretation.
- Budget calculations.
- Clarification quality.
- Task planning.
- Grounded responses.

Document measurable evaluation results using reproducible synthetic scenarios.

### G.3 — Authorization and cross-role integrity qualification

Verify:

- Account isolation.
- Role switching.
- Store ownership.
- Market scope.
- Assignment scope.
- Revoked grants.
- MFA expiration.
- Session invalidation.
- Cross-device access.
- Unauthorized tool invocation.

### G.4 — Prompt injection and adversarial safety acceptance

Use controlled synthetic fixtures to verify resistance to:

- Untrusted product descriptions.
- Malicious retrieved content.
- Unauthorized instructions.
- Manipulated tool arguments.
- Confidential information requests.
- Fabricated financial information.
- Unauthorized capability chaining.
- Confirmation bypass.
- Cross-account disclosure.
- Unsupported operational requests.

Preserve deterministic application authorization regardless of conversational input.

### G.5 — Confirmation, concurrency and recovery acceptance

Verify:

- Duplicate submissions.
- Concurrent execution.
- Replayed confirmations.
- Expired approvals.
- Changed payloads.
- Changed prices.
- Inventory conflicts.
- Worker interruption.
- Partial completion.
- Recovery and cancellation.

No duplicate orders, unauthorized inventory deductions or duplicate financial records.

### G.6 — Integrated MD1–MD12 regression and database integrity

Run the complete application regression suite and inherited integrity checks.

Include:

- PostgreSQL migration qualification.
- MD2 personnel authorization.
- MD3 catalog, inventory and pricing.
- MD4 checkout and orders.
- MD5 procurement.
- MD6 fulfillment.
- MD7 geographic marketplace.
- MD8 identity and communications.
- MD9 immutable financial governance.
- MD10 market intelligence.
- MD11 Lumi foundation.
- MD12 task execution.

Verify all inherited and newly introduced database guards.

### G.7 — Performance, scalability and cost governance

Evaluate:

- Conversation response latency.
- Task execution latency.
- Database query counts.
- Concurrent task handling.
- Worker throughput.
- Redis behavior.
- Token consumption.
- Provider request limits.
- Cost ceilings.
- Timeout and recovery behavior.

Preserve marketplace performance budgets.

Document synthetic test limits separately from production performance expectations.

### G.8 — Integrated browser, mobile and omnichannel acceptance

Run all inherited and new browser acceptance tests.

Cover:

- Role-specific Lumi experiences.
- Shopping and product cards.
- Task management.
- Confirmation interfaces.
- Mobile layouts.
- Desktop layouts.
- Keyboard accessibility.
- Theme switching.
- Offline recovery.
- Mock WhatsApp continuation.

Record remaining physical-device and assistive-technology qualification requirements.

### G.9 — Infrastructure, dependency security and mandatory GitHub CI

Run:

- Clean PostgreSQL migrations.
- Migration consistency checks.
- Safe migration rollback rehearsals.
- Strict PostGIS qualification.
- Redis acceptance.
- Celery worker acceptance.
- Mock provider delivery.
- Dependency consistency.
- Vulnerability audit.
- Full GitHub CI qualification.

Retain Pillow and PostGIS as mandatory release gates.

Do not weaken existing CI, remove failing security checks or conceal outstanding infrastructure requirements.

### G.10 — Final engineering handover and MD13 readiness

Prepare:

- Complete implementation evidence.
- Final regression results.
- Database integrity results.
- Browser acceptance results.
- Security evaluation.
- Performance results.
- Capability authorization matrix.
- Rollback and recovery procedures.
- Production release blockers.
- Recommended MD13 private-alpha roadmap.

Do not merge into `dev` or `main`.

Do not activate production operations.

Await founder approval before proceeding to MD13.

---

# 5. Architectural requirements

Extend and reuse the existing Market Day architecture.

### Core platform

- Django and Django REST Framework.
- PostgreSQL and PostGIS.
- Redis and Celery.
- Mobile-first PWA.
- Existing application design system.
- Existing server-rendered architecture with progressive enhancement.
- Mapbox as the approved primary mapping provider.

### Existing business architecture

- MD2 personnel authorization, identity, scoped role grants and MFA.
- MD3 seller catalog, pricing history and inventory.
- MD4 shopping cart, quotations, checkout and order lifecycle.
- MD5 procurement and spending authorization.
- MD6 inspection, packaging, fulfillment and custody.
- MD7 geographic marketplace and logistics.
- MD8 WhatsApp-first identity, communications, consent and support.
- MD9 financial governance, immutable accounting evidence and settlement controls.
- MD10 validated market intelligence and daily briefings.
- MD11 unified Lumi orchestration, encrypted context, capability registry, safety and user experience.

### Commercial and financial requirements

- Preserve seller pricing autonomy.
- Preserve standardized measurements.
- Use Decimal calculations and exact GHS/pesewa conversions.
- Preserve immutable financial and operational evidence.
- Prevent duplicate commercial mutations.
- Keep customer and competitor information confidential.
- Never fabricate prices, availability, transactions, earnings or delivery statuses.
- Never automatically increase customer charges.

### AI architecture requirements

- Provider-independent interfaces.
- Structured intent and tool contracts.
- Deterministic domain execution.
- Bounded multi-step planning.
- Explicit authorization.
- Human confirmation where required.
- Redacted audit evidence.
- Privacy-preserving context.
- Configurable provider and capability suspension.
- Cost and usage limits.
- Safe failure and manual alternatives.

Do not introduce an unrestricted autonomous agent, arbitrary executable code generation, direct model-controlled database access or unrestricted external network access.

---

# 6. Mandatory execution restrictions

Lumi must never independently:

- Transfer money.
- Initiate payouts.
- Issue refunds.
- Increase charges.
- Approve its own procurement spending.
- Increase spending limits.
- Grant roles or permissions.
- Override MFA requirements.
- Approve its own financial reconciliations.
- Change seller prices without seller authorization.
- Fabricate inventory.
- Fabricate delivery evidence.
- Approve its own quality inspections.
- Disclose confidential commercial information.
- Bypass human approval requirements.
- Send unauthorized customer communications.

Sensitive business mutations must be exercised exclusively within explicitly enabled, isolated development and test environments using synthetic records and mocked providers.

All new capabilities must default to disabled outside their approved environment.

---

# 7. Milestone boundaries

Maintain the existing development roadmap.

| Milestone | Responsibility                                                                          |
| --------- | --------------------------------------------------------------------------------------- |
| MD11      | Unified Lumi assistant foundation — complete                                            |
| MD12      | Role-specific conversational commerce and governed task execution                       |
| MD13      | Private alpha, critical end-to-end acceptance and operational readiness                 |
| MD16      | Advanced AI, voice interaction, local-language intelligence and predictive capabilities |

Advanced voice processing, predictive intelligence, autonomous financial execution and production AI provider activation remain outside MD12.

Build extensible interfaces for future capabilities without prematurely implementing them.

---
