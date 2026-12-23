# SPEC-087 Review Remediation (v0.69.1)

Date: 2026-12-23

Post-release code & doc review of the SPEC-087 v0.69.0 delivery train
(`70ba535c..aa905d97`, 47 files). Verdict: **no critical or major defect** —
authorization ordering (requester verified before reconciliation on both
410 branches), SQL cutoff/claim-once guards (`TIMESTAMPTZ` + DB `now()`,
legacy `park_kind` backfill), tier-derivation edge cases (empty/unknown/
mixed batches, browser-flow and executor-staging parks stay `tools:mutate`),
and the R-4 no-new-authority proof all verified clean. Two findings were
remediated as a patch release; **no requirement, contract, or authority
change**.

## Findings and fixes

- **M-1 (minor, race truthfulness).** The lazy confirm-route reconciliation
  (`_reconcile_orphaned_confirmation`) answered `410 confirmation expired`
  unconditionally after its claim-once write. If a racing within-TTL approve
  on the owning replica won the durable outcome in the claim→persist window
  (cross-replica clock skew), the losing caller received a false "expired"
  while the record was actually `approved` and the batch executed — and the
  structured reconciliation log line became untruthful. The durable
  invariant always held (exactly one stored outcome, no double execution,
  no unauthorized run). Fixed with a post-write re-read: `approved`/`denied`
  answers the truthful structured `409 already_resolved` (same detail shape
  as the SPEC-031 R-4 path), a lost or unreadable write keeps the caller's
  404, and only an actual `expired` outcome logs and answers 410 — mirroring
  the memory sweep's existing post-write guard. Regression test:
  `test_confirm_orphan_reconciliation_answers_409_when_racing_approve_wins`.
- **N-1 (nit, wording).** The R-1 acceptance parenthetical ("shared
  scenario suite against the store seam") and plan.md Test Strategy read
  stronger than the shipped evidence: 7 memory behavioral scenarios + 2
  Postgres SQL-shape pins against a fake driver — the test file's house
  convention, already recorded honestly in tasks.md. Both claims scoped to
  the shipped shape; correction logged in the spec changelog.

## Verification

- `tests/test_confirmation_records.py` **59 passed** (+1 regression test);
  agent-platform full suite **2581 passed + 32 subtests**.
- Root `make verify` exit 0, including the 797-case SPEC-063 campaign
  (797 passed / 2 deselected, 37:17).
- `make docs-check` and `make validate-version` PASS at VERSION 0.69.1
  (27-surface lockstep).

## Operator action

None required. The fix only changes the losing racer's response on an
already-approved record from a misleading 410 to the truthful structured
409 the portal already handles; expiry, sweep, and approval behavior are
unchanged.