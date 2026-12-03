# SPEC-081 Tasks: Multi-Step Remediation Plans (N individually-gated proposals over the conversational remediation flow)

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement IDs.

> **Binding as of approval 2026-12-02.** Derived from [plan.md](plan.md); all six Open Questions were
> resolved by operator direction (see [spec.md](spec.md) **Resolved Open Questions**). Approval
> authorizes implementation to **begin** — **not** to merge, commit/push, deploy, or version-bump
> (each a separate gate). Target version **v0.63.0**, bumped only at the release gate. Task groups
> are ordered by the plan's dependency sequence (contract → synthesis → step loop → splitting →
> audit → portal → graduation → evidence).

## R-4: Additive plan-correlation contract increment (contract first)

- [x] Add additive optional `plan_id`, `step_index`, `step_count`, `plan_summary` to the live
  `confirmation_request` frame + bump the title **v14 → v15**; `additionalProperties: false` holds;
  no existing field changes (`shared/shared-contracts/schemas/agent-stream-event.schema.json`)
- [x] Add the same additive optional fields to the durable `confirmations[]` card (the
  `flow_summary`/`approval_kind` precedent)
  (`shared/shared-contracts/schemas/agent-session.schema.json`)
- [x] Mirror the additive fields in the agent-platform pydantic models (closed `Literal` discipline
  where an enum applies) (`products/agent-platform/src/agent_service/schemas/v2.py`)
- [x] Mirror the platform-gateway passthrough model (`products/platform-gateway/src/platform_gateway/`)
- [x] Byte-freeze guard asserts `execution-request.schema.json` is **unchanged**; a contract-parity
  test binds the gateway model to the v15 schema; no `agent_role` on any wire field (the packaged
  contract-parity suite)
- [x] Contract-parity test pins the additive plan fields as **optional** — a v0.62.x-shaped
  card/frame still validates (`products/agent-platform/tests/`)

## R-1: Plan state + synthesis (guarded free-form for stageable profiles, declared single-step fallback)

- [x] Add the kernel-side `RemediationPlan` / step models (**internal**, not wire frames) and a plan
  state holder beside the SPEC-080 `park_kind` slot
  (`products/agent-platform/src/agent_service/services/orchestration.py`,
  `products/agent-platform/src/agent_service/services/hitl_confirmations.py`)
- [x] Implement the **source hierarchy** (grounding correction 2026-12-03): admit agent-composed
  free-form steps for a **stageable** profile — they **supersede** the single declared step; fall
  back to the single runbook-declared step (tier 3) when no free-form plan composes; a
  diagnosis-only profile (`remediation_shape is None`) fails closed and never gains a mutating step
  (`services/orchestration.py`)
- [x] Enforce the **free-form guardrail package**: each free-form step is a single policy-admitted
  tool call with a bounded argument schema (no scripts / opaque-expression actions), carries a
  declared expected post-condition, and composes only on a **complete (non-degraded)** SPEC-076
  diagnosis — fail closed otherwise with **zero** parks (`services/orchestration.py`)
- [ ] Add `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` (default **off**) and
  `AGENT_REMEDIATION_PLAN_MAX_STEPS` (default **3**, cap **5**) to runtime settings + the SPEC-072
  `runtime:flags` inventory; the dev overlay opts free-form in
  (`products/agent-platform/src/agent_service/` config/settings, `shared/platform-ops/gitops/dev-k8s/`)
- [ ] Present the composed plan in an **advisory** SPEC-080 clarification (revise / reorder / abort)
  before step 1 parks; park **only** step 1 (`services/kernel_confirmations.py`)
- [x] Unit: exactly one card parks (step 1) with plan context; the rest stay kernel-side; free-form
  fail-closed cases (non-admitted tool / missing post-condition / degraded diagnosis); free-form
  supersedes the declared step for a stageable profile; knob-off ⇒ declared single-step fallback
  only (never multi-step); diagnosis-only ⇒ nothing composes; a non-remediation turn + a
  single-proposal turn are byte-identical to v0.62.x
  (`products/agent-platform/tests/test_remediation_plan.py`)

## R-2 / R-3 / R-5 / R-6: The just-in-time step loop

- [x] Stage step k+1 **only** after step k's approved execution completes **and** a fresh
  `run_bounded_diagnosis(...)` against the post-execution state confirms step k's declared
  post-condition (`services/orchestration.py`)
- [x] On divergence: fail closed (nothing further stages) and open a **re-plan clarification** with
  the divergence evidence; an accepted revision yields a **new** stage/plan id with fresh gates —
  never edit a parked/approved step in place (single-use claim fences intact)
  (`services/orchestration.py`, `services/kernel_confirmations.py`, `api/v2/routes.py` — the
  clarification **answer endpoint** via a dedicated `_replan_events` branch, not `_resume_clarification`;
  deterministic platform-owned card, live-only — durable re-plan persistence rides the abort/expiry task)
- [ ] Each step rides the existing SPEC-020/030/031 park + SPEC-037/038/063 signed single-dispatch
  worker **individually**; no composite/batch approval, no auto multi-dispatch, no cross-step
  transaction (reuse — no new mutation-path code; add a guard test)
- [x] Re-run the in-process SPEC-074 `agent_roles_any` check **and** the unchanged gateway
  `remediate:stage` evaluation **per step** on the step's own tool name (role off the wire)
  (`services/orchestration.py`, `services/agent_role.py`) — **landed (Stage 3e):** mechanism reused
  verbatim (both the step-1 composition seam and the step-k+1 chain seam stage through
  `stage_remediation`, which fires the axis before any park); `TestPerStepRoleAxisOnPlanPath` proves the
  role-axis evaluation count equals the staged-step count, each step stages its own tool name, the role
  stays off the wire per step, and a step-2 axis denial fails closed with step 1 unaffected;
  `validate-policy` + `validate-policy-scenarios` green (bundle byte-unchanged)
- [x] Abort/expiry: card dismiss, explicit chat abort, and delivered TTL expiry each clear plan
  state and emit no further staging; audit rides **existing** event types; a later remediation turn
  starts a fresh plan id (`services/hitl_confirmations.py`, `api/v2/routes.py`) — **landed (Stage 3f)**
  under a ratified **reuse-only mapping** (the named affordances are not distinct surfaces): card-dismiss
  = Deny (already clears in `chain_next_plan_step`, `services/orchestration.py`); TTL-expiry =
  `expire_confirmation`'s `finally` now calls `PLAN_REGISTRY.clear` (`services/kernel_confirmations.py`,
  the single choke point for all three expiry callers); chat-abort = `delete_session_route` defensive
  clear after `forget_session` (`api/v2/routes.py`). No new endpoint/decision/schema; the closed 23-value
  `event_type` enum is unchanged (`test_audit_event_type_enum_is_unchanged_at_23` green)
- [x] Persist durable plan state across re-login (`services/confirmation_records.py`) — **landed
  (Stage 3f)** as a ratified **trail-only, fail-safe cursor**: no new table; durability rides the
  **existing** R-4 correlation columns (`plan_id`/`step_index`/`step_count`/`plan_summary`), so the parked
  step's record survives re-login resolved to `denied`/`expired` with its plan correlation intact while
  the live `ActivePlan` cursor stays in-memory (a restart drops it; no step auto-dispatches without its
  own distinct-human gate)
- [x] Unit/scenario: two-step plan re-diagnoses after a mocked step-1 receipt and stages step 2 as a
  **new** confirmation id; poisoned post-condition parks nothing until a re-plan is accepted, then
  stages under a **new** plan id with the old slot untouched; no two step cards park simultaneously;
  step-2 role denial fails closed at step 2 only; abort after step 1 leaves the receipt durable and
  `execution_requested` count == 1 (`products/agent-platform/tests/`) — the first four clauses landed in
  Stages 3d/3d-follow-on/3e; the **abort-side guard** landed (Stage 3f) end to end at the real
  signed-dispatch seam (`test_abort_after_step_one_keeps_one_execution_requested_and_durable_receipt`),
  plus expiry-clears-cursor (+ interrupt-failure), session-delete-clears-cursor, and fresh-plan-id-on-
  later-turn tests

## R-9: Over-cap stage splitting with cumulative-context review

- [ ] Add `AGENT_REMEDIATION_PLAN_MAX_STEPS` startup guard rejecting a cap-violating value (the
  SPEC-064 guard precedent) (`products/agent-platform/src/agent_service/` config/settings)
- [ ] On over-cap synthesis, open a **stage-splitting clarification**: operator reviews stage 1
  (≤ cap) while the remainder is narrated; each stage boundary is a forced re-plan against a fresh
  diagnosis with a new stage id; **no hard stage cap** in v1 (`services/orchestration.py`)
- [ ] Every stage review payload carries the **cumulative executed-step summary**; the stage count
  rides in audit detail (R-7) (`services/orchestration.py`)
- [ ] Unit/scenario: a seven-step synthesis with the knob at 3 splits into stage 1 of 3 via a
  clarification whose payload includes the cumulative summary + narrated remainder; completing stage
  1 re-plans stage 2 with a new stage id; aborting at a boundary ends the plan (R-6); a payload
  without the cumulative summary fails the test (`products/agent-platform/tests/`)

## R-7: Audit reconstructability of the plan chain

- [ ] Carry the additive plan correlation (`plan_id` + step index) in the **existing** detail
  payloads of every step's fan-out / staging / approval / execution events, plus the SPEC-075
  `agent_role` dimension; **no new event type** on this path
  (`products/agent-platform/src/agent_service/services/audit_emitter.py`)
- [ ] Unit: an audit-reconstruction test assembles the ordered step chain from the durable trail by
  `plan_id`; the six-emitter parity family + contract-parity tests stay green; no new `event_type`
  appears (`products/agent-platform/tests/`, the emitter-parity suite)

## R-8: Portal surfacing — step context on the existing card (no new view)

- [ ] Render the additive plan context as a bounded "Step i of N — <plan_summary>" line above the
  existing card body in the approval inbox
  (`products/operator-portal/web-ui/app/src/views/control/ApprovalsView.tsx`)
- [ ] Render the same step line on the inline chat confirmation card
  (`products/operator-portal/web-ui/app/src/chat/ChatView.tsx`)
- [ ] Carry the additive confirmation fields through the SSE/session adapters
  (`products/operator-portal/web-ui/app/src/stream/`)
- [ ] Portal Vitest: a plan-step card shows the step line + summary; a field-less card is
  DOM-identical to v0.62.x; the `policy:read`-free inbox path + role gates unchanged
  (`products/operator-portal/web-ui/app/src/views/control/__tests__/`,
  `products/operator-portal/web-ui/app/src/chat/__tests__/`)

## R-10: Plan-anchored skill-draft graduation (free-form today, declared tomorrow)

- [ ] Assemble the serialized plan (ordered steps with tool names, bounded arguments, declared
  post-conditions, per-step outcomes) as the draft input, re-anchoring the SPEC-045 incident-anchored
  pattern on the plan (`services/orchestration.py` or the SPEC-045 skill-draft service)
- [ ] Add the "Save as skill draft" entry on a completed/aborted plan, exposed to the **session owner
  only**; reuse the delivered preview verbatim (rendered/raw toggle + Download .md / Discard)
  (`products/operator-portal/web-ui/app/src/chat/ChatView.tsx`,
  `products/operator-portal/web-ui/app/src/chat/SkillDraftPreview.tsx`)
- [ ] Add **one** new policy action `remediation:skill_draft`, dual-gated with the session-owner
  posture (SPEC-045 precedent)
  (`shared/shared-contracts/schemas/policy-rule.schema.json`,
  `shared/shared-contracts/policies/policy-default.yaml`, `policy-scenarios.yaml`)
- [ ] Add **one additive** audit `event_type` value `remediation_skill_draft_generated`; update the
  emitter family + the closed-enum drift guard in lockstep
  (`shared/shared-contracts/schemas/audit-event.schema.json`,
  `products/agent-platform/src/agent_service/services/audit_emitter.py`,
  `products/execution-runtime/src/execution_runtime/services/audit_emitter.py`,
  `products/audit-service/src/audit_service/schemas/audit.py`)
- [ ] Extend `skill.schema.json` additively only if the serialized plan needs a declared-steps field
  (`shared/shared-contracts/schemas/skill.schema.json`)
- [ ] Scenario + rendered-DOM: a completed two-step plan exposes "Save as skill draft" to the owner
  only; preview shows the ordered steps with post-conditions + outcomes; Discard leaves no artifact;
  publish yields a skill whose declared steps reproduce the plan's tool sequence; a non-owner gets
  the audited structural denial (403); `validate-policy` green with the new action in the bundle
  vocabulary; the additive event value passes the emitter-parity + contract-parity suites
  (`products/agent-platform/tests/`, portal Vitest)

## R-11: Evidence — four-point gate + gated live-check + docs

- [ ] Add the R-1…R-10 scenario tests (incl. the free-form guardrail fail-closed cases and the
  skill-draft graduation flow) (`products/agent-platform/tests/`)
- [ ] Extend the gated live-check to drive one authorized two-step plan asserting park → **zero**
  dispatch → re-diagnose → park → **zero** dispatch → **no** auto-approval on either gate; keep the
  mocked-I/O leg collected by `make test`
  (`shared/platform-ops/e2e/conversational-remediation-livecheck.sh` + its mocked leg)
- [ ] Record the SPEC-018 four-point-gate mapping for the plan path in this file's evidence at
  delivery (deny-by-default + audit; delegated-token identity per step; human-approved ceiling per
  step; no agentscope types on the wire)
- [ ] Reconcile living docs: `authorization-matrix.md` (plan steps reuse `remediate:stage`; the new
  `remediation:skill_draft` action), `configuration-reference.md` (**both** new knobs),
  `delivery-roadmap.md` (R2 promoted/delivered), `docs/specs/README.md`, `CHANGELOG.md`, and a dated
  release note

## Delivery Gate

- [ ] all acceptance criteria in `spec.md` verified (each `R-x` maps to ≥1 asserting test — ADR-0008)
- [ ] living state docs updated (see spec `Impact`: authorization matrix, configuration reference,
  delivery roadmap, spec index, `CHANGELOG.md`, dated release note)
- [ ] `CHANGELOG.md` entry added referencing SPEC-081 (accumulated under `## Unreleased`, closed into
  `## 0.63.0` at the release gate)
- [ ] spec index in `docs/specs/README.md` flipped to `delivered` at the release gate
- [ ] spec status set to `delivered`; target version **v0.63.0** bumped at the release gate across
  the 27-file lockstep surface (`make validate-version` + `make sync` green)
- [ ] root `make verify` green across every leg (incl. `validate-policy`,
  `validate-policy-scenarios`, the emitter-parity + contract-parity checks, `portal-test`, and the
  SPEC-063 `execution-failure-test` campaign)
- [ ] **v0.63.0 release committed** at the release gate — push / tag / deploy remain separate gates
  (a push is gated behind an offered L3 deep security review)
