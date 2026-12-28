# MD14 · Controlled Ghana pilot

MD13 development accepted at fa1136c. External testing remains **NO-GO**.
This plan starts with supervised synthetic acceptance. Keep providers mocked,
CI deferred to G and all branches separate from dev. The [handoff](../architecture/MD13_QUALIFICATION.md)
and [risk register](MD13_PRIVATE_ALPHA.md) remain binding.

## Proposed batches and exit evidence

| Batch | Work | Required evidence |
|---|---|---|
| A | Founder walkthrough and defect triage (R05, R12) | 15 explicit decisions on one build, all passed, defects linked to retests |
| B | Controlled collaborative acceptance (local) | One roster, 15 sequential founder decisions on one build, evidence and defect review. No external admission |
| Pending release gates | Dependency and target qualification (R01, R02, R03, R10) | Clean audit with patched Pillow, image regression, target PostGIS populated plan and distances, secret isolation, capacity and budget review |
| C | Restricted access and field testing (R04, R07–R08, R11) | Prove expiry and revocation across sessions, files, sockets, jobs and handoffs. Test physical Android and iOS, screen readers, weak networks, shared phones, landmark accuracy and consent withdrawal |
| D | Operations and recovery (R06, R09) | Named primary and backup, timed incident drill, off-host restore with independent keys, reconciled evidence and custody records |
| E | Provider and commercial review (R13) | Document Ghana payment, messaging and mapping eligibility, compliance, accounting and costs. Require separate approval before any live use |
| F | [Service-backed marketplace rehearsal](../architecture/MD14_UAT.md#f--marketplace-rehearsal) on an isolated ten-seat roster | Train each role, rehearse shortages, disputed deliveries, support and daily close. Complete T16–T20 separately and show containment and rollback |
| G | [Consolidated qualification](../architecture/MD14_QUALIFICATION.md) | Full regression, critical workflows, integrity, CI and independent evidence review for one candidate. Founder decides separately on invitations, spend, deployment and live transactions |

## A · First supervised session

Follow the [isolated setup and recording procedure](../architecture/MD13_FOUNDER.md).
Keep the operator database isolated from web traffic. Use a separate disposable
mock UI fixture for observable screens. Mark any unavailable path blocked.
The simulation alone leaves T01 pending. Do not prefill decisions.

1. Record the clean SHA, UTC start, test device and mock boundary privately.
2. For T01 use synthetic identities. Check wrong-session and expired invitations
   before using a fresh invitation. Verify that the intended buyer can complete
   mock WhatsApp OTP and controlled SMS fallback in separate attempts. Retry a
   consumed code and confirm no second membership or elevated role.
3. Compare each result against the full matrix. On unexpected access stop,
   contain the fixture and escalate as P0. Missing evidence stays pending.
4. Retain a sanitized record privately with expected and observed results,
   evidence digest, decision, severity, owner and retest reference. Transcribe
   only the founder's explicit decision. Advance in order after each pass.

| Sequence | Review focus |
|---|---|
| T01–T05 | Enrollment, location, offers, fractional quantities and multi-seller checkout |
| T06–T10 | Reservation, procurement, substitution consent, QA and custody |
| T11–T15 | Proof, disputes, reconciliation, notification consent and Lumi |

## Pilot decision sheet

Planning range only, subject to founder review after qualification. One market,
50–100 customers, 15–30 vendors, 3–5 errand workers and 3–5 drivers.
Confirm QA and support coverage before committing to a cohort.

Proposed daily measures by Ghana delivery date. Report counts and denominators.
Mark empty samples unavailable. Review cancellations and missing feedback separately.

| Measure | Calculation | Proposed target |
|---|---|---|
| Fulfillment | Delivered orders / confirmed orders due | ≥95% |
| Accuracy | Verified correct lines including approved substitutions / delivered lines | ≥98% |
| On time | Delivered by promised deadline / delivered orders | ≥90% |
| Satisfaction | Mean submitted rating with response count and response rate | ≥4 of 5 |
| Proof | Deliveries with complete proof and audit history / deliveries | 100% |

Track contribution margin using approved revenue and variable cost categories
only. Hold expansion for missed targets. Stop intake for unauthorized access,
duplicate orders or charges, missing custody evidence or unexplained financial
differences. Preserve records, notify the assigned incident lead, reconcile and
require reviewed remediation before resuming. No automatic financial retries.
