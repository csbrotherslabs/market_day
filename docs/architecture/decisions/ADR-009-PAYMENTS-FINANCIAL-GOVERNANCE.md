# ADR-009 — Provider-independent Ghana-first payment and financial governance

Date: 2026-12-24 (founder roadmap approval). Status: approved architectural direction; mock-only Batch A foundation; no live processor, custody, funding or commercial fee policy approved.
Parent: MD8 candidate `423f211383441f894a055073984aef79b6d5bff2`; `feature/md9-payments-financial-governance`. No dev merge or deployment.

## Decision
Use GHS, Decimal and exact integer pesewas at the provider boundary. Market Day owns order/quote/evidence and internal double-entry financial obligations; qualified PSPs own actual collections and disbursements. Separate order, payment, adjustment, settlement and provider status. No order status, WhatsApp message, inspection, receipt or browser callback proves paid funds. No live stored-value wallet, escrow, independently held deposits, real payment credentials or autonomous Lumi authority. No automated charge for a procurement variance or substitution. Approved buyer consent and a new payment intent are required for any further amount. Preserve seller pricing autonomy and original quotation snapshots.

Use provider-neutral collection, refund, payout, verification and statement interfaces; no network provider in A. Default disabled; explicit bounded synthetic mode only in dev/test; production rejects any non-disabled mode. No direct PIN, card PAN/CVV, OTP, account number, phone, raw callback, secret or private payment destination in logs/broker/analytics. Hosted provider authorization and narrowly scoped server secrets must be qualified later. A typed sandbox observation cannot activate real funding.

## Qualification decision matrix (desk review, no commercial selection)
| Candidate | Qualification focus | Disposition |
|---|---|---|
| Paystack | Ghana MoMo, reference verification, webhooks, refunds, payouts, reports, compatibility with email-optional MD8 | Candidate only |
| Hubtel | Ghana coverage, payments and payout APIs, independent verification, references, statement detail, submerchant contract | Candidate only |
| Flutterwave | Ghana network coverage, collections/refunds/disbursements, settlement currency and timing, statement exports | Candidate only |

Public reference documentation reviewed for roadmap: Bank of Ghana approved issuers/PSP register https://www.bog.gov.gh/news/list-of-approved-electronic-money-issuers-and-payment-service-providers/ ; Paystack Ghana verification https://paystack.com/docs/v2/gh/payments/online/verify-payments and payment channels https://paystack.com/docs/payments/payment-channels/ . Paystack sample MoMo flow requests email; don't invent an email or undermine MD8's optional ordinary-account email. Reverify provider eligibility with the exact legal entity and licensed activities, availability for MTN/Telecel/AT, merchant/submerchant onboarding, KYB/KYC/AML, contracts, safeguarding/funds flow, fee schedules/limits, refund and chargeback coverage, payout timing, statement formats, tax/retention and local legal/accounting qualification. Vendor documentation alone does not certify merchant eligibility. Candidate websites for future qualification https://hubtel.com/ and https://flutterwave.com/ . No paid calls or credentials. No provider selected.

## Financial roles
Separate market-scoped FINANCE_READ, FINANCE_PREPARE, FINANCE_REVIEW, FINANCE_AUTHORIZE and FINANCE_RECONCILE. Reuse MD2 governed staff grant workflow, no auto-grants and no legacy or technical fallback. Require verified email, fresh MFA (15-minute proposed engineering limit), active approved market, separate reviewer/authorizer and no self-benefit. Finance gates are separate from generic operations policies. No real transactions or payout approvals exist in A. B–F must retain immutable independent evidence and recheck authority under actor locks, before every sensitive transition and on replay. Legal finance policy remains unapproved.

### Batch E implementation boundary
The synthetic allocation/payout implementation retains explicit market policy revisions, opaque reviewed destinations and separate order-bound instructions for advances, unused returns and final obligations. Direct seller and receipt-based procurement routes are mutually exclusive; an advance offsets the original receipted expense instead of a duplicated cash payout. Unallocated buyer liability remains held. Fees and compensation are synthetic fixtures only, not approved commercial settings. No settlement is proof of provider transfer, and generic reversals or automatic retries are prohibited. Uncertain/failed transfers and post-allocation refund requests require separate reconciliation governance in F/G.
