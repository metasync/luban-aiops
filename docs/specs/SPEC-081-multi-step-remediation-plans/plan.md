# SPEC-081 Plan: Multi-Step Remediation Plans (N individually-gated proposals over the conversational remediation flow)

> **BINDING** — approved 2026-12-02. The operator ratified the revised draft, resolving **all six
> Open Questions** ([spec.md](spec.md) **Resolved Open Questions**): OQ-1 as the source
> hierarchy (free-form for stageable profiles, declared single-step fallback) + free-form guardrail package + plan-anchored skill-draft graduation in v1 (R-10); OQ-2
> as the GitOps-pinned step knob + over-cap stage splitting (R-9) + re-plan-on-divergence loop with
> **no hard stage cap in v1**; OQ-3…OQ-6 exactly as recommended. Approval authorizes implementation
> to *begin* — **not** to merge, commit/push, deploy, or version-bump (each a separate gate). Target
> version **v0.63.0** is pinned on this approval.
>
> This increment is a **composition + correlation** change over the **already-delivered** SPEC-078
> conversational remediation flow (R1, v0.60.0, field-soaked through v0.62.2): **zero new
> mutation-path machinery** — no new gate, worker, claim type, dispatch path, or portal view. The
> plan is **N individually-gated proposals**
> ([ADR-0011](../../adr/0011-composition-carries-no-authority.md) — never a composite approval, never
> an automatic multi-dispatch, never a transaction); the
> [ADR-0017](../../adr/0017-bounded-read-only-multi-agent-orchestration.md) **Decision-2** ceiling
> ("every mutation is human-approved") is **unchanged** per step; role stays **off every wire field**
> (SPEC-073 R-3); `execution-request.schema.json` stays **byte-unchanged** while the confirmation
> card's two projection schemas take **additive** bumps (`agent-stream-event` v14 → v15 + the
> `agent-session` durable card, the `flow_summary`/`approval_kind` precedent); and the **unscoped
> single-agent chat path stays byte-identical**. **No new ADR.**

## Approach

R1 stages exactly **one** proposal per remediation-intent turn (`run_conversational_remediation(...)`
in `services/orchestration.py` composing the delivered `run_bounded_diagnosis(...)` +
`stage_remediation(...)`). SPEC-081 generalizes that single proposal into an **ordered plan** whose
steps are staged **one at a time**, each riding the *exact* delivered park → distinct-human-approve →
signed-at-most-one-dispatch → re-diagnose machinery. The work groups into stages that mirror the
requirement clusters:

1. **Plan state + synthesis (R-1)** — a kernel-side plan artifact and the step-source
   hierarchy (free-form for stageable profiles, declared single-step fallback) with the free-form guardrail package.
2. **The just-in-time step loop (R-2, R-3, R-5, R-6)** — stage step 1, then on each approved
   execution re-diagnose and stage step k+1; per-step role axis; abort/expiry; never a composite
   approval.
3. **Correlation contract + audit (R-4, R-7)** — additive optional plan fields on the existing
   confirmation frame only; plan-chain reconstructability with **no new event type** on this path.
4. **Stage splitting (R-9)** — over-cap synthesis splits into stages via a cumulative-context
   clarification; each boundary is a forced re-plan.
5. **Skill-draft graduation (R-10)** — a completed/aborted plan converts to a skill draft through the
   delivered SPEC-044/045/057 flow; the **one** additive audit event value + the **one** new policy
   action land here.
6. **Portal step context (R-8)** — the "Step i of N" line on the existing card/inbox.
7. **Evidence + docs (R-11)** — four-point-gate mapping, the scenario suite, the extended gated
   live-check, living-doc reconciliation.

Two invariants hold byte-identical across every stage: the **unscoped single-agent chat path** (a
non-remediation turn, and a single-proposal remediation turn, are unchanged from v0.62.x) and the
**Decision-2 ceiling** (nothing dispatches without a distinct-human approval, per step). The
advisory/re-plan/stage-splitting clarifications reuse the delivered **read-only** SPEC-080 park and
**never authorize dispatch**.

## Design Per Requirement

### R-1: A bounded plan proposal (guarded free-form for stageable profiles, declared single-step fallback)

- **affected files:** `products/agent-platform/src/agent_service/services/orchestration.py` (extend
  `run_conversational_remediation(...)` to synthesize a `RemediationPlan` instead of a single
  proposal, plus the `compose_remediation_candidates(...)` read-only planning seam +
  `PLAN_PROPOSAL_SCHEMA`); a new kernel-side plan-state holder beside the SPEC-080 `park_kind` slot in
  `services/hitl_confirmations.py`; `products/agent-platform/src/agent_service/schemas/v2.py` (the
  internal plan/step models — **not** wire frames); `services/kernel_confirmations.py`
  (`ConfirmationCoordinator` — park only step 1); runtime settings for
  `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` + `AGENT_REMEDIATION_PLAN_MAX_STEPS`;
  `services/plan_context.py` (the R-4 `plan_step_scope` threaded to the step-1 park); and, in
  `orchestration.py`, the `_resolve_admitted_tools(...)` derivation plus the `stage_remediation(...,
  step=)` extension that shapes the step-1 prompt for a free-form step.
- **chosen approach:** the synthesis reads the **source hierarchy** (**grounding correction
  2026-12-03, operator-approved**): tier 1 is a **published MULTI-step template** — `remediation_shape`
  is a single string and widening it is a Non-Goal, so R-10 realizes tier 1 instead as a *published*
  `remediation_plan` template (a knowledge skill looked up by exact profile through skills-hub,
  preferred only when a read-only applicability check admits it). Absent an admitted published
  template, the multi-step source is **agent-composed free-form steps** (tier 2),
  admitted **only** for a **stageable** profile and **only** under the guardrail package — each
  free-form step is a **single existing policy-admitted tool call** (deny-by-default allowlist) with
  a bounded argument schema (**no** scripts, **no** opaque-expression actions), carries a **declared
  expected post-condition**, and composes **only** on a **complete (non-degraded)** SPEC-076
  diagnosis. When the knob is on and candidates compose for a stageable profile, the free-form plan
  **supersedes** the single declared step (a single shape is not a suitable multi-step template);
  the **single runbook-declared step** is the **tier-3 fallback** (byte-identical to the R1
  single-proposal path) when no free-form plan composes. A **diagnosis-only** profile
  (`remediation_shape is None`) never gains a mutating step and fails closed even with the knob on
  and candidates present. Free-form composition is gated by
  `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` (default off in the base overlay, on in dev-k8s; the
  SPEC-072 flag-transparency posture). Before step 1 parks, the composed plan is presented in an
  **advisory** SPEC-080 clarification (revise / reorder / abort) that reuses the delivered read-only
  park and **never authorizes dispatch**. The plan is a proposal artifact only: authoring dispatches
  nothing and parks **only** step 1; the remaining steps live as kernel-side plan state.
  **Candidate elicitation (operator-ratified 2026-12-03):** because R-1 composes the full 2..N plan
  **upfront** but the delivered staging seam captures only ONE mutating tool call, the free-form
  candidates are elicited in a **separate read-only `executor` planning turn**
  (`compose_remediation_candidates(...)`) that emits the ordered steps as kernel-validated
  structured output (the SPEC-017 R-2 `response_schema` seam, `PLAN_PROPOSAL_SCHEMA`) over a
  `::orch::planning` sub-session. It binds `executor` for provenance yet runs `read_only=True` (it
  can never park or dispatch), and a missing/malformed payload yields no candidates (the tier-3
  declared step stands); the guardrail package remains the fail-closed authority on each candidate.
  **Plan wiring + admitted-tool source (Stage 3c, operator-ratified 2026-12-03, Option 1):**
  `run_conversational_remediation` reads the knob from `kernel.settings`; when on it resolves
  `admitted_tools`, composes candidates, synthesizes the plan, registers a MULTI-step plan in
  `PLAN_REGISTRY` (R-2), and threads `Step 1 of N` to the step-1 park via `plan_step_scope` (R-4) —
  byte-identical when the knob is off (no discovery, no planning turn, a tier-3 single step, nothing
  registered). `admitted_tools` is the **discovered gateway mutating subset** (`risk_level != "read"`,
  the complement of the kernel's `_filter_read_only`) for the current token, derived in
  `_resolve_admitted_tools(...)`: the real deny-by-default edge (the gateway `evaluate()` still
  re-checks each tool per step at dispatch, R-5), so it needs no separate config and cannot drift, and
  it fails closed to an empty set when no gateway is configured, nothing is discovered, or discovery
  fails. A free-form step 1 (which already names its single admitted tool + bounded arguments) shapes
  the staging prompt so the parked card matches the registered plan's step 1; a declared step leaves
  the R1 prompt byte-identical.
  **Advisory review (Stage 3c2, 2026-12-04):** multi-step composition now stops before staging on
  `build_plan_review_frame`, a deterministic live-only SPEC-080 card in the shared park slot.
  `ActivePlan.review_confirm_id` + the initial diagnosis retain the proposed plan at index 0.
  Continue is owner-only and single-claim; `stage_reviewed_plan` rechecks current-token discovery,
  free-form enablement/guardrails, then uses `_stage_composed_plan` → `stage_remediation` to park
  only step 1 under its own distinct-human approval. The gateway reads trusted pending metadata
  to recheck `remediate:stage` for Continue/revision (an unambiguous Abort needs only chat).
  Other supplies revision/reordering directions: recompose with a new id and review again, even
  when the revision produces one step. Abort, expiry, and cancelled continuation clear state.
  No SDK reply is resumed for synthetic cards. The SSE terminal is the review card, not
  `message_end`; normal single-proposal and unscoped turns retain their previous paths.
  Synthetic review/re-plan cards remain live-only under Stage 3f's trail-only posture.
- **alternatives rejected:** runbook-declared-only (my original OQ-1 recommendation) — rejected
  because only two stageable profiles exist today and each declares a single-string
  `remediation_shape`, making a declared-first precedence near-inert (it could never synthesize a
  multi-step plan in v1) and blocking the operator's knowledge-accumulation goal; a **declared-first
  precedence that also composed free-form for diagnosis-only profiles** (the pre-correction draft) —
  rejected as a latent Non-Goal violation (a diagnosis-only profile must never gain a mutating
  step); unguarded free-form (a mutating step the agent invents) — rejected as
  a trust-model change belonging beside R3, not R2; treating the advisory clarification as the
  approval — rejected: SPEC-080 is read-only and cannot authorize a mutation, so per-step
  distinct-human confirmation (R-3) stays authoritative.

### R-2: Just-in-time per-step staging with post-execution re-diagnosis (+ re-plan on divergence)

- **affected files:** `services/orchestration.py` (the step loop); the delivered
  `run_bounded_diagnosis(...)` (re-run against post-execution state, **unchanged**);
  `services/kernel_confirmations.py` (stage step k+1 as a fresh park);
  `services/confirmation_records.py` (durable plan state across re-login); the SPEC-080
  clarification **answer endpoint** for the re-plan dialogue (a dedicated resume branch —
  NOT `_resume_clarification`, which re-drives a genuine agent `AskUser` turn).
- **chosen approach:** step k+1 stages **only** after step k's approved execution completes **and** a
  fresh SPEC-076 bounded diagnosis against the **post-execution** state confirms step k's declared
  expected post-condition. On divergence (state drifted, no effect, new fault) **nothing further
  stages** (fail-closed intact) and the turn opens a **re-plan clarification** carrying the
  divergence evidence (the operator's exec→check→validate→revise loop); an accepted revision produces
  a **new stage/plan id** with fresh per-step gates. A parked or approved step is **never** edited in
  place — the SPEC-037/038/063 single-use claim fences stay immutable. No step is pre-parked; no
  approval for step k authorizes any other step.
- **landed (Stage 3d core, 2026-12-03):** `chain_next_plan_step(...)` (orchestration) drives the loop
  from the confirm resume stream — re-diagnose → `verify_step_postcondition` (ONE read-only
  `orchestrator` turn over `POSTCONDITION_SCHEMA`) → stage step k+1 as a **fresh** park; the confirm
  endpoint buffers the resume's terminal frame and the new card **replaces** it (the card-as-terminal
  posture the conversational SSE path and the in-resume re-park already use). `ActivePlan.parked_confirm_id`
  correlates the executed park, so a non-plan/knob-off/mismatched resume chains nothing; a **denial**
  aborts the plan (R-6) and the **final** step completes/clears it. Divergence **fails closed**
  (nothing further stages) and — per the follow-on below — now surfaces a re-plan card rather than
  clearing silently.
- **landed (Stage 3d follow-on, 2026-12-03 — operator-ratified Approach A):** on divergence the plan is
  **retained as diverged** (`ActivePlan.diverged`/`divergence_evidence`/`replan_confirm_id`,
  `PlanRegistry.mark_diverged`) and a **deterministic, platform-owned** re-plan clarification card
  (`ConfirmationCoordinator.build_replan_clarification_frame`) carries the evidence in its question
  `context` and offers **Re-plan/Stop**, replacing the resume's buffered terminal frame
  (`PlanChainOutcome(kind="replan")`). It always builds (never model-dependent), so the fail-closed halt
  is never silent — this is exactly why Approach A diverges from the literal "reuse the SPEC-080 resume
  path": `_resume_clarification` re-drives a genuinely agent-parked `AskUser` turn (an
  `ExternalExecutionResultEvent` keyed to `reply_id`/`tool_calls`), which a synthetic park cannot
  satisfy. The card answers through the **existing** clarification answer endpoint but resumes via a
  **dedicated** `_replan_events` branch (correlated off `PLAN_REGISTRY`): **Stop** clears state and ends
  with a plain terminal message; an **accepted revision** recomposes a **new plan id** via
  `run_conversational_remediation` on the owner's revised direction (fresh diagnosis + fresh per-step
  gates), superseding the diverged plan — never an in-place edit of a parked/approved step. With HITL
  bridging off it falls back to the plain fail-closed clear (`kind="diverged"`). Live-only this increment
  (no durable record): Stage 3f ratified trail-only confirmation history with a fail-safe,
  process-local cursor. Synthetic review/re-plan cards remain live-only; R-6 does not persist them.
- **alternatives rejected:** pre-parking all N steps up front (an approval would bind to stale world
  state — the OQ-3 recommendation, ratified); in-place edit of a parked step (breaks the immutable
  single-use claim fence); silent auto-re-plan without a human (violates the Decision-2 ceiling).

### R-3: N individually-gated proposals — never a composite approval

- **affected files:** none new — each step rides the **existing** SPEC-020/030/031 park
  (`services/hitl_confirmations.py`, `services/kernel_confirmations.py`) and the **existing**
  SPEC-037/038/063 signed at-most-one-dispatch worker verbatim; a guard test on the plan path.
- **chosen approach:** each step gets its own confirmation id, its own SPEC-030 self-approval block,
  its own distinct-human approver, its own signed single-dispatch execution. There is **no**
  plan-level approval, **no** batch card, **no** automatic multi-dispatch, and **no** cross-step
  transaction/rollback: an aborted plan leaves completed steps' effects in place, narrated and
  audited. A guard test asserts the plan path constructs no composite/batch approval artifact and
  that approving step k mutates only step k's park slot.
- **alternatives rejected:** a plan-level "approve all" (ADR-0011 forbids it — a composition carries
  no authority); transactional rollback across steps (no distributed-transaction machinery exists and
  none is introduced).
- **Implemented guard increment (2026-12-04, local/uncommitted):** the existing park builder
  now rejects all but one call matching the server's next scheduled step (canonical tool name and
  argument digest), before registry/presentation writes. Plan correlation grants no authority and
  stays off signed envelopes. Plan confirmation resume restores the executor role; browser steps
  use action cards, record no reusable flow approval, and SDK mutation re-parks fail closed outside
  the orchestration chain. Ordinary non-plan parks/resumes retain their existing behavior.
- **Evidence boundary (updated 2026-12-04):** both real-worker/Postgres scenarios in the existing
  failure harness (`SPEC-081-R3`: abort after first / approve each) passed in development. They use
  the real gateway confirmation service through an in-process adapter to agent routes, real signing,
  worker dispatch/claims, completed receipts, and fresh-process recovery. They do not verify outer
  gateway admission or tokens. Captured emitter envelopes are persisted directly through the audit
  store, then reconstructed in a fresh process. The full failure campaign and live acceptance remain
  open; `tasks.md` records the evidence path and limits. SDK terminal frames and recovery projections
  alone cannot advance a plan; failed/incomplete resumes discard the buffered terminal and clear it.

### R-4: Additive plan-correlation contract increment (additive stream + durable-card bumps; `execution-request` byte-unchanged)

- **affected files:** [`agent-stream-event.schema.json`](../../../shared/shared-contracts/schemas/agent-stream-event.schema.json)
  (**additive v14 → v15** — optional `plan_id`, `step_index`, `step_count`, `plan_summary` on the
  `confirmation_request` frame); [`agent-session.schema.json`](../../../shared/shared-contracts/schemas/agent-session.schema.json)
  (**additive** durable `confirmations[]` card fields — the `flow_summary`/`approval_kind` precedent);
  `products/agent-platform/src/agent_service/schemas/v2.py` and the platform-gateway passthrough model
  (lockstep, closed-enum-plus-`Literal` discipline); the contract-parity suite.
  `execution-request.schema.json` stays **byte-unchanged** (byte-freeze assertion). **Grounding
  correction (2026-12-02):** `chat-confirm.schema.json` is the *confirm request body*, not the card
  frame — the card lives in the two schemas above, so both bump additively; R-8 (inbox **and** live
  chat card) requires the live-frame bump, which the original draft's "agent-stream-event
  byte-unchanged" wording precluded.
- **chosen approach:** plan context rides **additive optional** fields on the confirmation card's two
  projections (backward-compatible: a v0.62.x-shaped card/frame still validates; older clients ignore
  unknown fields), so the live card and the durable inbox/re-login card render identically (the
  SPEC-054 `message`-field lesson). `agent_role` stays **off every wire field** (SPEC-073 R-3); the
  phase-6 v2 multi-agent contract remains **not a prerequisite**.
- **alternatives rejected:** a new plan frame (reopens the phase-6 multi-agent contract question);
  audit-only correlation (leaves the inbox card context-less at render time — the OQ-4 recommendation,
  ratified); durable-record-only (preserves the byte-freeze but breaks R-8's live-card requirement and
  diverges from the flow_summary precedent).

### R-5: Per-step role axis and policy gate (the live `FU-076-c` mechanism, per step)

- **affected files:** the in-process `agent_roles_any` evaluation point at the executor-staging seam
  in `services/orchestration.py` (reading the bound role via `services/agent_role.py`'s
  `current_agent_role_value()`); the **unchanged** gateway deny-by-default `remediate:stage`
  `evaluate()`; `policy-scenarios.yaml` (per-step canonical expectations).
- **chosen approach:** every step's staging seam re-runs the delivered SPEC-078 in-process SPEC-074
  `agent_roles_any` check **and** the unchanged gateway `remediate:stage` evaluation, **per step**,
  on the step's own tool name — a plan never inherits a prior step's authorization. Role stays
  in-process only (never on a wire field). The role-axis evaluation count equals the staged-step
  count.
- **alternatives rejected:** one role-axis check for the whole plan (would let step k inherit step
  1's authorization); threading the role to the gateway `evaluate()` (breaks SPEC-073 R-3).
- **landed (Stage 3e, 2026-12-03 — guard-test increment, no new mutation-path code):** the axis re-runs
  **per step** because both the step-1 composition seam (`run_conversational_remediation`) and the
  step-k+1 chain seam (`chain_next_plan_step`) stage through the single `stage_remediation` seam (binds
  `EXECUTOR`, calls `_enforce_staging_role_axis()` before any park). `TestPerStepRoleAxisOnPlanPath`
  drives the full two-step free-form lifecycle and asserts the **role-axis evaluation count equals the
  staged-step count** (2 == 2), each step stages its **own** tool name (so the unchanged gateway
  `remediate:stage` evaluation re-runs per step on the step's own tool), and no `agent_role` crosses the
  wire; a scenario denies the axis at step-2 staging and proves it **fails closed at step 2, step 1
  unaffected** (the denial propagates and parks nothing — a fail-closed backstop that aborts loudly
  rather than widening, mirroring the single-step posture); a source-level guard pins both seams to
  `stage_remediation`. `validate-policy` + `validate-policy-scenarios` green (bundle byte-unchanged).

### R-6: Plan abort and expiry (no partial auto-continuation)

- **affected files:** `services/hitl_confirmations.py` (card-dismiss + the delivered TTL park-expiry
  path); `api/v2/routes.py` (the explicit chat-abort on the owning session); the plan-state holder
  (clear on abort); the audit path (rides **existing** event types).
- **chosen approach:** the operator aborts either by dismissing the parked step card or by an
  explicit chat abort; a parked step expiring on the delivered TTL aborts identically. Abort clears
  plan state, emits no further staging on later execution completions, and audits through the
  **existing** event types (no new `event_type`). A subsequent remediation-intent turn starts a
  **fresh** plan id.
- **alternatives rejected:** partial auto-continuation of remaining steps after an abort (violates
  the Decision-2 ceiling); a new `plan_aborted` event type (widens the closed enum unnecessarily —
  the existing dismiss/expire audit conveys it).
- **landed (Stage 3f, post-approval):** grounding found the named affordances are not distinct surfaces
  — a parked step card offers only Approve/Deny, there is no chat-abort endpoint (a new turn on a live
  park 409s), and a session delete 409s while parked. Ratified **reuse-only mapping**: card-dismiss =
  Deny (already clears the plan in `chain_next_plan_step`); TTL-expiry = `expire_confirmation` (the real
  gap — its `finally` now calls `PLAN_REGISTRY.clear(session_id)` beside the existing resolve +
  `_record_resolution("expired")`, the single choke point for all three expiry callers);
  chat-abort = `delete_session_route` (a defensive `PLAN_REGISTRY.clear` after `forget_session`, so a
  recreated session id never resumes an orphaned plan). No new endpoint/decision/schema. Durable plan
  state rides the **existing** R-4 correlation columns under a ratified **trail-only, fail-safe cursor**:
  the live `ActivePlan` stays in-memory (restart drops it; no step auto-dispatches without its own
  distinct-human gate) and "durable" means the parked step's record resolves to `denied`/`expired` with
  its `plan_id`/`step_index` intact (no new table). The abort path mints no new `event_type`; R-10 adds
  exactly one (`remediation_skill_draft_generated`), so the closed enum is now 24
  (`test_audit_event_type_enum_adds_only_plan_draft_at_24` green). **Evidence correction (2026-12-04):** the
  abort-side test invokes the real signing/request-persistence seam (`_prepare_executions`) once,
  retaining one `execution_requested` and a stored request while step-2 chaining/abort use mocked
  post-execution state. It does not execute a worker or persist a completed receipt. The separate
  passing R-3 worker cases now provide that proof; this earlier test remains request-only evidence.
  Stage 3f added 5 tests; its suite was 2066 passed, 32 subtests.

### R-7: Audit reconstructability of the plan chain

- **affected files:** none new — the delivered loop + `stage_remediation(...)` already audit with the
  SPEC-075 `agent_role` dimension; this adds the additive plan correlation (`plan_id` + step index)
  into the **existing** detail payloads. The six-emitter parity family
  (`products/agent-platform/src/agent_service/services/audit_emitter.py`,
  `products/execution-runtime/src/execution_runtime/services/audit_emitter.py`,
  `products/audit-service/src/audit_service/schemas/audit.py`, and the remaining emitters) and the
  contract-parity tests stay green.
- **chosen approach:** every step's fan-out, staging, approval, and execution events carry
  `plan_id` + step index in their existing detail payloads plus the `agent_role` dimension, so the
  full diagnose→plan→step-1→…→step-N chain is reconstructable from the durable trail and attributable
  to the same human + delegated token. **No new event type** on the R-1…R-9 path.
- **alternatives rejected:** a dedicated `remediation_step_*` event family (widens the closed enum
  across all six emitters and duplicates what the additive detail + `agent_role` already convey).
- **implemented locally:** `PlanStepContext` carries stage/step/confirmation correlation through
  per-step diagnosis, staging, and execution call sites. Human gateway decisions use only the exact
  matching parked record's correlation and do not fabricate an agent role. No-card staging audits
  deny; stale confirmation ids cannot borrow another park's details. The six emitter implementations
  remain normalized-AST-identical. Worker cases reconstruct the persisted ordered chain from a fresh
  process using explicit ordinals and cursor pages of size 3; no new event type on this path.

### R-8: Portal surfacing — step context on the existing inbox card (no new view)

- **affected files:** `products/operator-portal/web-ui/app/src/views/control/ApprovalsView.tsx` (the
  inbox card) and `products/operator-portal/web-ui/app/src/chat/ChatView.tsx` (the inline
  confirmation card); the SSE/session adapters that carry the additive confirmation fields; portal
  Vitest tests.
- **chosen approach:** render the additive plan context as a bounded "Step i of N — <plan_summary>"
  line above the existing card body; a card without plan fields renders exactly as today
  (DOM-identical to v0.62.x). **No** new portal view, route, or permission; the `policy:read`-free
  inbox path and role gates are unchanged.
- **alternatives rejected:** a dedicated plan view / stepper route (adds a portal surface and a
  permission for what a single bounded line conveys).
- **implemented locally:** live SSE decoding/state and durable transcript/inbox projections retain
  optional plan context. Rendered-DOM and adapter regressions pass; full portal verification is
  44 files / 611 tests plus TypeScript/Vite build. Browser/live acceptance remains a separate gate.

### R-9: Over-cap stage splitting with cumulative-context review (no hard stage cap in v1)

- **affected files:** `services/orchestration.py` (the stage-splitting branch); the SPEC-080
  clarification park (reused for the stage-review dialogue); runtime settings for
  `AGENT_REMEDIATION_PLAN_MAX_STEPS` (+ the startup guard, the SPEC-064 precedent); audit detail (the
  stage count rides R-7).
- **chosen approach:** when a synthesized plan exceeds `AGENT_REMEDIATION_PLAN_MAX_STEPS`, the kernel
  does **not** fail closed: it opens a **stage-splitting clarification** in which the operator reviews
  stage 1 (≤ cap) while the remainder is narrated, and each **stage boundary is a forced re-plan
  point** against a fresh SPEC-076 diagnosis. Every stage review presents the **cumulative
  executed-step summary** so no stage is approved without the whole arc in view. There is **no hard
  stage cap in v1** — each boundary already forces re-diagnosis, fresh human review, and an abort
  opportunity — and the stage count rides in audit for later tuning.
- **alternatives rejected:** fail-closed on over-cap (blocks legitimate long runbooks the operator
  explicitly wants staged); a hard stage cap in v1 (premature — no field data yet, and each boundary
  is already a human gate; the cap is deferred pending the audited stage-count distribution).
- **implemented locally:** seven-step scenarios cover caps 1/3/5, cumulative summaries and narrated
  remainder, fresh stage/plan ids after diagnosis, and abort at a boundary. Invalid later candidates
  fail before the first review. Settings enforce 1..5 at startup, the free-form runtime flag is
  inventoried, and dev source configuration opts in at cap 3. Both knobs are documented; this does
  not claim that a deployment has applied them.

### R-10: Plan-anchored skill-draft graduation (free-form today, declared tomorrow)

- **affected files:** the SPEC-044/045/057 draft→preview→publish flow — portal
  `chat/SkillDraftPreview.tsx` (reused verbatim) + the "Save as skill draft" entry on a
  completed/aborted plan in `ChatView.tsx` / `ApprovalsView.tsx`; the plan-serialization assembler in
  `services/orchestration.py` (or the skill-draft service backing SPEC-045); the **one** new policy
  action `remediation:skill_draft` in
  [`policy-rule.schema.json`](../../../shared/shared-contracts/schemas/policy-rule.schema.json) +
  `policy-default.yaml` (dual-gated with the session-owner posture, the SPEC-045 precedent); the
  **one additive** audit `event_type` value `remediation_skill_draft_generated` across the emitter
  family + [`audit-event.schema.json`](../../../shared/shared-contracts/schemas/audit-event.schema.json);
  [`skill.schema.json`](../../../shared/shared-contracts/schemas/skill.schema.json) if the serialized
  plan needs an additive declared-steps field.
- **chosen approach:** a completed or aborted plan converts, by its **session owner**, into a skill
  **draft** through the delivered flow verbatim (the SPEC-045 incident-anchored pattern re-anchored on
  the plan): the draft input is the serialized plan (ordered steps with tool names, bounded arguments,
  declared post-conditions, per-step outcomes); the preview offers the existing rendered/raw toggle +
  Download .md / Discard; publishing yields a runbook-declared template that R-1's hierarchy prefers
  on the next occurrence. Exactly **one** new policy action and **one additive** audit event value;
  the parity guards are updated to the new closed-enum count.
- **alternatives rejected:** auto-publishing the plan as a skill (bypasses the draft→preview→publish
  human gate and the owner posture); reusing the incident anchor (a plan is a distinct anchor with its
  own serialized-step shape); deferring graduation out of v1 (the operator chose it in v1 so
  free-form knowledge accumulates from day one — "free-form today, declared tomorrow").
- **implementation prerequisite — resolved (retention landed):** terminal plans are retained as
  bounded, redacted, **export-only** snapshots in the **existing** durable session backends
  (PostgreSQL `sessions.plan_exports` JSONB; Redis `plan_exports` in the session JSON; memory
  `SessionRecord`), ≤10/session and ≤64 KiB each, lifetime-bound to the owning session. A retained
  snapshot survives `PlanRegistry.clear` but is historical export material — it never restores an
  execution cursor or dispatch authority. Completion is not inferred from approval alone, and the
  final business postcondition is labeled `not_checked` (the current final-step path does not check
  it). Published templates remain non-authoritative proposals, not executable-flow batch authority.

### R-11: Evidence — four-point gate, scenario suite, gated live-check, docs

- **affected files:** scenario tests (`products/agent-platform/tests/test_orchestration.py` + new
  plan/step-loop, guardrail, stage-splitting, and graduation tests); the gated
  [`conversational-remediation-livecheck.sh`](../../../shared/platform-ops/e2e/conversational-remediation-livecheck.sh)
  (+ its mocked-I/O leg collected by `make test`); the four-point-gate mapping note in
  [tasks.md](tasks.md); living docs (`docs/agentic-aiops-platform/authorization-matrix.md`,
  `configuration-reference.md`, `delivery-roadmap.md`, `docs/specs/README.md`, `CHANGELOG.md`).
- **chosen approach:** record the SPEC-018 four-point-gate mapping for the plan path; add the
  R-1…R-10 scenario tests (incl. the free-form guardrail fail-closed cases and the graduation flow);
  extend the gated live-check to drive one authorized two-step plan asserting park → **zero** dispatch
  → re-diagnose → park → **zero** dispatch → **no** auto-approval on either gate; reconcile the
  living docs, including **both** new knobs in the configuration reference. Root `make verify` green.
- **alternatives rejected:** unit tests alone (cannot prove the per-step park + zero-dispatch +
  re-diagnose loop end-to-end); an ungated always-live check (incurs cost on every `make test`).
- **local check implemented:** the default script leg includes five real-agent-route scenarios with
  deterministic SDK/diagnosis fixtures and test-only legacy receipt persistence. Advisory review and
  first park sign nothing; explicit fixture approval of step 1 permits diagnosis/postcondition checks
  and a distinct step-2 park, with no additional request until a separate decision. Missing, failed,
  and digest-mismatched receipts suppress continuation; divergence offers only a re-plan card. The
  fixture denies step 2 and preserves step 1's receipt. It proves neither real worker acceptance nor
  gateway authentication. The live leg remains single-proposal/deny-only, with no receipt-injection
  or auto-approval bypass. Live two-step design/acceptance remains open. Latest agent suite: 2122
  tests / 32 subtests; local script: 29 tests. Four-point mapping and evidence limits are in `tasks.md`.

## Sequencing And Dependencies

1. **Stage 1 — correlation contract (R-4)** — additive optional plan fields on the confirmation
   card's two projections (`agent-stream-event` v14 → v15 + the `agent-session` durable card) +
   agent-platform/gateway model lockstep + a byte-freeze guard on `execution-request`. Depends on
   nothing; the safe foundation.
2. **Stage 2 — plan state + synthesis (R-1)** — the `RemediationPlan` kernel state, the
   source hierarchy, the free-form guardrail package, and both knobs (`..._MAX_STEPS`,
   `..._FREEFORM_ENABLED`). Depends on Stage 1 (the plan-id shape aligns with the contract).
3. **Stage 3 — the just-in-time step loop (R-2, R-3, R-5, R-6)** — stage step 1 → on approved
   execution re-diagnose → stage step k+1; the per-step role axis; abort/expiry; the re-plan-on-
   divergence dialogue. Depends on Stages 1–2.
4. **Stage 4 — stage splitting (R-9)** — the over-cap clarification + cumulative-context review +
   forced re-plan boundaries. Depends on Stage 3.
5. **Stage 5 — audit reconstructability (R-7)** — additive plan correlation in the existing detail
   payloads; the six-emitter parity family stays green. Depends on Stage 3.
6. **Stage 6 — portal step context (R-8)** — the "Step i of N" line on the card + inbox. Depends on
   Stages 1 and 3.
7. **Stage 7 — skill-draft graduation (R-10)** — the plan-serialization assembler, the reused
   preview, the **one** new policy action, the **one additive** audit event value + parity-guard
   update. Depends on Stage 2 (the serialized plan) and reuses the delivered SPEC-044/045/057 flow.
8. **Stage 8 — evidence + docs (R-11)** — the four-point-gate mapping, the scenario suite, the
   extended gated live-check, and living-doc reconciliation. Depends on all.

## Test Strategy

- **unit / scenario tests:** a plan-bearing remediation turn parks **exactly one** card (step 1) with
  additive plan context and keeps the rest as kernel-side state; a free-form step naming a
  non-admitted tool / lacking a post-condition / composed on a degraded diagnosis fails closed with
  **zero** parks; with the free-form knob off only the declared single-step fallback composes (never multi-step); a two-step plan
  re-diagnoses after a mocked step-1 receipt and stages step 2 as a **new** confirmation id; a
  poisoned post-condition parks nothing until a re-plan clarification is accepted, then stages under
  a **new** plan id with the old slot untouched; a step naming a tool the bound role may not stage
  fails closed at that step (prior steps unaffected); card-dismiss / chat-abort / TTL expiry clear
  plan state and emit no further staging; a non-remediation turn and a single-proposal remediation
  turn are **byte-identical** to v0.62.x; over-cap synthesis splits into stages with the cumulative
  summary present (a payload without it fails); graduation exposes "Save as skill draft" to the owner
  only (a non-owner gets the audited 403), Discard leaves no artifact, and publish reproduces the
  plan's tool sequence.
- **contract tests:** the `agent-stream-event` v15 + `agent-session` durable-card plan fields pinned
  **optional** (a v0.62.x-shaped card/frame still validates); `execution-request` **byte-unchanged**
  (byte-freeze); the audit `event_type` enum grows by exactly the **one** additive value (R-10) with
  the emitter-parity + contract-parity suites green; packaged-consumer parity green; no `agent_role`
  on any wire field.
- **policy tests:** `validate-policy` + `validate-policy-scenarios` green with the new
  `remediation:skill_draft` action in the bundle vocabulary; the per-step `agent_roles_any` rule
  enforced at each staging seam; the four bundle replicas stay byte-identical; the self-approval block
  + the `executor`→**distinct-human** disjointness hold per step.
- **portal tests:** rendered-DOM — a plan-step card shows the "Step i of N" line + summary; a
  field-less card is DOM-identical to v0.62.x; the graduation preview reuse; portal suite +
  typecheck/build green.
- **e2e:** the gated live-check drives one authorized two-step plan asserting park → **zero** dispatch
  → re-diagnose → park → **zero** dispatch → **no** auto-approval (mocked leg collected by
  `make test`; live leg an explicit operator step).
- **aggregate:** root `make verify` green across every leg (incl. `validate-version`,
  `validate-policy`, `validate-policy-scenarios`, the emitter-parity + contract-parity checks,
  `portal-test`, and the SPEC-063 `execution-failure-test` campaign).

## Rollout And Migration

- **deployment / configuration:** **two** GitOps-pinned knobs —
  `AGENT_REMEDIATION_PLAN_MAX_STEPS` (default **3**, hard cap **5**, with a startup guard rejecting a
  cap-violating value, the SPEC-064 precedent) and `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` (default
  **off** in the base overlay, **on** in dev-k8s for validation; the SPEC-072 flag-transparency
  posture). Both are overlay-rendered and documented in `configuration-reference.md`. The plan path
  reuses the delivered `AGENT_ORCHESTRATION_MAX_STEPS` and the `PLATFORM_GATEWAY_*_TIMEOUT_SECONDS`
  budgets; no new worker, gate, or dispatch budget.
- **migration:** R-4/R-6 persist additive confirmation correlation (`plan_id`, step index/count,
  summary), not a serialized plan or resumable cursor. Existing rows default to "no plan" and render
  as v0.62.x. R-10 export-only snapshot retention is **landed** in the existing durable session
  backends (additive `plan_exports`; existing sessions default to none) and never recovers execution
  authority. The R-10 additive audit `event_type` (`remediation_skill_draft_generated`) is appended
  with the closed-enum drift guards updated in lockstep to **24** (no rewrite of existing audit rows).
- **backward compatibility:** the additive confirmation fields are optional, so a deployment that
  never synthesizes a plan behaves exactly as v0.62.x — the unscoped single-agent chat path and the
  single-proposal remediation path are **byte-identical**; `/api/v2/diagnose` + `/api/v2/remediate`
  are unchanged; the `agent-stream-event` v15 / `agent-session` bumps are additive (older clients
  ignore the optional plan fields); `execution-request` is byte-unchanged.
- **rollback approach:** both knobs off (`..._FREEFORM_ENABLED=false` collapses free-form composition;
  a plan that never exceeds one step is indistinguishable from the R1 single-proposal path). Because
  the entire mutation path is reused, rollback returns the platform to the v0.62.x posture with no
  schema or data effect; the additive migration needs no rollback.
- **autonomy safety:** every step **always** parks on HITL for a **distinct human**; nothing
  dispatches without approval and the SPEC-030 self-approval block is unchanged per step (ADR-0017
  Decision-2 ceiling; ADR-0007 one-gate-per-mutating-flow; ADR-0011 no composite approval). The
  advisory / re-plan / stage-splitting clarifications are **read-only** (SPEC-080) and never authorize
  dispatch. Autonomous resolve (R3) stays deferred behind the unmet Decision-2 revisit trigger.
