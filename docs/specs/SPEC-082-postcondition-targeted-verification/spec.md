# SPEC-082: Postcondition-Targeted Step Verification

Status:        delivered
Owner:         chi
Created:       2026-12-06
Approved:      2026-12-06
Delivered:     2026-12-06 as v0.64.0 (tag on the gate-validated `aa0aca0e`)
Release slice: v0.64.0 (next minor after v0.63.0; pinned at approval)
Depends on:    SPEC-081 (multi-step remediation plans; the R-2 verification seam),
               ADR-0011 (composition carries no authority),
               ADR-0017 (bounded read-only multi-agent orchestration)

> **Delivered 2026-12-06 as v0.64.0.** The delivery gate closed: root `make
> verify` green, the L3 deep security review clean (0 findings), and the
> real-cluster live acceptance **PASSED** — the read-only pre-flight (401/401)
> plus the gated billable one-turn park-and-deny, run with the free-form knob
> **off** (`AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED=false`, the shipped default)
> so the turn is deterministic on the **tier-3 declared-step** path exactly as at
> v0.63.0 (`PARK_PROOF` `mutation_calls=1`; approver 403 naming `remediate:stage`;
> diagnosis-only 4xx; `chat_completed` audited; **zero** execution across the
> session family; `CLEANUP_PROOF disposed_without_approval=true deleted=true`).
> Tagged on the gate-validated artifact `aa0aca0e`; a same-day delivery follow-up
> carries the Option-C log-rendering fix and the record corrections.
>
> **R-5 accuracy note.** The Summary below describes R-5 as making the live-check
> "demonstrate a clean tier-2 park," and **R-5 acceptance criterion 2** (below)
> required the `DRIVE_TURN=1` leg to run *with freeform enabled* and validate a
> *tier-2* plan (HTTP 200 park). That criterion was **not met** and is corrected
> here: the free-form elicitation turn is read-only by construction, so the tier-2
> path can still compose a non-admitted read step and fail closed
> (`tool_not_admitted`, a bounded 422) — expected SPEC-081 R-1 behavior, out of
> R-2 scope and not achievable by a prompt reword alone. R-5's reword is a
> best-effort prompt tightening; criteria 1 (reword) and 3 (never executes a real
> mutation) are met, and the acceptance leg validates the tier-3 declared-step path
> (free-form off), as at v0.63.0.
>
> **Superseding note (SPEC-085, v0.67.0).** The grading-input path delivered
> here is hardened by SPEC-085 (step-scoped receipt attribution, masking-robust
> raw-evidence grading, per-step chain scoping, and a bounded default-off
> recovery settling window). The probe seam, read-only authority, and
> fail-closed semantics delivered by SPEC-082 are unchanged; SPEC-085 affects
> only what the grader receives and how it scopes its verdict in multi-step
> chains. See `docs/specs/SPEC-085-postcheck-chain-attribution-and-masking/`.

## Summary

SPEC-081 established multi-step remediation plans and, at R-2, a between-step
verification seam: after a step's approved execution, `run_bounded_diagnosis`
re-runs the profile's diagnosis and `verify_step_postcondition` grades the step's
declared postcondition against that fresh text, staging step k+1 only on
`met=True` and failing closed otherwise. That seam is correct but grades against
the GENERIC profile diagnosis, so a postcondition the profile does not happen to
surface can fail closed spuriously. This spec makes the seam postcondition-
targeted by adding a bounded, read-only, postcondition-scoped probe whose evidence
is graded alongside the generic re-diagnosis. It keeps plans mutating-only (no
read steps), shares the existing orchestration step budget (no new step-count
knob), logs the R-1 free-form refusal code for operations, and — as a bundled
acceptance-vehicle correction — fixes the conversational-remediation live-check
prompt so it demonstrates a clean tier-2 park instead of a `tool_not_admitted`
refusal.

## Motivation

Three operator-ratified points frame the probe work:

1. **Plans stay mutating-only.** The plan phase is for actions that fix the
   diagnosed problem. Reads belong to diagnosis and to post-action verification,
   not to the human-approved plan. Keeping reads out of plans preserves SPEC-081's
   clean HITL unit ("one confirmation card = one mutation") and its non-self-
   certification posture (the agent never verifies with the same call it mutated
   with). This spec adds no read steps to plans.

2. **Verification already exists as the R-2 seam.** Between plan steps,
   `run_bounded_diagnosis` + `verify_step_postcondition` re-inspect and grade the
   last executed step's postcondition before staging the next step. This is the
   "re-run diagnosis for inspection" model, and it is the right home for read
   inspection.

3. **The gap is that verification is not postcondition-targeted.** The seam grades
   the postcondition against the generic profile re-diagnosis. When the profile's
   diagnosis does not surface the specific condition the step declared (e.g.
   "new ReplicaSet pod Running"), the verdict fails closed even though the action
   succeeded. Investing in a targeted probe makes the seam grade against evidence
   that actually addresses the postcondition.

A separate, related defect surfaced while validating v0.63.0: the
`conversational-remediation-livecheck` stageable prompt embeds an "inspect first /
report pod health" preamble that leads the model to compose a leading read step,
which the R-1 guardrail correctly rejects (`tool_not_admitted`), so the live-check
could not demonstrate a clean tier-2 park. Because this spec already touches the
remediation-plan seam and its acceptance live-check, the operator folded the
prompt correction into scope (R-5).

## Requirements

### R-1: Bounded read-only postcondition-scoped probe

**User story:** As an operator approving a multi-step remediation plan, I want the
between-step verification to gather evidence aimed at the executed step's declared
postcondition, so a successful action is not failed closed merely because the
generic profile re-diagnosis does not surface that specific condition.

#### Acceptance criteria

1. WHEN a plan step's approved execution completes and the chain resumes THEN the
   seam runs a single additional read-only probe turn whose prompt is scoped to
   the executed step's `action` + `postcondition` (plus the goal), distinct from
   the generic `run_bounded_diagnosis` re-run.
2. The probe MUST ride `agent_role_scope(AgentRole.DIAGNOSTICIAN)` and
   `reply_text(read_only=True)`, carry the same delegated bearer token
   (identity-locator unchanged), and dispatch no tool.
3. WHEN the probe returns THEN its evidence text is appended to the diagnosis text
   and `verify_step_postcondition` grades the postcondition over the combined
   evidence (generic re-diagnosis + targeted probe).
4. WHEN the probe errors, times out, or returns empty THEN the seam falls back to
   grading the generic re-diagnosis alone (current v0.63.0 behavior) and records
   the probe as unavailable; a probe failure never widens authority.
5. WHEN the probe contradicts the generic re-diagnosis THEN the verdict fails
   closed (strict `met=False`), consistent with the R-2 fail-closed posture.

### R-2: Plan contract and HITL ceiling unchanged

**User story:** As a reviewer, I want the mutating-only plan contract preserved so
this work adds no new write surface.

#### Acceptance criteria

1. `synthesize_remediation_plan` still admits only mutating tools
   (`risk_level != read`); the R-1 free-form guardrail and its stable refusal codes
   are unchanged.
2. No read step is ever added to a `RemediationPlan`; `plan_revision`, the
   confirmation-card frame, and the `RemediationStep`/`RemediationPlan` schemas are
   byte-identical.
3. Every plan step still requires its own human confirmation; "one card = one
   mutation" is preserved.

### R-3: Probe shares the orchestration budget and fails closed

**User story:** As an operator, I want the probe bounded by the existing
orchestration budget so it cannot expand the read fan-out without limit.

#### Acceptance criteria

1. The probe turn is drawn from the shared `AGENT_ORCHESTRATION_MAX_STEPS` budget;
   no new step-count knob is introduced.
2. WHEN the budget is exhausted THEN the probe is skipped and the seam grades the
   generic re-diagnosis alone (fail-closed verdict preserved).
3. The probe adds at most one read-only billable turn per executed plan step, and
   only on the resume/chain path (never during plan synthesis or the initial
   diagnosis).

### R-4: Verification observability

**User story:** As an operator, I want to see what the seam verified and why a
chain advanced or halted, and I want free-form plan refusals diagnosable without a
billable re-run.

#### Acceptance criteria

1. The existing `post_execution_verification` audit phase (already in the closed
   `event_type` enum) records the verdict, `met`, `evidence`, and whether the
   targeted probe contributed.
2. (Bundled Option-C) WHEN the R-1 free-form guardrail refuses a plan
   (`FreeFormStepRejected`) THEN the agent-service logs the stable refusal `code`
   server-side at WARNING, so a refusal (e.g. the `tool_not_admitted` observed in
   the v0.63.0 live-checks) is diagnosable without re-spending a billable call.
3. No new audit `event_type` value is introduced (the closed enum is respected).

### R-5: Live-check stageable prompt requests only admitted mutating action

**User story:** As an operator running the release acceptance live-check, I want
`conversational-remediation-livecheck` to demonstrate a clean tier-2 park so the
free-form guardrail's happy path is exercised rather than a `tool_not_admitted`
refusal.

#### Acceptance criteria

1. The `STAGEABLE_MESSAGE` asks only for admitted mutating action (a single
   `k8s.delete_pod` of the degraded sample-app pod) and drops the "inspect first /
   report pod health" preamble that led the model to compose a non-admitted read
   step (observed as three `HTTP 422 ... tool_not_admitted` live-check refusals at
   v0.63.0).
2. **(NOT met — see the R-5 accuracy note above.)** WHEN the `DRIVE_TURN=1` leg
   runs against a healthy cluster with freeform enabled THEN the tier-2 plan
   validates, a confirmation card parks (HTTP 200), and the script denies it (no
   dispatch, safe cleanup) exactly as before. _Not achievable within R-2 scope: the
   read-only free-form elicitation can still compose a non-admitted read step that
   the mutating-only admission refuses whole-plan (`tool_not_admitted`, a bounded
   422). The delivery gate closed on the tier-3 declared-step path with freeform
   off, as at v0.63.0._
3. The live-check still never approves/executes a real mutation, so it does not
   itself exercise the R-1 probe (proven by unit tests); R-5 only restores the
   park-and-deny demonstration.

## Non-Goals

- Adding read/inspection steps to remediation plans (plans stay mutating-only).
- Variant B: a runbook-declared `verify_with` read tool on `RemediationStep`
  (deferred; needs a schema change and authoring guidance).
- Collapsing or replacing the generic `run_bounded_diagnosis` re-run (kept; the
  probe is additive per OQ-1).
- Any change to the plan schema `plan_revision`, the confirmation-card frame, or
  the `RemediationStep`/`RemediationPlan` contract.

## Impact

- Specs: `docs/specs/SPEC-082-postcondition-targeted-verification/` (this spec).
- Code: `products/agent-platform/src/agent_service/services/orchestration.py`
  (`_chain_next_plan_step`, `verify_step_postcondition`, `_postcondition_prompt`,
  plus a new `observe_step_postcondition` + `_postcondition_probe_prompt`);
  `products/agent-platform/src/agent_service/api/v2/routes.py` (refusal-code log
  only); agent-platform settings (probe flag + budget reuse).
- Live-check: `shared/platform-ops/e2e/conversational-remediation-livecheck.sh`
  (R-5: `STAGEABLE_MESSAGE`).
- Tests: `products/agent-platform/tests/test_conversational_remediation.py`
  (probe seam, fallback, contradiction, budget, observability).
- Docs: `docs/specs/README.md` (index row), delivery-roadmap (post-delivery).
- Contract: no change to plan/card/audit schemas; `post_execution_verification`
  phase already exists in the closed enum.
- Dependencies: none new.
- Migration: none (additive; flag-gated per OQ-3).

## Open Questions (all resolved at approval — 2026-12-06)

All four were ratified by the operator on 2026-12-06 and folded into the
requirements above; status is `approved` and the release slice is pinned.

- OQ-1: Should the targeted probe be additive to `run_bounded_diagnosis` or replace
  it? **Resolved:** Additive — keep `run_bounded_diagnosis`, add the bounded
  postcondition-scoped probe, and grade over both (safer, preserves the
  holistic-diagnosis signal).
- OQ-2: Target release slice? **Resolved:** v0.64.0 (next minor after v0.63.0).
- OQ-3: Should the probe be flag-gated for staged rollout? **Resolved:** Yes —
  `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED`, default-on in dev-k8s; off falls
  back to the v0.63.0 generic-only verdict.
- OQ-4: On probe-vs-diagnosis contradiction, fail closed (strict) or prefer the
  targeted probe? **Resolved:** Strict — any contradiction fails closed, aligning
  with the R-2 fail-closed posture.

## Changelog

- 2026-12-06: Approved. All four Open Questions resolved (additive probe; target
  v0.64.0; flag-gated via `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED` default-on
  in dev-k8s; strict fail-closed on contradiction). R-5 added, folding the
  conversational-remediation live-check stageable-prompt fix into scope. Status
  `draft → approved`; release slice pinned to v0.64.0. Implementation authorized to
  begin; commit/push/deploy/version-bump remain separate gates.
- 2026-12-06: Created as a `draft`. Follow-up to SPEC-081 (frozen at v0.63.0).
  Captures the operator-ratified direction: keep remediation plans mutating-only
  and make the existing R-2 `run_bounded_diagnosis` + `verify_step_postcondition`
  seam postcondition-targeted via a bounded read-only probe. Bundles the Option-C
  refusal-code logging. Four Open Questions raised; not yet approved.
