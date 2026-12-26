# MD13 C · Funded marketplace journey

[Batch A risk register and acceptance plan](../roadmap/MD13_PRIVATE_ALPHA.md) · [Closed infrastructure boundaries](MD13_INFRASTRUCTURE.md)

Scope is synthetic PostgreSQL service integration with selected HTTP actions. The [journey](../../core_app/tests/test_md13_journey.py) runs the existing domain services on one buyer, one destination and one order with MD8 and MD9 mocks enabled throughout. No live request, commercial rate, access grant to a real user or privileged bypass is needed. Sessions in this test use the existing authenticated client helper. Browser acceptance and real-device measurements remain separate.

| Step | Action and required evidence |
|---|---|
| C.1 | Stage a Ghana phone registration, obtain the in-memory mock OTP and verify it. Use the resulting buyer for a Ghana market offer and confirmed pin inside a synthetic delivery zone. No secret is printed. |
| C.2 | Bind the seller offer to a kg catalog identity. Verify eligibility, then check the recorded kg, 0.750 quantity and GHS 10.02 unit price against the fixture. Commercial prices remain seller-controlled. |
| C.3 | Persist the session cart, bind its revision and destination to the quote, place twice and require one checkout. Compare the collection amount with the quote in pesewas. |
| C.4 | Deny premature seller confirmation, submit and verify the mock collection and post the funding journal. Reject a rival seller and move the owning seller to READY. |
| C.5 | Assign and accept collection, authorize spend, commit and independently verify the receipt, then require two-sided procurement handoff. No advance is issued. |
| C.6 | Assign QA, record measurements, approve, allocate the complete manifest, seal and release it. Partial approval must remain held. |
| C.7 | Dispatch and accept the current version, record both sides of package custody, depart and submit delivery through the driver endpoint. Require private sanitized proof and buyer handoff. Consent and tracking scope use a separate mock tracking fixture. |
| C.8 | Prepare, independently review, authorize and post the synthetic allocation. Verify reimbursement to the collector. Require three journals and two matched provider movements. The allocation is internal. A separate direct seller payout fixture covers the alternative route. |
| C.9 | Project the buyer delivery event once, deny duplicate projection and keep external outbox empty without consent. Read DELIVERED via the same buyer's scoped Lumi conversation. Separate briefing fixtures verify withdrawal, opt-out and removal of withdrawn price references from Lumi. |
| C.10 | Reject a pending or absent reconciliation. After independent closure, match the order's collection and payout identifiers, journals, amounts and GHS currency. Verify that checking creates no additional journal. |

## Repeating the check

Run `python manage.py test core_app.tests.test_md13_journey` with the PostgreSQL test configuration. A skipped SQLite run provides no acceptance evidence. Django destroys synthetic test records by default. For a retained equivalent fixture in a mock-enabled test or local development database, use `python manage.py check_md13_journey --order ORDER_ID --run RECONCILIATION_UUID`. The [command](../../core_app/management/commands/check_md13_journey.py) opens a read-only repeatable-read transaction. It does not repair records or authorize money movement.

This strict example covers complete reimbursement without advances, additional fees, partial fulfillment or an external delivery notification. Other valid settlement policies may fail its scenario-specific assertions. Use the existing domain integrity checks for the general population. Neither empty tables nor a matched run belonging to a different order constitute evidence. The closed alpha profile remains inaccessible. G retains the full suite, integrity and CI. Pillow and PostGIS remain mandatory release gates.

## Focused PostgreSQL selections

Run each group with `python manage.py test` followed by its labels. The second group repeats the journey after strengthening receipt checks.

~~~text
core_app.tests.test_md13_journey
core_app.test_md10_briefings.Briefings.test_withdraw_before_submit
core_app.test_md10_briefings.Briefings.test_opt_out
core_app.test_md12_operations.Ops.test_expiry
core_app.test_md12_operations.Ops.test_suspension
core_app.test_md12_operations.Intelligence.test_reference
core_app.tests.test_md7_tracking.TrackingTests.test_scope_consent_exact_receipt_and_departure
core_app.tests.test_procurement_exceptions.ExceptionTests.test_substitution_seller_then_buyer_no_execution_or_resume
core_app.tests.test_md9_reconciliation.ReconciliationTransferTests.test_collection_and_direct_payout_three_way
~~~

~~~text
core_app.tests.test_md13_journey
core_app.tests.test_md8_otp.PhoneOTPTests.test_sms_only_explicit_known_rejection
core_app.tests.test_catalog_governance.CatalogGovernanceTests.test_admin_identity_and_measurement_changes_rejected
core_app.tests.test_cart_governance.CartGovernanceTests.test_checkout_revision_and_replay_does_not_clear_new_cart
core_app.tests.test_md6_packaging.HeldPackagingTests.test_partial_held
core_app.tests.test_md9_reconciliation.ReconciliationTests.test_missing_or_mismatched_statement_followup_and_duplicate_rejection
~~~
