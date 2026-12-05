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
- [x] Add `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` (default **off**) and
  `AGENT_REMEDIATION_PLAN_MAX_STEPS` (default **3**, cap **5**) to runtime settings + the SPEC-072
  `runtime:flags` inventory; the dev overlay opts free-form in
  (`products/agent-platform/src/agent_service/` config/settings, `shared/platform-ops/gitops/dev-k8s/`)
- [x] Present the composed plan in an **advisory** SPEC-080 clarification (revise / reorder / abort)
  before step 1 parks; park **only** step 1 (`services/kernel_confirmations.py`) — **Stage 3c2**:
  multi-step plans first park a deterministic, live-only review; Continue claims it once and stages
  only step 1 through the existing role/HITL seam. Other requests revision/reordering under a new
  plan id and another review (including revisions down to one step); Abort stages nothing.
  The gateway rechecks `remediate:stage` against the current identity using trusted park metadata;
  discovery and free-form guardrails are rechecked with the current delegated token before staging.
  Ordinary single-proposal turns keep their existing path. `TestPlanReviewLifecycle` covers the
  lifecycle, owner/claim fences, cancellation, expiry, disabled HITL, masking, and fail-closed admission
- [x] Unit: exactly one advisory card parks, then Continue parks only step 1 with plan context;
  the rest stay kernel-side; free-form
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
  deterministic platform-owned card, live-only — the ratified Stage 3f trail-only posture does not
  persist synthetic review/re-plan cards or a resumable cursor)
- [x] Each step rides the existing SPEC-020/030/031 park + SPEC-037/038/063 signed single-dispatch
  worker **individually**; no composite/batch approval, no auto multi-dispatch, no cross-step
  transaction (reuse — no new mutation-path code; add a guard test)
- [x] Enforce a single scheduled call at the plan park boundary, matching the server-owned
  step's canonical tool/arguments before registry or durable-card writes. Reject empty/batched,
  changed, stale, and unscheduled proposals. Plan resumes restore executor restrictions, never
  mint browser-flow authority, and reject SDK mutation re-parks outside the chain. Non-plan behavior stays
  unchanged; gateway tests recheck self-approval and distinct-human approval on both step ids
- [x] Complete the real-worker/Postgres R-3 proof: advisory review/Continue dispatch zero;
  step 1 completes once; stale decisions cannot consume step 2; denying step 2 preserves the
  completed receipt and one dispatch; independently approving both steps dispatches once each.
  Both `SPEC-081-R3` cases passed in development; fresh processes recover receipts and reconstruct
  the persisted audit chain. See the current evidence section below for scope and limitations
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
  clear after `forget_session` (`api/v2/routes.py`). No new endpoint/decision/schema; the abort path mints
  no new `event_type` (R-10 separately adds one, `remediation_skill_draft_generated`, so the closed enum is
  now 24 — `test_audit_event_type_enum_adds_only_plan_draft_at_24` green)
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
  `execution_requested` count == 1 — the first four clauses landed in Stages 3d/3d-follow-on/3e.
  The Stage 3f request-only test remains request-only evidence; the separate passing
  `test_plan_per_step_approval_preserves_completed_receipt` cases supply completed-worker proof.
  The local live-check now also drives real agent routes/parks/signing with a test-only receipt,
  including missing/failed/mismatched receipt and postcondition-failure sensitivities.
  Expiry-clears-cursor (+ interrupt-failure), session-delete-clears-cursor, and
  fresh-plan-id-on-later-turn tests pass

## R-9: Over-cap stage splitting with cumulative-context review

- [x] Add `AGENT_REMEDIATION_PLAN_MAX_STEPS` startup guard rejecting a cap-violating value (the
  SPEC-064 guard precedent) (`products/agent-platform/src/agent_service/` config/settings)
- [x] On over-cap synthesis, open a **stage-splitting clarification**: operator reviews stage 1
  (≤ cap) while the remainder is narrated; each stage boundary is a forced re-plan against a fresh
  diagnosis with a new stage id; **no hard stage cap** in v1 (`services/orchestration.py`)
- [x] Every stage review payload carries the **cumulative executed-step summary**; the stage count
  rides in audit detail (R-7) (`services/orchestration.py`)
- [x] Unit/scenario: a seven-step synthesis with the knob at 3 splits into stage 1 of 3 via a
  clarification whose payload includes the cumulative summary + narrated remainder; completing stage
  1 re-plans stage 2 with a new stage id; aborting at a boundary ends the plan (R-6); a payload
  without the cumulative summary fails the test (`products/agent-platform/tests/`)

## R-7: Audit reconstructability of the plan chain

- [x] Carry the additive plan correlation (`plan_id` + step index) in the **existing** detail
  payloads of every step's fan-out / staging / approval / execution events, plus the SPEC-075
  `agent_role` dimension; **no new event type** on this path
  (`products/agent-platform/src/agent_service/services/audit_emitter.py`)
- [x] Unit: an audit-reconstruction test assembles the ordered step chain from the durable trail by
  `plan_id`; the six-emitter parity family + contract-parity tests stay green; no new `event_type`
  appears (`products/agent-platform/tests/`, the emitter-parity suite)

## R-8: Portal surfacing — step context on the existing card (no new view)

- [x] Render the additive plan context as a bounded "Step i of N — <plan_summary>" line above the
  existing card body in the approval inbox
  (`products/operator-portal/web-ui/app/src/views/control/ApprovalsView.tsx`)
- [x] Render the same step line on the inline chat confirmation card
  (`products/operator-portal/web-ui/app/src/chat/ChatView.tsx`)
- [x] Carry the additive confirmation fields through the SSE/session adapters
  (`products/operator-portal/web-ui/app/src/stream/`)
- [x] Portal Vitest: a plan-step card shows the step line + summary; a field-less card is
  DOM-identical to v0.62.x; the `policy:read`-free inbox path + role gates unchanged
  (`products/operator-portal/web-ui/app/src/views/control/__tests__/`,
  `products/operator-portal/web-ui/app/src/chat/__tests__/`)

## R-10: Plan-anchored skill-draft graduation (free-form today, declared tomorrow)

Implementation prerequisite — **resolved (retention landed)**: terminal plans are retained as
bounded, redacted, **export-only** snapshots in the **existing** durable session backends
(PostgreSQL `sessions.plan_exports` JSONB; Redis `plan_exports` in the session JSON; memory
`SessionRecord`) — ≤10 snapshots/session, ≤64 KiB each, lifetime-bound to the owning session
(TTL/delete/eviction; a write never refreshes TTL). `PlanRegistry.clear` still drops the live
cursor: a retained snapshot is **historical export material, never a resumable cursor and never
execution authority** (no dispatch, no auto-decision, no cross-step reuse). The final step still has
completed-execution evidence but **no** business-postcondition check, so a draft labels that
postcondition `not_checked` and graduation must never mark it verified.

- [x] Assemble the serialized plan (ordered steps with tool names, bounded arguments, declared
  post-conditions, per-step outcomes) as the draft input — **landed**: `services/plan_exports.py::
  build_plan_skill_draft` emits an ordered, redacted, knowledge-only `remediation_plan` whose
  `steps[].tool_name` sequence reproduces the snapshot exactly
  (`test_skill_draft.py::test_plan_draft_is_owner_only_ephemeral_and_truthful`)
- [x] Add the "Save as skill draft" entry on a completed/aborted plan, exposed to the **session owner
  only**; reuse the delivered preview verbatim (rendered/raw toggle + Download .md / Discard) —
  **landed**: `ChatView.tsx::PlanSkillDraftButton` (owner+role gated, newest-first, aborts stale
  lookups, conditionally-mounted preview so Discard leaves no DOM) reusing `SkillDraftPreview.tsx`
  (rendered/raw + Download .md / Discard, `plan` badge); portal `DraftAsSkillButton.test.tsx` (11
  plan cases) + `ChatView.mode.test.tsx`
- [x] Add **one** new policy action `remediation:skill_draft`, dual-gated with the session-owner
  posture (SPEC-045 precedent) — **landed**: `policy-default.yaml::allow-operators-remediation-skill-draft`
  (+ `policy-scenarios.yaml`), gateway `ACTION_REMEDIATION_SKILL_DRAFT` in `PROTECTED_ACTIONS`; the
  route dual-gates session ownership (non-owner → audited structural 403). `validate-policy` (25
  rules) + both scenario engines (169 api / 42 tools) green
- [x] Add **one additive** audit `event_type` value `remediation_skill_draft_generated`; update the
  emitter family + the closed-enum drift guard in lockstep — **landed**: `audit-event.schema.json`
  enum + `audit-service/schemas/audit.py` + agent `test_contract_parity.py` (24) + the audit-service
  count guard re-pinned at 24; the fire-and-forget emitter family is generic (`event_type: str`), so
  it is unchanged and `tool-gateway/tests/test_module_parity.py` stays green
- [x] Extend `skill.schema.json` additively only if the serialized plan needs a declared-steps field —
  **landed**: additive `remediation_plan` (knowledge-only, no flow authority) on the skill schema +
  `Skill` model; ingestion/store/search round-trip proven (`test_ingestion.py`, `test_skill_store.py`,
  `test_routes.py::RemediationTemplateSearchTests`)
- [x] Scenario + rendered-DOM: a completed two-step plan exposes "Save as skill draft" to the owner
  only; preview shows the ordered steps with post-conditions + outcomes; Discard leaves no artifact;
  publish yields a skill whose declared steps reproduce the plan's tool sequence; a non-owner gets
  the audited structural denial (403); `validate-policy` green with the new action in the bundle
  vocabulary; the additive event value passes the emitter-parity + contract-parity suites —
  **landed**: owner-only ephemeral truthful draft (5 terminal outcomes) + fail-closed (404/502/503) in
  `test_skill_draft.py`; published-template preference lifecycle in `test_conversational_remediation.py`;
  the search contract seam (ordered template returned for `q=<profile>&tag=remediation-plan`) in
  `test_routes.py`; portal rendered-DOM in `DraftAsSkillButton.test.tsx`. The literal publish→ingest→
  search→prefer chain is covered **segment-by-segment at pinned contracts** — agent-platform holds no
  `skills_hub` dependency, so no single in-process bridge exists (the two products meet over HTTP)

## R-11: Evidence — four-point gate + gated live-check + docs

- [x] Add the R-1…R-10 scenario tests (incl. the free-form guardrail fail-closed cases and the
  skill-draft graduation flow) — **landed**: `test_remediation_plan.py` (synthesis, guardrail
  fail-closed, published-template preference), `test_skill_draft.py` (owner-only ephemeral truthful
  plan drafts + fail-closed 404/502/503), `test_conversational_remediation.py` (plan lifecycle,
  advisory review, per-step gating), `test_contract_parity.py` (additive plan fields + the 24-value
  audit enum); portal `DraftAsSkillButton.test.tsx` / `ChatView.mode.test.tsx`; skills-hub
  `test_routes.py::RemediationTemplateSearchTests`. Full agent-platform suite **2180 passed**
- [x] Extend the gated live-check to drive one authorized two-step plan asserting park → **zero**
  dispatch → re-diagnose → park → **zero** dispatch → **no** auto-approval on either gate; keep the
  mocked-I/O leg collected by `make test`
  (`shared/platform-ops/e2e/conversational-remediation-livecheck.sh` + its mocked leg).
  **Local leg implemented:** five real-route scenarios use test-only legacy receipts, explicitly
  approve step 1, then prove step 2 remains pending with no further request or automatic approval.
  Missing/failed/mismatched receipts and divergence prevent step-2 staging. The existing live leg
  remains a deny-only single-proposal rehearsal; no production mock-receipt bypass was added.
  **Delivered posture (v0.63.0):** the two-step continuation proof rides the `--local` real-route leg
  (test-only receipts; approve step 1 / deny step 2; no auto-approval), and the gated `--live` leg
  intentionally stays a deny-only single-proposal park-and-deny rehearsal (zero live mutation
  dispatched) — the R-11 acceptance the operator authorized. The R-11 live gate PASSED on both legs.
- [x] Record the SPEC-018 four-point-gate mapping for the plan path in this file's evidence at
  delivery (deny-by-default + audit; delegated-token identity per step; human-approved ceiling per
  step; no agentscope types on the wire)
- [x] Reconcile living docs: `authorization-matrix.md` (plan steps reuse `remediate:stage`; the new
  `remediation:skill_draft` action), `configuration-reference.md` (**both** new knobs),
  `delivery-roadmap.md` (R2 promoted/delivered), `docs/specs/README.md`, `CHANGELOG.md`, and a dated
  release note — **all reconciled at the v0.63.0 gate**: the roadmap records R2 delivered as v0.63.0,
  the spec index + spec `status` are flipped to `delivered`, `CHANGELOG.md` is closed into `## 0.63.0`,
  and the dated release note is written + indexed.

## Stage 3c2 verification (2026-12-04)

- Agent-platform: **2083 passed**, 32 subtests; platform-gateway: **559 passed**, 51 subtests.
- `validate-policy`: 24 rules; `validate-policy-scenarios`: 163 API + 42 tools scenarios passed.
- No contract, policy-bundle, audit-enum, or execution-envelope changes. No browser/live check run.
- Remaining implementation includes runtime flag/overlay wiring, full R-3 receipt proof, R-7–R-11,
  and the delivery gates below. These test runs do not constitute release acceptance.

## R-3 guard verification and receipt-proof blocker (2026-12-04, historical)

The failed/blocked runs below are superseded by the passing development evidence in the next section.

- The initial six regressions failed on invalid plan parks and missing executor scope on resume.
  The guards now pass, with additional canonical-name, valid-step, stale-context, SDK re-park,
  and non-plan compatibility coverage. Full suites: **2097 agent-platform tests**, 32 subtests;
  **560 platform-gateway tests**, 53 subtests; **94 execution-runtime non-Docker tests**, 43 subtests.
- `validate-policy`: 24 rules; scenarios: 163 API + 42 tools, plus 11/5 agent-role demos.
  Existing OTLP connection-refused/shutdown and Starlette deprecation warnings remain non-fatal.
- The new `test_plan_per_step_approval_preserves_completed_receipt` drives real review/confirm
  routes, permission middleware, signing, worker handoff, and Postgres recovery. SDK proposals,
  discovery, and diagnosis are deterministic fixture inputs; gateway distinct-human enforcement
  is checked separately in its product suite. These are development proofs, not live acceptance.
- Both receipt cases failed during harness development (first the kernel injection, then approval
  setup). The injection and a missing required SDK permission-message argument were corrected;
  the updated probe is **not yet validated**. The next run was blocked at prerequisites because
  the local Docker/OrbStack daemon stopped responding; bounded `docker info`/`docker version`
  checks also timed out. No daemon restart or configuration change was attempted.
- Evidence: `.workspaces/spec063-evidence/20261204T045747Z-394bda44b0c3/` records the last two
  failing cases; `20261204T054138Z-41199f6ec3f5/` records the prerequisite blocker. Neither is a pass.
  Resume with `uv run --directory products/execution-runtime python tests/failure/run.py --stage
  development --select test_plan_per_step_approval_preserves_completed_receipt` once Docker is
  responsive, and fix any remaining failures before marking the R-3/receipt tasks complete.
- No public schema, policy action/bundle, audit enum, signed-envelope, worker implementation,
  release version, or deployment changed. Full failure campaign and browser/live gates remain open.

## Current development evidence (2026-12-04)

- R-3/R-7 real-worker proof: `.workspaces/spec063-evidence/20261204T103737Z-4e0cd232fa62/evidence.json`
  records both selected cases passed, development exit **0**, `delivery_complete=false`, and
  Postgres `fsync`, `full_page_writes`, and `synchronous_commit` on. Abort-after-first yields
  **1** request/claim/target effect; approve-each yields **2**. Fresh processes recover completed
  receipts and reconstruct both human decisions from persisted audit envelopes, ordered by explicit
  step ordinals with cursor pages of size 3. This evidence was inspected, not rerun in this increment.
- The probe calls the real gateway confirmation service through an in-process adapter into real
  agent routes; it checks per-step self-approval denial and stale decisions. It does not exercise
  token verification or outer gateway route admission. Audit envelopes are captured at real emitter
  call sites and persisted through `PostgresAuditStore.add`, not authenticated HTTP audit ingest.
- Correlation is added at agent/gateway call sites, not in the shared emitter. Staging without a
  card audits deny. A stale gateway confirmation id cannot borrow the current park's plan details.
  Agent audit-role attribution is allowed; SDK arguments, headers, claims, stream frames, and signed
  envelopes still carry no agent role. Human gateway decisions do not invent an agent role.
- R-9: seven-step splitting tests cover caps **1/3/5**, cumulative context and remainder, fresh
  stage/plan ids, postcondition checks, invalid remainders, and boundary abort. Runtime settings,
  startup bounds, flag inventory, and the dev source overlay are wired; both knobs are documented
  in `docs/guides/configuration-reference.md`. No deployment was performed.
- R-8: inherited full portal verification is **44 files / 611 tests**, plus TypeScript/Vite build.
  Live/durable step-context adapters and cards are covered. No browser acceptance was run.
- Latest agent-platform full suite: **2122 passed, 32 subtests**. Local script: **29 passed**
  (24 mocked HTTP pipeline scenarios + 5 real-route two-step receipt/postcondition scenarios).
  The latter mock receipt persistence and do not prove worker execution, signature verification,
  durable admission, gateway authorization, or live-cluster behavior.
- Prior continuation regression verification: gateway **562 passed, 55 subtests**; six-emitter
  parity **5 passed, 22 subtests**; policy **24 rules**, **163 API / 42 tools** scenarios and
  **11/5** agent-role demos. No policy action, audit enum, or signed-envelope change in this increment.
  Existing OTLP export/shutdown, Starlette, jsdom, and bundle-size warnings are non-fatal.

### SPEC-018 four-point-gate mapping (development, not delivery acceptance)

1. **Deny-by-default + audit:** discovered tool admission and per-step staging/role checks remain
   mandatory; guard and gateway suites cover refusals. R-7 reconstructs persisted per-step audit
   events; stale-id and no-card-denial tests prevent false attribution.
2. **Delegated identity:** diagnosis/planning/staging retain the requester's delegated identity;
   each signed execution records its own requester and human decider. Role binding stays local,
   with audit attribution only. The probe does not replace separate token-verification tests.
3. **Human-approved ceiling:** advisory Continue signs nothing; each single-call park needs its own
   decision. Worker cases prove one dispatch per independently approved step; denied step 2 retains
   step 1's receipt. Local missing/invalid receipt and divergence cases stage no next mutation.
4. **Platform-owned wire boundary:** additive optional live/durable plan fields are covered by
   contract and portal tests; the signed execution schema is byte-frozen. SDK events remain internal.

## R-10 completion evidence (2026-12-04)

R-10 (owner-gated plan-draft export + published-template preference) and its bounded export-only
terminal-plan retention prerequisite are implemented and verified in development:

- Agent-platform full suite **2180 passed, 32 subtests**; skills-hub **296 passed, 103 subtests**;
  platform-gateway **564 passed, 72 subtests**; audit-service **150 passed**; tool-gateway
  six-emitter parity **5 passed, 22 subtests**.
- Portal full suite **622 passed (44 files)** and `tsc --noEmit && vite build` clean.
- `validate-policy`: **25 rules**; `validate-policy-scenarios`: **169 API** (102 granted pairs, 11
  agent-role demos) + **42 tools** (25 granted pairs, 5 agent-role demos). The closed `event_type`
  enum is **24** (schema + audit-service model + both drift guards agree).
- These are development proofs against deterministic fixtures, fake/in-memory drivers, and mocked
  upstreams. They are **not** live acceptance: no real-cluster run, no browser acceptance, no real
  PostgreSQL retention/template migration-and-restart proof; the R-3 receipt proof rides the separate
  worker evidence above.

The remaining R-11 live-check two-step design/acceptance, the living-doc delivery reconciliation
(`CHANGELOG.md` + a dated release note), root `make verify` including the full failure campaign, and
all release/live gates remain open. No commit, push, version bump, release, deployment, or live
acceptance is claimed.

## Delivery Gate

- [x] all acceptance criteria in `spec.md` verified (each `R-x` maps to ≥1 asserting test — ADR-0008)
- [x] living state docs updated (see spec `Impact`: authorization matrix, configuration reference,
  delivery roadmap, spec index, `CHANGELOG.md`, dated release note)
- [x] `CHANGELOG.md` entry added referencing SPEC-081 (accumulated under `## Unreleased`, closed into
  `## 0.63.0` at the release gate)
- [x] spec index in `docs/specs/README.md` flipped to `delivered` at the release gate
- [x] spec status set to `delivered`; target version **v0.63.0** bumped at the release gate across
  the 27-file lockstep surface (`make validate-version` + `make sync` green)
- [x] root `make verify` green across every leg (incl. `validate-policy`,
  `validate-policy-scenarios`, the emitter-parity + contract-parity checks, `portal-test`, and the
  SPEC-063 `execution-failure-test` campaign)
- [x] **v0.63.0 release committed** at the release gate — push / tag / deploy remain separate gates
  (a push is gated behind an offered L3 deep security review). **All closed:** committed as 7 split
  commits, the offered L3 deep security review ran clean (**0 findings**), the annotated tag
  `v0.63.0` was created, and `main` + tag were pushed (`origin/main` = `1a198200`, 0 ahead/behind);
  the dev-k8s deploy landed earlier in the gate.
