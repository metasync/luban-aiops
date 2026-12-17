# SPEC-085: Postcondition Verification — Step Attribution, Masking-Robust Grading, and Recovery Settling for Multi-Step Chains

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-11
- approved: 2026-12-14
- delivered: 2026-12-15 as v0.67.0
- release slice: R4 bounded-action usability hardening; **v0.67.0**, pinned on approval
- related ADRs: ADR-0011 (composition carries no authority), ADR-0017 (bounded
  read-only multi-agent orchestration)
- discovered by: SPEC-084 approve-and-execute live acceptance, Drive B
  ([[2]] two-step chain), attempts 4 and 8

> **Approved 2026-12-14:** the operator ratified all four Open Questions
> exactly as recommended (`draft → approved`); target **v0.67.0** is
> pinned and implementation is authorized to begin. Commit/push, version
> bump, release, and deployment remain separate gates.

## Summary

The delivered SPEC-081/082 post-execution verification seam reliably
**fails closed** after step 1 of a two-fault recovery chain, so a registered
multi-step plan can never advance to step 2 in this environment. This spec
captures that finding and proposes remediation directions. It is a product
follow-up, **not** a safety regression: the fail-closed behavior is correct
and the SPEC-084 controller rightly refuses to stage step 2 on an unconfirmed
postcondition.

## Motivation

- **What happens today.** After a real, exactly-once step-1 execution
  (`k8s.delete_pod`) whose replacement pod genuinely recovered (Ready 1/1, 0
  restarts), `verify_step_postcondition` graded `met=False` and parked a
  deterministic re-plan clarification; the SPEC-084 controller blocked
  `chain_diverged`. Reproduced identically on attempts 4 and 8.
- **Evidence (SPEC-084 attempt 8, audited verdict text,**
  `.workspaces/spec084-drive-b-attempt8-postcheck-evidence.log`**).** The
  grader returned `met=False` for three substantive reasons even though the
  replacement was Ready:
  1. **Non-attribution.** The post-execution re-diagnosis is a separate
     read-only turn; it reported the target pod was "deleted by something
     outside this session between diagnosis steps. I did not do it and cannot
     attribute it." The declared postcondition's causation clause ("the
     ReplicaSet creates a replacement" *because of this step*) therefore could
     not be satisfied by a turn that has no record of performing the mutation.
  2. **Masking defeated the evidence.** SPEC-083 field-aware masking redacted
     the diagnosis table's replacement-pod row, so the recovery values were
     "not actually readable in the returned text." The grader was blinded to
     the very Ready/restart evidence it needed.
  3. **Residual second fault.** In a two-fault scenario the second pod is
     still crash-looping after step 1 (it is step 2's target, by design), so a
     whole-workload view concludes "the fault is not cleared in the
     namespace."
  Under the seam's strictness rule, an unattributable deletion plus partially
  redacted replacement evidence is "not clear confirmation; met=false."
- **Why this slice.** Not urgent for v0.66.0: the behavior is fail-closed and
  safe. It becomes relevant before any production multi-step recovery chain is
  expected to advance past step 1, since causes 1 and 3 are inherent to the
  delivered design (fixing masking alone would not let the chain advance).

## Requirements

Each requirement is stable once the spec is `approved` and carries testable acceptance criteria.

### R-1: Step-scoped attribution of the executed mutation

The post-execution verification must be able to attribute the just-executed
step's mutation to that step, rather than re-deriving causation from a
read-only re-diagnosis that has no record of performing it.

Acceptance criteria:

- The verdict for step k is graded against the executed step's own
  confirmed dispatch/receipt (tool, arguments, execution_id) as the
  authoritative cause, not against a fresh read-only turn's guess about who
  mutated the cluster.
- A replacement created by the ReplicaSet in response to the step's own
  confirmed delete is treated as attributable to that step.
- The read-only re-diagnosis still runs and still informs the *state* half of
  the postcondition; it is simply no longer asked to prove causation it cannot
  observe.

### R-2: Masking-robust grading

Postcondition grading must operate on governed evidence that is not blinded by
display/durable masking, mirroring how the SPEC-084 controller verifies the RAW
parked payload rather than the masked display copy.

Acceptance criteria:

- The grader receives the recovery-relevant fields (pod identity, phase,
  Ready/ContainersReady, restartCount) in an unmasked-or-structured form
  sufficient to confirm the postcondition.
- Display/durable masking of the human-facing card is unchanged (redaction is
  never weakened for humans); only the grading input path is affected.
- A postcondition is not graded `met=False` solely because a display mask
  redacted the evidence the grader needed.

### R-3: Per-step (not whole-workload) postcondition grading in a chain

For a non-final step of a registered multi-step plan, grading must evaluate the
step's own declared postcondition, tolerating that later steps' targets remain
faulted by design.

Acceptance criteria:

- After step 1 of a two-fault chain, the residual fault addressed by step 2
  does not by itself force `met=False` for step 1.
- The step's declared postcondition (e.g., "the named pod's replacement reaches
  Ready with sustained low restartCount") is graded on its own terms.

### R-4: Bounded recovery settling window

Where a step's postcondition is an eventually-consistent recovery state, the
seam may allow a bounded settle/poll window before grading `met=False`, so a
replacement that is converging to Ready is not prematurely failed.

Acceptance criteria:

- The window is bounded (configured ceiling; never unbounded) and read-only
  (no extra mutations, no widened authority).
- On expiry without confirmation the seam still fails closed exactly as today.
- Default behavior preserves current fail-closed semantics when the window is
  disabled.
- Confirmation is STABLE, not a single sample: the window advances the chain
  only after two consecutive met re-grades (v0.67.1 hardening, L3 review
  CWE-693); on expiry the seam fails closed on the first-pass grade. The
  deadline is checked at each attempt's start and the final sleep may
  overshoot by less than one interval (v0.67.2 review remediation); values
  below ~2 intervals cannot stably confirm and fail closed.

## Non-Goals

- No change to the SPEC-084 acceptance controller's `chain_diverged` refusal —
  that safety property stays.
- No change to human-facing display/durable masking (SPEC-083) — R-2 affects
  only the grading input path.
- No new mutating authority for the postcheck seam; it remains read-only.

## Impact

- products touched: `products/agent-platform/src/agent_service/services/orchestration.py`
  (`verify_step_postcondition`, `observe_step_postcondition`, the postcheck
  prompt/grading path), possibly `runtime_settings.py` (settling-window knob).
- contracts touched: `none` anticipated (audit vocabulary already carries the
  `post_execution_verification` phase + `met`/`evidence`).
- identity / policy / audit / execution safety impact: grading input path only;
  no authority widening; fail-closed semantics preserved on any uncertainty.
- living state docs to update on delivery: SPEC-082 spec.md (superseding
  note), the recoverable-fault operator guidance, delivery-roadmap if sliced.

## Open Questions (resolved 2026-12-14)

- **OQ-1 (R-1 attribution source):** Resolved — the confirmed dispatch/receipt
  is a **structural precondition** for causation, not a model-inferred judgment.
  The receipt facts (tool, arguments, execution_id, status=succeeded) enter the
  grading prompt as governed context; the model grades only the **state half**
  ("is the replacement Ready with sustained low restartCount?"). The read-only
  re-diagnosis still runs and still informs state; it is simply no longer asked
  to prove causation it cannot observe. Aligns with ADR-0011 (composition
  carries no authority) and mirrors SPEC-084's RAW-payload verification pattern.
- **OQ-2 (R-2 masking-robust grading input):** Resolved — grade on the
  **structured tool-read result (pre-masking)**. The field-aware
  `structured_redactor` (SPEC-083) operates on the display/durable copy for
  humans; the grading path taps the raw structured result before redaction.
  No field-exemption allowlist (fragile, drifts with new tools, blurs the
  masking boundary). Human-facing card and durable audit copy remain fully
  masked — redaction is never weakened.
- **OQ-3 (R-4 settling window location + ceiling):** Resolved — inside the
  seam (`observe_step_postcondition` / the grading path), **default-off**
  (`POSTCHECK_SETTLE_SECONDS=0`), ceiling **60 s** (matches the SPEC-084
  adapter's proven `_RECOVERY_WAIT_TRIES=12 × 5 s`). The controller is
  unchanged; `chain_diverged` safety property stays verbatim. On expiry
  without confirmation → `met=False` as today. Read-only: the settle loop
  re-polls the same read-tier probe (no extra mutations, no widened authority).
- **OQ-4 (release slice):** Resolved — **R4** (approval-gated bounded-action
  hardening), target **v0.67.0**. Direct usability follow-up to the
  execute-mode acceptance proven in v0.66.0; hardens the delivered multi-step
  chain so it can advance past step 1. R5 (external-API productization) is
  parked with no second consumer.

## Changelog

- 2026-12-17: **v0.67.2 post-release review remediation** — the combined
  code & doc review of the v0.67.1 train found the settling loop's
  reserve-a-full-interval deadline check made stable confirmation
  unreachable for knob values ≤ 10 (silent no-op, fail-closed direction).
  Fixed: deadline checked at attempt start (final sleep may overshoot by
  < one interval); docs state the effective minimum (~2 intervals; keep
  using 30). Also: cap formula aligned to `max(1, min(12, s // 5))` in all
  doc surfaces, stale "docs-only v0.67.1" references corrected, portal
  setup.ts historical comment restored, and a new
  `test_settling_nonconsecutive_met_fails_closed` (T,F,T) pins the
  consecutive requirement. No guard weakened.
- 2026-12-17: **R-4 settling window hardened** (v0.67.1) per the push-gate
  L3 deep review finding (`security-decision-weakening`, CWE-693, medium;
  operator-approved fix): the chain advances only after TWO consecutive
  `met=True` re-grades (a lone probabilistic flip never authorizes the next
  mutating step); re-grades bounded by an explicit cap
  (`max(1, min(12, settle_seconds // 5))`); on expiry the seam fails closed on the
  first-pass grade; the audit detail gains `settle_attempts` /
  `settle_verdicts` / `settled` (same closed vocabulary). Proofs:
  two-consecutive-met pinned in `test_settling_retries_until_confirmed` +
  new `test_settling_single_flip_fails_closed`. No guard weakened; default
  still 0. Released as v0.67.1 together with the SPEC-084 G-3 re-drive
  addendum records.
- 2026-12-16: **live two-step proof landed** — the SPEC-084 G-3 Drive B [[2]]
  re-drive PASSED on the real dev-k8s cluster (attempt 1) under the delivered
  v0.67.0 seam: step-1 postcheck graded `met=True` with R-1 receipt
  attribution, R-2 raw (pre-masking) evidence, and R-3 per-step scoping (the
  still-faulted step-2 target did not force met=False); R-4 settling was
  enabled (30 s, deployed + drive-mirrored) and armed but not needed; the
  chain staged step 2, which executed and completed the plan — no
  `chain_diverged`, exactly-once audit family per step. The offline-only
  proof gap at delivery is closed. Verification-only (SPEC-084 G-3 addendum;
  no product change): `docs/workspace/spec085-drive-b-live-redrive-plan.md`
  §12, operator guidance §16, evidence `.workspaces/spec085-*`.
- 2026-12-15: **delivered** as v0.67.0 — R-1..R-4 landed; root `make verify`
  exit 0 (2549 agent-platform + 797 crash campaign); 29-surface bump
  validated; 9 new offline proofs; livecheck --local 34 passed.
- 2026-12-14: **approved** — all four Open Questions resolved exactly as
  recommended; target v0.67.0 pinned (R4 bounded-action hardening slice).
  Implementation authorized to begin; commit/push, version bump, release, and
  deployment remain separate gates.
- 2026-12-11: created as `draft` from the SPEC-084 Drive B attempt-4/8
  fail-closed divergence finding; filed as a non-blocking product follow-up
  (operator decision), explicitly out of scope for v0.66.0.
