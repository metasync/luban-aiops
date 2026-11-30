# SPEC-081: Multi-Step Remediation Plans (N individually-gated proposals over the conversational remediation flow)

## Status

- status: `draft`
- owner: chi
- created: 2026-11-30
- promoted from: the **named fast-follow** recorded in
  [SPEC-078](../SPEC-078-conversational-agentic-remediation/spec.md) R-6 / Non-Goals ("**R2**
  multi-step remediation plans — a named fast-follow after R1 ships", operator 2026-11-18) and in
  the [agentic-remediation design spike](../../workspace/agentic-remediation-spike.md) §3.3/§8.
  The trigger ("after R1 ships") is **satisfied**: R1 delivered as **v0.60.0** (2026-11-19) and has
  soaked in the field through v0.62.2. This draft carries the ratified boundary verbatim: a plan is
  **N individually-gated proposals** ([ADR-0011](../../adr/0011-composition-carries-no-authority.md)
  — never a composite approval, never an automatic multi-dispatch, never a transaction).
- release slice: the **multi-agent / bounded-autonomy program** — the increment after
  [SPEC-078](../SPEC-078-conversational-agentic-remediation/spec.md) (R1). Proposed target version
  **v0.63.0** (a MINOR bump over v0.62.2 — a new operator-facing capability), per the
  SPEC-070…078 release-train pattern; **pinned only on approval**, not by this draft.
- related ADRs: [ADR-0017](../../adr/0017-bounded-read-only-multi-agent-orchestration.md)
  (**Decision 2** ceiling "every mutation is human-approved" — **unchanged**; **Decision 4**
  role-scoped agents on the same delegated token; **Decision 5** no agentscope orchestration
  surface), [ADR-0011](../../adr/0011-composition-carries-no-authority.md) (a composition carries
  no authority — a plan is N individually-gated proposals, **never a transaction**),
  [ADR-0007](../../adr/0007-browser-flow-single-hitl-gate.md) (one HITL gate per mutating flow —
  per step, the `executor`→**distinct-human**-approver invariant),
  [ADR-0010](../../adr/0010-signed-execution-envelopes-declare-authority-provenance.md) /
  [ADR-0013](../../adr/0013-durable-single-use-execution-claims.md) (provenance + durable
  single-use dispatch — unchanged, per step). **No new ADR is expected**: R2 stays **under** the
  Decision-2 ceiling; the R3 autonomous-resolve revisit trigger remains **unmet and unopened**.

## Summary

Extends the delivered conversational remediation flow (SPEC-078 R1) from a **single** staged
proposal to an ordered **plan** of up to N steps, where each step is staged, approved, executed,
and re-diagnosed **individually** through the exact machinery R1 already ships — so a multi-step
remediation (e.g. restart → verify rollout → re-check saturation) becomes one conversational
intent with N human gates, instead of N operator-re-initiated chat turns with lost context.

## Motivation

- **The problem today:** real remediation runbooks are multi-step, but R1 stages exactly **one**
  proposal per remediation-intent turn. Every subsequent step forces the operator to re-request
  remediation from scratch: the diagnosis is re-derived, the plan context (what step am I on, what
  was already done and by whom) lives only in chat prose, and nothing correlates the steps.
- **The evidence:** SPEC-078 R-6 and Non-Goals record R2 as the **named fast-follow after R1
  ships** (operator 2026-11-18); the spike memo §3.3/§8 ratifies the same boundary. R1 shipped as
  v0.60.0 (2026-11-19) and has been field-soaked through v0.62.2, so the promotion trigger is met.
- **Why now:** every machine R2 needs is already delivered and proven — the SPEC-076 bounded
  diagnosis loop, the SPEC-077 `stage_remediation(...)` seam, the SPEC-078 conversational entry +
  in-process role axis (`FU-076-c`), the SPEC-031 inbox, and the SPEC-037/038/063 signed
  at-most-one-dispatch worker. R2 is a **composition + correlation** increment, not new authority.

## Approach (ratified design basis — SPEC-078 R-6 + spike §3.3)

A remediation-intent turn may synthesize an ordered **plan** (bounded step count, OQ-2) from the
diagnosed state and the skill-declared stageable profile. **Only step 1 parks.** When a distinct
human approves step k and the signed worker executes it, the kernel re-runs the delivered SPEC-076
bounded diagnosis against the **post-execution** state and stages step k+1 as a **fresh,
individually-gated** proposal — just-in-time, so no approval ever binds to a stale world state.
An abort (or park expiry) ends the plan; nothing auto-continues. Plan context (plan id, step
index/count, one-line plan summary) rides **additive optional** fields on the existing
confirmation frame so the inbox can show "step i of N" — every mutation path, gate, worker, claim
type, and the autonomy ceiling stay exactly as delivered.

> Each requirement below preserves SPEC-018's four-point gate, the ADR-0017 Decision-2 ceiling,
> ADR-0011's no-composite-approval rule, and the byte-identical unscoped-single-agent chat path.

## Requirements

### R-1: A bounded plan proposal from a remediation-intent turn

A remediation-intent chat turn (the delivered SPEC-078 entry, unchanged) may synthesize an
**ordered plan** of 2..N step proposals from the diagnosed state plus the skill-declared stageable
profile (`remediation_shape`), each step a fully-formed stageable proposal in its own right. The
plan is a **proposal artifact only**: authoring it dispatches nothing and parks only step 1. A
single-step diagnosis remains the default; a turn that does not request remediation stays
byte-identical to today.

- **Acceptance:** a plan-bearing remediation turn streams one diagnosis narrative and parks
  **exactly one** confirmation card (step 1) carrying additive plan context (step 1 of N + plan
  summary); the remaining steps exist only as kernel-side plan state (assertable in tests), never
  as parked cards; a non-remediation turn and a single-proposal remediation turn are
  byte-identical to the delivered v0.62.x behavior; the route dispatches nothing.

### R-2: Just-in-time per-step staging with post-execution re-diagnosis

Step k+1 is staged **only** after step k's approved execution completes **and** a fresh SPEC-076
bounded diagnosis against the post-execution state confirms the plan's declared expected
post-condition for step k. If the re-diagnosis disagrees (state drifted, step had no effect, new
fault), the plan **fails closed**: no further step stages, and the chat narrates the divergence.
No step is ever pre-parked, and no approval obtained for step k authorizes any other step.

- **Acceptance:** scenario test — a two-step plan: approve+execute step 1 (mocked worker receipt)
  → re-diagnosis runs → step 2 parks as a **new** confirmation id with its own gate; a poisoned
  post-condition (re-diagnosis reports the expected state absent) parks **nothing** and narrates
  the fail-closed divergence; at no point do two plan-step cards park simultaneously (the SPEC-080
  one-park-per-session guard extends to plan steps).

### R-3: N individually-gated proposals — never a composite approval

Each plan step rides the **existing** SPEC-020/030/031 HITL park verbatim: its own confirmation
id, its own SPEC-030 self-approval block, its own distinct-human approver, its own signed
at-most-one-dispatch execution (SPEC-037/038/063). There is **no** plan-level approval, **no**
batch card, **no** automatic multi-dispatch, and **no** transactional rollback across steps
(ADR-0011): an aborted plan leaves completed steps' effects in place, narrated and audited.

- **Acceptance:** a guard test asserts the plan path constructs no composite/batch approval
  artifact and that approving step k mutates only step k's park slot; the stager can never be the
  approver on any step; aborting after step 1 executes leaves step 1's receipt durable and no
  step-2 dispatch ever emitted (`execution_requested` count == 1).

### R-4: Additive plan-correlation contract increment (existing frames otherwise byte-unchanged)

Plan context rides **additive optional** fields (`plan_id`, `step_index`, `step_count`,
`plan_summary`) on the existing confirmation frame only (an additive schema-version bump in the
SPEC-031 frame family, backward-compatible: older clients ignore unknown fields).
`agent-stream-event.schema.json` and `execution-request.schema.json` stay **byte-unchanged**;
`agent_role` stays **off every wire field** (SPEC-073 R-3); the phase-6 v2 multi-agent contract
remains **not a prerequisite**.

- **Acceptance:** byte-freeze assertions on `agent-stream-event` / `execution-request`; a
  contract-parity test pins the additive confirmation fields as optional (a v0.62.x-shaped card
  still validates); packaged-consumer parity tests green; no `agent_role` on any wire field.

### R-5: Per-step role axis and policy gate (the live `FU-076-c` mechanism, per step)

Every step's staging seam re-runs the delivered SPEC-078 in-process SPEC-074 `agent_roles_any`
check **and** the unchanged gateway deny-by-default `remediate:stage` evaluation, per step, on the
step's own tool name — a plan never inherits a prior step's authorization. Role stays in-process
only.

- **Acceptance:** scenario test — a plan whose step 2 names a tool the bound role may not stage
  fails closed at step-2 staging (step 1 unaffected); `validate-policy` +
  `validate-policy-scenarios` green; the role-axis evaluation count equals the staged-step count.

### R-6: Plan abort and expiry (no partial auto-continuation)

The operator may abort a plan between steps either by dismissing the parked step card or by an
explicit chat abort on the owning session; a parked step expiring on the delivered TTL aborts the
plan identically. Abort audits through the **existing** event types (no new `event_type`), and a
subsequent remediation-intent turn on the session starts a **fresh** plan id.

- **Acceptance:** scenario tests for card-dismiss abort and chat-abort: plan state cleared, no
  further staging on later execution completions, audit trail reconstructable; TTL expiry reuses
  the delivered park-expiry path with the plan cleared; the closed 23-value `event_type` enum is
  unchanged (drift guard green).

### R-7: Audit reconstructability of the plan chain

Every plan step's fan-out, staging, approval, and execution events carry the additive plan
correlation (`plan_id` + step index) in their existing detail payloads plus the SPEC-075
`agent_role` dimension, so the full diagnose→plan→step-1→…→step-N chain is reconstructable from
the durable trail and attributable to the same human + delegated token. No new event types.

- **Acceptance:** an audit-reconstruction test assembles the ordered step chain from the durable
  trail by `plan_id`; the six-emitter parity family and contract-parity tests stay green; no new
  `event_type` value appears.

### R-8: Portal surfacing — step context on the existing inbox card (no new view)

The approval inbox and chat confirmation card render the additive plan context as a bounded
"Step i of N — <plan_summary>" line above the existing card body; a card without plan fields
renders exactly as today. No new portal view, route, or permission.

- **Acceptance:** rendered-DOM tests: a plan-step card shows the step line and summary; a
  field-less card is DOM-identical to v0.62.x; the `policy:read`-free inbox path and role gates
  unchanged; portal suite + typecheck/build green.

### R-9: Evidence — four-point gate, scenario suite, gated live-check, docs

Record the SPEC-018 four-point-gate mapping for the plan path. Add the R-1…R-8 scenario tests.
Extend the gated `conversational-remediation-livecheck.sh` (mocked leg collected by `make test`)
to drive one authorized two-step plan and assert: step 1 parks with **zero** dispatch, and after a
mocked step-1 receipt the re-diagnosis runs and step 2 parks with **zero** further dispatch and
**no** auto-approval on either gate. Reconcile living docs on delivery: the authorization matrix
(plan steps reuse `remediate:stage`), the configuration reference (the new step-count knob), the
delivery roadmap (R2 promoted/delivered), the spec index, and `CHANGELOG.md`.

- **Acceptance:** scenario tests green; the gated live-check asserts park → zero dispatch →
  re-diagnose → park → zero dispatch → no auto-approval; root `make verify` green across every
  leg including the SPEC-063 execution-failure campaign; docs reconciled.

## Non-Goals

- **Composite or batch approval, automatic multi-dispatch, cross-step transactions/rollback** —
  forbidden by ADR-0011; a plan is N individually-gated proposals (R-3).
- **Autonomous resolve / auto-dispatch (R3).** Still deferred behind the ADR-0017 Decision-2
  revisit trigger (production-proven bounded diagnosis + a new trust-model ADR); unmet, unopened.
- **Unattended machine-trigger ingestion** (`FU-076`) — plans remain **human-requested**.
- **The phase-6 v2 multi-agent wire contract** — additive confirmation fields only (R-4).
- **Operator plan editing / reordering / step insertion** — v1 steps are accept-or-abort only;
  editing is a named candidate for a later increment if operator need appears.
- **Cross-session or cross-operator plans** — a plan lives on one owning chat session.
- **New mutation-path machinery** — no new gate, worker, claim type, dispatch path, portal view,
  or policy action; `remediate:stage` is reused per step.
- **New runbooks or widening `remediation_shape`** — plans compose the **declared** stageable
  profiles only; diagnosis-only profiles stay diagnosis-only and fail closed.
- **Adopting any agentscope orchestration surface** (`TeamPipeline`/`GoalPipeline`/`A2AAgent`) —
  kept out by ADR-0017 Decision 5; the plan loop is platform-owned.

## Impact

- products touched: `products/agent-platform` (plan synthesis + just-in-time staging in the
  conversational remediation flow), `products/operator-portal` (inbox/card step line, R-8),
  `products/platform-gateway` (pass-through of the additive confirmation fields only).
- contracts touched: the SPEC-031 confirmation frame family (additive optional fields, one
  schema-version bump); `agent-stream-event` / `execution-request` **byte-unchanged**.
- identity / policy / audit / execution safety impact: no new authority, policy action, event
  type, or dispatch path; the Decision-2 ceiling and self-approval block apply per step; audit
  gains additive correlation detail only.
- living state docs to update on delivery: authorization matrix, configuration reference,
  delivery roadmap, spec index, `CHANGELOG.md`, dated release note.

## Open Questions

> Unresolved points that block `approved`; each carries a recommendation for operator ratification.

- **OQ-1 — Plan source:** runbook-declared step templates (the skill's declared stageable profile
  enumerating its ordered steps) vs agent-composed free-form step sequences?
  *Recommended:* **runbook-declared only** — the agent may select and bound-argument-fill declared
  steps but never invent a mutating step; free-form composition is a trust-model question that
  belongs beside R3, not R2.
- **OQ-2 — Step-count bound:** knob name, default, and cap for N?
  *Recommended:* `AGENT_REMEDIATION_PLAN_MAX_STEPS`, default **3**, hard cap **5**, with a startup
  guard rejecting cap-violating configuration (the SPEC-064 guard precedent).
- **OQ-3 — Staging timing:** pre-park all N steps up front vs just-in-time per step (R-2)?
  *Recommended:* **just-in-time with post-execution re-diagnosis** — an approval must bind to the
  world state the approver saw; pre-parked steps would approve stale state.
- **OQ-4 — Contract surface:** where plan context rides (additive confirmation-frame fields vs a
  new frame vs audit-only)? *Recommended:* **additive optional confirmation-frame fields** (R-4) —
  the inbox needs it at render time; audit-only would leave the card context-less and a new frame
  would reopen the phase-6 question.
- **OQ-5 — Abort semantics:** card dismiss, explicit chat abort, or both?
  *Recommended:* **both**, plus TTL expiry reusing the delivered park-expiry path (R-6); all three
  audit through existing event types.
- **OQ-6 — Target version:** v0.63.0? *Recommended:* **v0.63.0** (MINOR over v0.62.2), pinned on
  approval per the release-train pattern.

## Changelog

- 2026-11-30: created as `draft` — promotion of the SPEC-078 R2 named fast-follow (trigger: R1
  shipped as v0.60.0 and field-soaked through v0.62.2). Assessment/draft only: no implementation,
  no contract change, no version bump, no deployment; `plan.md` / `tasks.md` authored only on
  `draft → approved` ratification.
