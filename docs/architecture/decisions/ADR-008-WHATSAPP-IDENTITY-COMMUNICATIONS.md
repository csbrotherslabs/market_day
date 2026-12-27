# ADR-008 — Phone-first identity and WhatsApp-first communications

- Decision date: 2026-12-24. Founder approved the seven-batch MD8 roadmap and consolidated Batch A.
- Status: architecture approved; synthetic foundation implemented; live provider and production activation not approved.
- Starting candidate: MD7 `26bc695553e4cc7e78c0fa8e9115a78d5b128023`; separate `feature/md8-whatsapp-identity-communications`.
- Authority: [MD2 identity](../MD2_IDENTITY_PERSONNEL_GOVERNANCE.md), [MD7 logistics](../MD7_INTELLIGENT_LOGISTICS.md), and [MD8 implementation contract](../MD8_IDENTITY_COMMUNICATIONS.md).

## Decision

Ordinary accounts become phone-number-first with WhatsApp OTP preferred, controlled SMS fallback and optional email. Preserve stable Django user IDs, existing username/email sign-in and legacy account recovery throughout migration. Verified contact claims are separate from unverified Profile.phone, personnel legal identity, delivery contact snapshots and seller/driver records. Never infer verification, merge accounts, change ownership or issue privileges from a matched phone. Scoped approved role grants and staff MFA remain authoritative; phone OTP is not a staff second factor. Sensitive seller/personnel or contact changes require independent authorization and reauthentication; recovery for recycled/shared/lost numbers is governed, not automatic reassignment.

Meta WhatsApp Cloud API is the preferred primary provider following qualification. Use official versioned Graph API templates and webhooks rather than unofficial WhatsApp clients; SMS provider not yet selected. Maintain gateway interfaces independent of provider and channel. PWA remains authoritative for transactions, exact order/custody state and trackability; WhatsApp is informational and authenticated deep links lead into that workspace. Django/PostgreSQL, Celery/Redis and existing WebSockets remain infrastructure; DRF integration only where needed, no new dependencies or broker required in A. Hetzner remains candidate, not purchased.

Authentication proof and communication permission are different. Request-specific authorization for OTP; separate consent choices for transactional, support, market briefings and marketing. Do not classify marketing as utility to avoid charges or template rules. Enforce provider approval, language and purpose at actual send; accept opt-outs with prompt suppression and human support escalation. Service-window eligibility is determined from verified inbound events, never merely a request timestamp. Message acceptance is not delivery, reading, proof of handoff, or authority to mutate order status. Do not export GPS, package evidence, precise address, payment data or operational credentials in notifications.

## Security and costs

Environment-specific secrets, limited scopes; no client exposure or raw OTPs, tokens, phone numbers, message bodies, provider response bodies or private URLs in logs, broker or analytics. Production remains disabled; only explicit capped synthetic test/development mode. No external transport implementation, real credentials, paid calls, real SMS/WhatsApp trial or webhook endpoint in A. Future live activation has independent provider selection, privacy, retention, sender registration, template, credential, cost and founder approval gates. SMS does not automatically follow uncertain WhatsApp outcomes; ambiguity must be reconciled to avoid double send/charge. Reserving attempt count is not billed consumption; qualification will reconcile provider/provisioning charges, WhatsApp template categories and SMS segments with approved caps; zero paid budget until explicitly approved.

## Reference contracts (public documentation reviewed 2026-12-24)

- Meta Cloud API overview and official examples: https://developers.facebook.com/documentation/business-messaging/whatsapp/overview/ and https://www.postman.com/meta/whatsapp-business-platform/documentation/wlk6lh4/whatsapp-cloud-api
- Meta authentication template example: https://www.postman.com/meta/whatsapp-business-platform/request/6vkv46u/create-authentication-template-w-otp-copy-code-button
- Template management/categories: https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/message_templates/
- WhatsApp business policy (opt-in, opt-out, approved template and customer service window): https://whatsappbusiness.com/policy/
- NIST digital identity authentication guidance, for risk-informed design rather than a compliance certification: https://pages.nist.gov/800-63-4/sp800-63b.html
- Candidate SMS technical documentation: https://developers.hubtel.com/docs/api/v1/sms ; https://arkesel.com/developer-api/ghana/ ; https://www.twilio.com/en-us/guidelines/gh/sms

Revalidate exact API version, rate limits, signatures, commercial terms, Ghana carrier reach, retention and applicable privacy obligations before actual integration; vendor documentation is not field evidence or legal approval.
