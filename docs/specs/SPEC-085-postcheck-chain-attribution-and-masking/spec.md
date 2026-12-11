# SPEC-085: Postcondition Verification — Step Attribution, Masking-Robust Grading, and Recovery Settling for Multi-Step Chains

## Status

- status: `draft`
- owner: chi
- created: 2026-12-11
- release slice: unassigned (follow-up finding; explicitly **not** part of v0.66.0)
- related ADRs: ADR-0011 (composition carries no authority), ADR-0017 (bounded
  read-only multi-agent orchestration)
- discovered by: SPEC-084 approve-and-execute live acceptance, Drive B
  ([[2]] two-step chain), attempts 4 and 8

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

## Open Questions

- Should attribution (R-1) be derived from the confirmed dispatch/receipt
  record, or should the executed step's effect be passed into the postcheck
  turn as governed context?
- For R-2, is the correct fix to grade on the structured tool-read result
  (pre-masking) or to exempt recovery-critical fields from the display mask's
  grading copy?
- Does R-4's settling window belong in the seam or as a controller-side
  re-check, and what ceiling is acceptable for live clusters?
- Which release slice owns this (R4 approval-gated bounded action hardening,
  or R5)?

## Changelog

- 2026-12-11: created as `draft` from the SPEC-084 Drive B attempt-4/8
  fail-closed divergence finding; filed as a non-blocking product follow-up
  (operator decision), explicitly out of scope for v0.66.0.
