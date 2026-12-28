# MD14 E · Ghana provider and commercial review

Desk review dated 28 December 2026 · R13 · T05, T13 and T14

**Decision — internal synthetic rehearsal only.** No provider selection, signed
quote, commercial policy, invitation, live credentials, spending or deployment
is approved. Revalidate every source before a decision. A regulator listing
cannot establish that a provider accepts this specific marketplace arrangement.

## 1. Operator workflow

Use `python uat.py review` from the initialized isolated checkout. It needs
no network, running database, worker or open gate. A nonzero exit means the
expected mock configuration was not established. A successful command still
reports blocked release and no budget authority. The founder overview shows
the same illustrative comparison. There is no approval button or write path.
Never use these constants in checkout, settlement, catalog or seller pricing.

## 2. Payment shortlist

The [Bank of Ghana register](https://www.bog.gov.gh/supervision-regulation/registered-institutions/list-of-licensed-psps/)
lists Paystack Ghana LTD, Hubtel LTD and Flutterwave Technology Solutions LTD
as Enhanced PSPs. Finance should confirm exact contracting entity, current
status and permitted flow directly before onboarding. Keep all three pending.

| Candidate | Public evidence | Decision and decisive question |
|---|---|---|
| Paystack Ghana | [Ghana tariff](https://paystack.com/gh/pricing) and [payment channels](https://paystack.com/docs/payments/payment-channels/) | Use as the first cost benchmark. Require a supported Ghana MoMo checkout for a verified phone with no email. The example includes email. Do not generate an address or change MD8 account policy. |
| Hubtel | [Developer pricing](https://developers.hubtel.com/pricing) explicitly describes placeholder figures. [Messaging options](https://hubtel.com/consumer/sms) vary by route. | Request a written merchant schedule and a separate transactional OTP quote. Verify statement detail for partial refunds, failed transfers and split seller obligations. No placeholder amounts in the model. |
| Flutterwave | [Ghana pricing](https://flutterwave.com/gh/pricing) lists 2% for wallet/MoMo. The [Ghana account guide](https://www.flutterwave.com/gh/support/general/heres-all-you-need-to-know-about-operating-a-flutterwave-account-in-ghana) lists 1.85% for MTN and Airtel/Tigo and 2.2% for Telecel. | Resolve which plan, network, caps, transfer tiers and taxes apply to the entity. Obtain a dated example invoice before comparing. |

Obtain written KYB, beneficial ownership, merchant and submerchant criteria,
prohibited uses, GHS settlement timing, reserves, refund windows, prefunding,
chargebacks, customer support response, incident escalation, reconciliation
formats and exit/data return terms. Ask who holds value between purchase and
delivery and who bears losses on a disputed order. No Market Day escrow or
stored value. No new recipient or payment credentials in UAT.

## 3. Comparable payment cost

Assume 100 successful domestic GHS 100 MoMo collections and the same total
payout principal across both cases. Apply Paystack's advertised 1.95% per
collection and GHS 1 per wallet transfer or GHS 8 per bank transfer. Compare
explicit transfers only. Confirm whether automatic merchant settlements,
recipient type and fee-bearing arrangements change the charge.

| Illustrative payout count | Collections | Wallet route including collection | Bank route including collection |
|---|---:|---:|---:|
| 100 | GHS 195 | GHS 295 | GHS 995 |
| 20 | GHS 195 | GHS 215 | GHS 355 |

For a mixed rail, add GHS 1 per wallet and GHS 8 per bank transfer to GHS 195
once. Do not sum the two route totals. Reducing transfer count saves GHS 80
or GHS 640 respectively under these assumptions. Confirm that aggregation is
permitted, meets seller cash needs and preserves traceability to each obligation.
This exercise sets no payout cadence or financial terms. Round each modeled fee
half-up to pesewas. Obtain provider rounding rules before relying on totals.

## 4. WhatsApp and SMS

Keep WhatsApp first and email optional. Review [Meta's pricing](https://business.whatsapp.com/products/platform-pricing/)
and [business policy](https://business.whatsapp.com/policy). Obtain sender and
business verification, approved templates, Ghana category rates, applicable
volume tiers, billing currency and any intermediary fees. Meter billable
delivered authentication, utility and marketing messages separately. Verify
service window exemptions. Keep price alerts separately opted in and suppress
them after withdrawal. No automatic marketing fallback to SMS.

Review [NCA VAS guidance](https://nca.org.gh/vas/) with local counsel and the
aggregator. Confirm the licensed party, sender approval, network coverage,
encoding, segmentation, opt-out, quiet hours and receipt semantics. Confirm
whether the business itself needs an authorization. For 100 synthetic login
attempts with 10 fallbacks of two parts each, budget 20 billable SMS parts
at the contracted route price plus separately billable WhatsApp deliveries.
A timeout is not proof of non-delivery. Bound retries, invalidate superseded
codes and reconcile late receipts. No live OTP, phone numbers or message bodies.

## 5. Mapbox and location

Retain Mapbox as the primary candidate under ADR-007. Review [usage pricing](https://www.mapbox.com/pricing)
and [storage rights](https://docs.mapbox.com/help/dive-deeper/understand-temporary-vs-permanent-geocoding/).
Model monthly web map loads, geocodes, Directions requests and Matrix elements
separately. Ten origins by three destinations consume 30 elements per matrix.
Apply each tier to aggregate account usage, then convert at a documented FX rate.
Never assume the free tier covers the pilot. Do not retain temporary geocodes
as durable delivery addresses. Qualify permanent rights or retain independently
provided pins and landmarks with provenance. Verify attribution, token scope,
host restrictions and budget cutoffs. Keep a manual landmark fallback.

Require independent field comparison of market entrances, nearby landmarks,
GhanaPostGPS references, routing errors and location withdrawal. No browser
GPS capture or live map calls during this review. Target PostGIS remains gated.

## 6. Privacy, taxation and accounting

Compliance should document controller and processor roles, registration,
notice, purpose, retention, rights requests, processors, cross-border locations
and incident notification duties against [Act 843](https://dataprotection.org.gh/wp-content/uploads/2025/05/Data-Protection-Act-2012-Act-843.pdf).
Obtain Ghana counsel's assessment of the specific proposed money flow. Keep
private agreements, tax IDs and evidence outside this public repository.

Accounting should assess principal versus agent, gross versus net reporting,
registration, item-specific exemptions, taxable commissions, delivery charges,
provider invoices, withholding, credit notes and refund treatment using the
[GRA VAT guidance](https://gra.gov.gh/domestic-tax/tax-types/vat-/) for the
current regime. Do not apply one blanket rate or infer revenue from GMV.

Reconcile provider transaction, internal ledger and settlement statement
by opaque reference, currency, gross, fees, tax, net and date. For a synthetic
GHS 100 collection with a GHS 1.95 fee withheld, expect GHS 98.05 net only if
the contract assigns the fee to Market Day. Preserve the full liability and
account separately for fees. A browser callback cannot prove receipt. Hold
unexplained differences, duplicate callbacks and uncertain payouts. Never
pay a seller again after a verified procurement purchase. Require independent
preparation, authorization and reconciliation under ADR-009.

## 7. Commercial decision and rehearsal

Calculate contribution per delivered order using approved platform revenue
less provider costs, variable delivery, errand, QA, packaging, support,
refund losses and promotion subsidies. Include costs of cancellations in the
period numerator. Report an empty denominator as unavailable. Keep pass-through
amounts distinct and account for tax and FX once. No approved revenue schedule
or complete cost base exists. Margin is unknown. Confirm monthly and daily
spend ceilings and shutdown ownership separately for each service.

| Mock scenario | Evidence expected before further consideration |
|---|---|
| T05 checkout | Phone-only identity, multi-seller allocation, duplicate notification, timeout then late success, no duplicate obligation |
| T13 reconciliation | Fee and settlement evidence, partial refund, one disputed difference on hold, reviewer independent of preparer, no automatic transfer retry |
| T14 messaging | Separate consents, stale code rejection, SMS fallback cap, withdrawal and no further digest |
| T02 location | Manual fallback, denied GPS, no persistent temporary result or billed external request |

Record each review privately with candidate, service, entity, reviewer, date,
quote version, validity, evidence reference, residual risk and decision.
Missing or expired evidence remains pending. Require separate founder approval
for any contract, credential installation, test spend or live pilot. Pillow,
target PostGIS and pending human and recovery qualification still apply.
