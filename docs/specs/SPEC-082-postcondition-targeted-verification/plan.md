# SPEC-082 Implementation Plan — Postcondition-Targeted Step Verification

> APPROVED 2026-12-06 — binding. Implements SPEC-082 (target v0.64.0).
> Commit, push, deploy, and version-bump remain separate gates.
>
> **DELIVERY CORRECTION (2026-12-06, v0.64.0).** The R-5 references below to a
> "clean tier-2 park" / `DRIVE_TURN=1` park-and-deny demonstration (Sequencing step
> 3, Test strategy, and the R-5 section) were **not** achieved and are corrected in
> spec.md's R-5 accuracy note. The free-form elicitation turn is read-only by
> construction, so with freeform enabled the tier-2 plan can still compose a
> non-admitted read step and fail closed (`tool_not_admitted`, bounded 422 —
> expected SPEC-081 R-1 behavior). R-5's reword is best-effort prompt tightening;
> the gated billable leg closed on the **tier-3 declared-step** path with the
> free-form knob off (as at v0.63.0). R-5 acceptance criterion 2 (tier-2 validates
> with freeform enabled) is recorded as NOT met in tasks.md.

This plan makes the SPEC-081 R-2 between-step verification seam postcondition-
targeted (Variant A), keeps plans mutating-only, bundles the Option-C refusal-code
log (R-4), and fixes the conversational-remediation live-check prompt (R-5). It
touches agent-platform only; no schema, card-frame, or audit-enum change.

## Current seam (baseline, unchanged contract)

In `_chain_next_plan_step` (resume path, after `RequireExternalExecutionEvent`):

```
re_diagnosis = await run_bounded_diagnosis(kernel, profile=active.profile, goal=active.goal, ...)   # generic profile re-run
check = await verify_step_postcondition(kernel, diagnosis=re_diagnosis.diagnosis, step=executed_step, ...)  # grades TEXT
if not check.met:  # fail closed + re-plan clarification frame
else:              # stage step k+1 as a fresh park
```

`verify_step_postcondition` runs ONE read-only ORCHESTRATOR turn over
`{session_id}::orch::postcheck` with `response_schema=POSTCONDITION_SCHEMA`
(`{met: bool, evidence: str}`) and a strict `met=False` default.

## The gap

The verdict grades only `re_diagnosis.diagnosis` — the generic profile diagnosis.
A postcondition the profile does not surface (e.g. "new ReplicaSet pod Running")
fails closed even when the action succeeded.

## Design (Variant A — additive, per resolved OQ-1)

Insert a bounded, read-only, postcondition-scoped probe and grade the verdict over
`generic diagnosis + probe evidence`.

### New: `observe_step_postcondition(...)`

```python
async def observe_step_postcondition(
    *, kernel, session_id, goal, step, requester, bearer_token, x_request_id,
) -> str:
    """One bounded read-only DIAGNOSTICIAN turn scoped to `step.postcondition`.

    Returns probe evidence text ("" on any error/empty — fail-safe to the generic
    diagnosis). Never dispatches a tool; never widens authority.
    """
    prompt = _postcondition_probe_prompt(goal, step)
    with kernel.execution_context(
        agent_role_scope(AgentRole.DIAGNOSTICIAN),
        identity_locator(_verifier_identity(session_id, bearer_token)),
    ):
        result = await kernel.reply_text(
            user_id=requester["user_id"],
            session_id=f"{session_id}::orch::postcheck::probe",
            question=prompt,
            x_request_id=f"{x_request_id}::orch-postcheck-probe",
            read_only=True,
        )
    return result.answer_text if getattr(result, "answer_text", None) else ""
```

### New: `_postcondition_probe_prompt(goal, step)`

Mirrors `_diagnosis_prompt`'s shape but targets the declared postcondition:
- the goal;
- the executed step's `tool` + `arguments` (what was done);
- the step's `postcondition` (what to confirm);
- "Use only read-tier tools to gather the specific evidence that confirms or
  contradicts the postcondition. Report exactly what you observed; if you cannot
  observe it, say so plainly."

### Rewire `_chain_next_plan_step`

```python
re_diagnosis = await run_bounded_diagnosis(...)          # kept (generic)
probe_evidence = ""
if settings.agent_remediation_postcheck_probe_enabled:     # OQ-3 flag, default-on in dev-k8s
    try:
        probe_evidence = await observe_step_postcondition(
            kernel=kernel, session_id=session_id, goal=active.goal,
            step=executed_step, requester=requester,
            bearer_token=bearer_token, x_request_id=x_request_id,
        )
    except Exception:                                      # probe failure never widens authority
        logger.warning("postcondition probe unavailable", exc_info=True,
                       extra={"log_fields": {"session_id": session_id}})
combined = re_diagnosis.diagnosis
if probe_evidence:
    combined = f"{re_diagnosis.diagnosis}\n\nPostcondition probe evidence:\n{probe_evidence}"
check = await verify_step_postcondition(kernel, diagnosis=combined, step=executed_step, ...)
```

`verify_step_postcondition` / `_postcondition_prompt` keep their signature; the
prompt already says "using only the diagnosis text below", so the combined text
flows through unchanged. Grade strict: a probe that contradicts the generic
diagnosis yields `met=False` (OQ-4 resolved strict).

## Requirement → implementation map

### R-1 — Targeted probe
- Add `observe_step_postcondition` + `_postcondition_probe_prompt`.
- Wire into `_chain_next_plan_step` between `run_bounded_diagnosis` and
  `verify_step_postcondition`.
- Probe rides `DIAGNOSTICIAN` + `read_only=True` + same bearer token; no dispatch.
- Fallback: probe error/empty → grade generic diagnosis alone (v0.63.0 behavior).

### R-2 — Contract unchanged
- No edit to `synthesize_remediation_plan`, `_validate_freeform_step`,
  `_resolve_admitted_tools`, or the plan/card schemas.
- The probe lives entirely on the resume/chain path, after human approval.

### R-3 — Shared budget, fail closed
- The probe is one `kernel.reply_text` turn under the same
  `AGENT_ORCHESTRATION_MAX_STEPS` budget that `run_bounded_diagnosis` consumes; no
  new step-count knob.
- Budget-exhausted / probe-error → skip probe, grade generic diagnosis, strict
  `met=False` preserved.
- At most one extra read-only billable turn per executed step, resume path only.

### R-4 — Observability (incl. bundled Option-C)
- `post_execution_verification` audit phase already exists on the closed enum;
  ensure the emitter records `met`, `evidence`, and a `probe_contributed` bool.
- Option-C: in `routes.py`, where `FreeFormStepRejected` is caught (the
  `HTTPException(422, ...)` path), add a WARNING log carrying `exc.code` +
  `session_id` so a refusal is diagnosable without a billable re-run.
- Probe observability: structured log on probe start/result/fallback. _Delivered
  with the fields rendered in the log **message** (printf-style), not the sketched
  `extra={"log_fields": ...}` — the deployed `basicConfig` default formatter drops
  extras (see the delivery-correction note above)._

### R-5 — Live-check stageable prompt
- Reword `STAGEABLE_MESSAGE` in
  `shared/platform-ops/e2e/conversational-remediation-livecheck.sh` to request only
  the single admitted mutating action (`k8s.delete_pod` of the degraded sample-app
  pod), dropping the "inspect first / report pod health" preamble that induced a
  leading read step and the `tool_not_admitted` refusal.
- Keep the script's park-and-deny behavior and safe cleanup unchanged; the leg
  still never approves/executes a real mutation, so it does not exercise the R-1
  probe (unit tests do). R-5 only restores the clean tier-2 park demonstration.
- The R-4 server-side refusal log means any future refusal is diagnosable without
  another billable re-run.

## Sequencing

1. Stage A (R-1..R-3): `observe_step_postcondition`, `_postcondition_probe_prompt`,
   `_chain_next_plan_step` rewire, settings flag, unit tests (probe contributes;
   probe error → fallback; contradiction → fail closed; budget-exhausted → skip;
   no dispatch; identity-locator stable).
2. Stage B (R-4): audit `probe_contributed`; Option-C refusal-code WARNING log in
   `routes.py`; test the log fires with the stable code.
3. Stage C (R-5): reword `STAGEABLE_MESSAGE`; run the mocked live-check leg; the
   gated billable `DRIVE_TURN=1` park-and-deny demonstration runs only with
   explicit go-ahead.
4. Delivery gate: full `make verify`, then version-bump → commit → L3 scan offer →
   push → deploy → live-check (each a separate gate).

## Test strategy

- Unit (`test_conversational_remediation.py`, fake kernel, non-billable):
  - probe evidence is combined into the graded diagnosis;
  - probe error/empty → verdict grades generic diagnosis alone (no crash);
  - probe contradicts diagnosis → `met=False` (fail closed);
  - budget exhausted → probe skipped;
  - probe dispatches no tool and carries the stable identity locator;
  - flag off → seam behaves exactly as v0.63.0;
  - Option-C: `FreeFormStepRejected` logs `code` at WARNING.
- Regression: existing R-2 chain tests (stage k+1 on met, halt on not-met, deny
  aborts) must stay green.
- Live-check: `make conversational-remediation-livecheck` mocked legs green;
  `LIVE=1 DRIVE_TURN=1` park-and-deny leg (gated billable) confirms a clean tier-2
  park (HTTP 200, card parked, denied, no dispatch) after the R-5 prompt fix.

## Rollout / rollback

- Flag `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED` (OQ-3, default-on in dev-k8s);
  off → the seam falls back to the v0.63.0 generic-only verdict.
- Additive; no migration; rollback = disable the flag or revert the commit.
- Cost: +1 read-only billable turn per executed plan step (resume path only);
  bounded by the shared `AGENT_ORCHESTRATION_MAX_STEPS`.

## Changelog

- 2026-12-06: Approved (binding). Added Stage C / R-5 for the live-check
  stageable-prompt fix; recorded the resolved OQ-3 flag
  (`AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED`, default-on in dev-k8s) and OQ-4
  strict-contradiction posture. Target v0.64.0.
- 2026-12-06: Created as a `draft` alongside SPEC-082. Variant-A design
  (`observe_step_postcondition` + `_postcondition_probe_prompt`), per-requirement
  mapping, sequencing, test strategy, rollout. Not binding until approval.
