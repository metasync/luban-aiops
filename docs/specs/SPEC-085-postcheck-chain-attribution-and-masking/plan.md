# SPEC-085 Implementation Plan

**Binding** — operator-approved 2026-12-14 ([spec](spec.md); all four Open
Questions ratified exactly as recommended). Target **v0.67.0** pinned (OQ-4);
no release/version, commit/push, or deployment authorization is granted by
this plan. Product-side grading-input hardening only: no authority widening,
no policy/contract/portal change, fail-closed semantics preserved.

## R-1: Step-scoped attribution from dispatch/receipt

- Load the confirmed execution receipt from `EXECUTION_RECORD_STORE` for the
  session, filtered by the executed step's `confirm_id`.
- Inject receipt facts (tool_name, execution_id, status, completed_at) into
  `_postcondition_prompt` as a **structural causation block** — platform-proven,
  not model-inferred. The model grades only the state half of the postcondition.
- If no receipt is found (load failure, no record), the block is omitted and
  grading proceeds as today (fail-closed on uncertainty).
- Files: `orchestration.py` (`_chain_next_plan_step` receipt loading,
  `_postcondition_prompt` / `verify_step_postcondition` new kwargs).

## R-2: Masking-robust grading on pre-masking evidence

- Add `raw_content: str | None` to `BlockingReply` (additive field; two-value
  `__iter__` contract unchanged; `None` by default — no memory cost on the
  common path).
- Add `preserve_raw: bool = False` parameter to `reply_text` in
  `kernel_streaming.py`; when `True`, store the pre-redaction text in
  `raw_content` while the masked `content` field stays identical.
- Thread `preserve_raw=True` through `_synthesize` → `run_bounded_diagnosis`
  → `DiagnosisResult.raw_diagnosis`; the grading path uses the raw diagnosis
  (falling back to the masked copy when raw is absent).
- `observe_step_postcondition` also requests `preserve_raw=True` and prefers
  the raw evidence for the probe text appended to the grading prompt.
- Human-facing display/durable masking is **never weakened** — only the
  internal grading input path taps the pre-redaction value.
- Files: `runtime_kernel.py`, `kernel_streaming.py`, `orchestration.py`.

## R-3: Per-step chain scoping in the grading prompt

- Pass `chain_position: tuple[int, int] | None` (step k of n) into
  `_postcondition_prompt` / `verify_step_postcondition`.
- For non-final steps: inject a scoping clause instructing the grader to
  evaluate ONLY this step's declared postcondition; residual faults that are
  later steps' targets do not by themselves make this step unmet.
- For the final step: note that all steps have been addressed.
- When `chain_position` is `None` (single-step or unregistered path): no
  scoping clause — behavior identical to the delivered seam.
- Files: `orchestration.py` (prompt builder + `_chain_next_plan_step` caller).

## R-4: Bounded recovery settling window (default-off)

- New `RuntimeSettings.postcheck_settle_seconds: int = 0`, env knob
  `AGENT_POSTCHECK_SETTLE_SECONDS`, validated `0 <= x <= 60` at startup.
- Inside `_chain_next_plan_step`: after the initial grade returns `met=False`
  and `settle_seconds > 0`, enter a bounded loop:
  - Sleep 5 s (read-only interval), re-probe via `observe_step_postcondition`,
    re-grade via `verify_step_postcondition` (same receipt + chain context).
  - Break on `met=True`; on deadline expiry log and fail closed exactly as
    today (`met=False` → divergence / re-plan).
- Default-off preserves current semantics byte-for-byte; the controller's
  `chain_diverged` safety property is unchanged.
- Files: `runtime_settings.py`, `orchestration.py`.

## Offline proofs

- 9 new test methods in `test_conversational_remediation.py`:
  - `TestSpec085PostconditionPrompt` (5): receipt causation block present/absent,
    non-final scoping, final note, no chain position.
  - `TestSpec085MaskingRobustGrading` (2): observe returns raw content;
    `run_bounded_diagnosis(preserve_raw=True)` yields raw for grading.
  - `TestSpec085SettlingWindow` (2): settling retries until confirmed;
    settling disabled by default (single postcheck, fail-closed).
- Full agent-platform suite green (2549 passed + 32 subtests).
- `execute-remediation-livecheck.sh --local` 34 passed.

## Records and gates

- Living state docs to reconcile on delivery: SPEC-082 spec.md (superseding
  note), recoverable-fault operator guidance, delivery-roadmap if sliced.
- Configuration reference: `AGENT_POSTCHECK_SETTLE_SECONDS` row added.
- Gate order: spec approval (done) → implementation + offline proofs (done) →
  root `make verify` → commit + L3 deep review → version bump v0.67.0 +
  CHANGELOG/release note → annotated tag → push → deploy → post-deploy verify.
  Each gate after implementation requires separate operator authorization.