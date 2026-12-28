# MD14 G · Real-user testing decision

**Hold external invitations.** Supervised local rehearsal may continue with
synthetic data. Keep the normal storefront, admin, public registration and all
provider credentials outside the tester listener. No deployment, payment,
live message, public tunnel or release is authorized.

Batch F was approved for development at 9e76984 on
`feature/md14-batch-a-collaborative-testing-center`. Use the full Git SHA in
the qualification run and in the campaign report. Evidence from a different
build cannot count toward a decision on this candidate.

## What the engineering run proves

On a dedicated non-root Linux runner use Python 3.12, PostgreSQL 16 client and
server binaries on PATH, Redis, requirements-uat.txt and Playwright Chromium.
Use a clean checkout and free loopback ports 55414, 16380 and 8014. Run
`python -u -m scripts.md14_qualification`. The harness creates fresh credentials,
a temporary home and databases, and stops its processes on exit. Never use
operator data or an active test machine. Only synthetic exercise data is
discarded. No participant credentials, screenshots or archive keys are
uploaded as build artifacts.

| Check | Evidence and limits |
|---|---|
| Isolated UAT | Launcher tests, clean migrations, migration drift check, six Testing Center suites, loopback Redis and Celery verification. The normal application suite runs separately. |
| Market exercise | Ten distinct browser sessions, one mock order, 0.75 kg at GH₵18, GH₵15 delivery, GH₵28.50 total. Check screenshot privacy, custody, support, independent finance steps, two matched statement items and the GH₵15 outside reimbursement. |
| T16 | Exercise wrong seat, suspension, build mismatch, evidence denial, emergency stop and session loss. Privileged staff MFA and grant tests remain in the ordinary application suite. |
| T17 | Verify worker queue isolation and task completion. Check the main workflow's broker tests separately. A timed worker interruption and replay with observers still needs evidence. |
| T18 | Chromium widths 320, 375, 768 and 1280 px. Require physical Android and iOS, shared handset logout, reader and keyboard use, poor connectivity and consent withdrawal checks with participants. |
| T19 | Trigger a synthetic P0, check all ten sessions and the attachment are denied, hand off and restore encrypted evidence into the empty drill database. Compare public table digests, schema objects, sequences and image bytes. No promotion. Require independent off-host custody, separate key recovery and timed human escalation. |
| T20 | Exercise invitation boundaries and roster removal. Require real founder decisions, linked retests and witnessed removal before admission. Automated seats have no authority to sign off. |

Use the GitHub Actions run for the candidate SHA on draft PR #29 for the
full regression, mock broker and browser suites, spatial sample and dependency
audit. Check every job independently. The new isolated exercise does not
approve a dependency, commercial policy or spatial target.

## Operator handoff

1. Follow [Batch F](MD14_UAT.md#f--marketplace-rehearsal) in the isolated
   profile. Use a clean checkout, migrate through 0011, restart web and worker,
   and verify the database and queue. Preserve the existing keys and evidence.
2. Start a fresh controlled round for this build. After preparation use
   `python uat.py readiness ID` with the numeric campaign ID. The read-only
   JSON contains no tester names, invitation links or private notes. It reports
   active roster memberships, not current attendance. A configured field
   window can be expired. Check the operator status before acting.
3. Check the build, roster, order outcome, open incident, hold, archive,
   screenshot feedback, outstanding defects and all 15 guided decisions.
   Review feedback in the founder view. A matched statement may still have
   residual buyer credit. Record a reviewed resolution separately.
4. End the local exercise with `python uat.py access stop` and verify closed
   admission. Preserve the SHA, times, results, defect references, incident
   ownership and independent review privately. Never post links or keys.
5. Obtain a separate founder decision for a named cohort and bounded private
   window only after the evidence below is reviewed. The report always withholds
   authorization. It cannot start a field window or issue tickets.

## Hold register

| Owner | Required evidence before clearing the hold |
|---|---|
| Engineering | Clear the unfiltered audit for [Pillow CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) with a reviewed fixed release and image regression. Never suppress the advisory. |
| Catalog reviewer | All six synthetic offers need reviewed approved images. On a quiescent candidate run the MD9 strict readiness check with PostgreSQL, complete images and mock configuration. Empty fixture images remain unapproved. Do not certify the separate local library from this checkout. |
| Database owner | Require PostGIS on the intended target, a populated indexed plan, reference distances and Ghana accuracy evidence. A passing disposable spatial job alone cannot clear this gate. |
| Founder and independent reviewer | Review the single-build campaign, all decisions, participant consent, privacy, device evidence and T16–T20. Record go or hold explicitly. No live traffic for unresolved critical defects. |
| Operations | Confirm primary and backup, stop procedure, access revocation, capacity and off-host recovery within the approved objectives. |
| Finance and provider reviewers | Resolve the delivery balance policy before real settlement. Retain the [nine commercial reviews](MD14_PROVIDER_REVIEW.md) and separate approval for any spend, provider activation or live transaction. |
