# Postcondition Chain Attribution and Masking-Robust Grading (v0.67.0)

Date: 2026-12-15

A usability-hardening release delivering **SPEC-085 postcondition verification
— step attribution, masking-robust grading, and recovery settling** for
multi-step chains. This is the product follow-up to the SPEC-084 Drive B
finding: the delivered SPEC-081/082 postcheck seam reliably failed closed
after step 1 of a two-fault recovery chain because (1) the read-only
re-diagnosis could not attribute the executed mutation, (2) SPEC-083 masking
redacted the recovery evidence the grader needed, and (3) the residual second
fault (step 2's target, by design) made a whole-workload view conclude the
fault was not cleared. All three causes are inherent to the delivered design;
fixing any one alone would not let the chain advance.

## What changed

- **R-1 step-scoped receipt attribution.** The confirmed execution receipt
  (tool_name, execution_id, status, completed_at) is loaded from
  `EXECUTION_RECORD_STORE` and injected into the postcondition grading prompt
  as a structural causation block — platform-proven, not model-inferred. The
  model grades only the state half ("is the replacement Ready with sustained
  low restartCount?") and is no longer asked to prove causation it cannot
  observe. If no receipt is found the block is omitted and grading proceeds
  as before (fail-closed on uncertainty).

- **R-2 masking-robust grading.** `BlockingReply` gains an additive
  `raw_content: str | None` field; `reply_text(preserve_raw=True)` stores the
  pre-redaction text while the masked `content` field stays identical.
  `_synthesize` returns `(content, raw_content)`; `DiagnosisResult` gains
  `raw_diagnosis`. The grading path prefers the raw evidence; human-facing
  display/durable masking is **never weakened** (SPEC-083 redaction unchanged
  for cards, audit, transcripts).

- **R-3 per-step chain scoping.** `chain_position=(k, step_count)` is passed
  to the grading prompt. For non-final steps the prompt instructs: "Evaluate
  ONLY this step's own declared post-condition; a residual fault that is a
  later step's target does NOT by itself make this step's post-condition
  unmet." For the final step: all faults addressed. When `None` (single-step
  or unregistered): no scoping clause, behavior identical to v0.66.0.

- **R-4 bounded recovery settling window.** New `RuntimeSettings` field
  `postcheck_settle_seconds` (env `AGENT_POSTCHECK_SETTLE_SECONDS`, default
  **0** = off, ceiling **60 s**, startup-validated). When enabled and the
  initial grade returns `met=False`, the seam re-probes at 5 s intervals
  (read-only, same receipt/chain context) until confirmed or the deadline
  expires. On expiry: fail closed exactly as before. The controller's
  `chain_diverged` safety property is unchanged.

## What did NOT change

- No new mutating authority; the postcheck seam remains read-only.
- No change to SPEC-083 display/durable masking for humans.
- No change to the SPEC-084 acceptance controller's `chain_diverged` refusal.
- No contract, policy, wire-protocol, portal, or ADR change.
- Default behavior (settle=0) is byte-identical to v0.66.0.

## Files touched

| File | Change |
|------|--------|
| `products/agent-platform/src/agent_service/runtime_kernel.py` | `BlockingReply.raw_content` field |
| `products/agent-platform/src/agent_service/services/kernel_streaming.py` | `reply_text(preserve_raw=)` |
| `products/agent-platform/src/agent_service/runtime_settings.py` | `postcheck_settle_seconds` + env + validation |
| `products/agent-platform/src/agent_service/services/orchestration.py` | R-1..R-4 core implementation |
| `products/agent-platform/tests/test_conversational_remediation.py` | 9 new offline proofs |
| `docs/guides/configuration-reference.md` | `AGENT_POSTCHECK_SETTLE_SECONDS` row |
| `docs/specs/SPEC-082-*/spec.md` | Superseding note |
| `docs/specs/SPEC-085-*/spec.md` | Status → delivered |
| `docs/specs/SPEC-085-*/plan.md` | Implementation plan (new) |
| `docs/specs/SPEC-085-*/tasks.md` | Task tracking (new) |
| `docs/workspace/spec084-recoverable-fault-operator-guidance.md` | §15 resolution |

## Verification

- Root `make verify` exit 0: 8 products green (2549+150+94+63+138+564+296+1087),
  portal 622/622 (44 files), 7 overlays rendered, docs-check PASS, policy
  25 rules + 169+42 scenarios, version 0.67.0 lockstep OK, secret vocabulary
  OK, password policy OK, audit-contract + custody + multiproc + edge proofs
  passed, SPEC-063 crash campaign 797 passed exit 0.
- `execute-remediation-livecheck.sh --local`: 34 passed.
- 29-surface version bump validated (`make validate-version`).

## Operator action

For future two-step live drives, set `AGENT_POSTCHECK_SETTLE_SECONDS=30` (or
up to 60) in the agent-service environment to allow replacement-pod
convergence. The default-off setting preserves exact v0.66.0 behavior.
