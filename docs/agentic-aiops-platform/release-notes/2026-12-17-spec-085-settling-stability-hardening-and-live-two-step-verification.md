# v0.67.1 — Settling-window stability hardening + live two-step verification

**Release type:** PATCH — one targeted product hardening change plus the
verification records that motivated it. No contract, policy, wire, or portal
change; no delivered guard weakened.

## What shipped

### 1. Settling-window stability hardening (SPEC-085 R-4 follow-up)

The v0.67.0 L3 deep security review (run before the G-3 re-drive push,
2026-12-16) returned one medium finding against the delivered R-4 bounded
settling loop (`security-decision-weakening`, CWE-693): the loop re-samples a
probabilistic postcondition grade, so a single flipped `met=True` re-grade
inside the window could authorize the next mutating chain step.

The fix hardens the seam without weakening anything:

- **Stability confirmation:** the chain advances only after TWO consecutive
  `met=True` re-grades; a lone probabilistic flip never authorizes the
  advance.
- **Explicit attempt cap:** re-grades are bounded by
  `min(12, settle_seconds // 5)` independent of clock behaviour (the 60 s
  knob ceiling already implied 12; the cap is now explicit).
- **Durable settling trail:** the closed audit vocabulary's
  `post_execution_verification` detail gains `settle_attempts`,
  `settle_verdicts` (every intermediate verdict), and `settled`, so a
  late-stabilized grade is forever distinguishable from a first-pass grade.
- **Fail-closed preserved and strengthened:** on expiry without stable
  confirmation the seam reverts to the first-pass `met=False` grade and the
  controller diverges exactly as before. Default stays `0` (opt-in).

Offline proof: `test_settling_retries_until_confirmed` now pins the
two-consecutive-met requirement, and a new
`test_settling_single_flip_fails_closed` proves a lone flip never advances
the chain (114 file proofs + livecheck `--local` 34 green; root
`make verify` green end-to-end).

### 2. Live two-step verification record (SPEC-084 G-3 re-drive addendum)

The Drive B [[2]] two-step recovery happy path **PASSED on the real dev-k8s
cluster, attempt 1** (2026-12-16), under the delivered v0.67.0 seam with
`AGENT_POSTCHECK_SETTLE_SECONDS=30` deployed and drive-mirrored:

- Freeform proposal matched the ratified worst-first order exactly (zero
  retries); §16 standing conditional accept applied on exact conformance.
- Step 1: distinct-human approve → ONE signed dispatch → real recovery →
  postcheck `met=True` (R-1 receipt attribution + R-2 raw evidence + R-3
  per-step scoping; R-4 armed but not needed — first-pass grade already met).
- Step 2 staged → approved → ONE signed dispatch → recovery → plan
  completed. No `chain_diverged`, no step-2 verdict row (the delivered
  final-step contract).
- Exactly-once audit family per step (distinct execution_ids, dual-emitter
  rows, zero extra dispatches); always-restore cleanup verified (workload
  clean, settle knob reverted, forwards terminated).

Records: `docs/workspace/spec085-drive-b-live-redrive-plan.md` (§12 outcome),
operator guidance §16, SPEC-084 spec/tasks changelog addendum, SPEC-085 spec
changelog live-proof note; evidence under `.workspaces/spec085-*`.

## Verification

- Root `make verify`: exit 0 (agent-platform 2550 passed incl. the new
  settling proofs; SPEC-063 campaign 797 passed).
- `make validate-version`: 29-surface lockstep at 0.67.1.
- Installed offline livecheck `--local`: 34 passed.
- No live/billable drive is part of this release; the live proof above ran
  on v0.67.0 before this hardening landed (settling never fired on it).
