# SPEC-081: Multi-Step Remediation Plans (N individually-gated proposals over the conversational remediation flow)

## Status

- status: `delivered`
- owner: chi
- created: 2026-11-30
- revised: **2026-12-02** — operator review of the draft resolved **all six Open Questions** by
  operator direction (the SPEC-069 precedent: resolved while `draft`, ratified at approval):
  OQ-1 as the **guardrail package** (runbook-preferred; guarded agent-composed free-form steps;
  advisory SPEC-080 plan-review dialogue; distinct-human per-step approval) **plus plan-anchored
  skill-draft graduation in v1 (R-10)**; OQ-2 with a GitOps-pinned step knob, over-cap
  stage-splitting dialogue, the re-plan-on-divergence loop, and **no hard stage cap in v1**;
  OQ-3…OQ-6 exactly as recommended. The Open Questions list is now **empty**.
- approved: **2026-12-02** — the operator ratified the revised draft (`draft → approved`), so the
  binding [plan](plan.md) / [tasks](tasks.md) are now authored per the
  SPEC-066/069/076/077/078/080 pattern. Approval authorizes implementation to *begin* — **not** to
  merge, commit/push, deploy, or version-bump (each a separate gate). Target version **v0.63.0**
  (a MINOR bump over v0.62.2) is **pinned on this approval**.
- delivered: **2026-12-05 as v0.63.0** — the delivery gate closed: root `make verify` green
  (`VERIFY_EXIT=0`, incl. the SPEC-063 execution-failure campaign **797 passed**), the L3 deep
  security review clean (**0 findings**), and the R-11 real-cluster live acceptance **PASSED** on
  both legs — the read-only pre-flight (both tool tiers gated **401**, zero model call) plus the
  gated billable one-turn park-and-deny (`PAID_EXIT=0`, exactly one pending mutating card,
  `mutation_calls=1`, **zero** dispatch, throwaway proposal/session disposed without approval). A
  free-form-refusal defect the live gate surfaced (an uncaught `FreeFormStepRejected` leaking as a
  500/502) was fixed to a graceful fail-closed at the HTTP boundary (JSON **422** / bounded SSE
  refusal narrative). Committed, annotated-tagged `v0.63.0`, and pushed.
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
  SPEC-070…078 release-train pattern; **pinned on approval 2026-12-02**.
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

## Implementation Progress (2026-12-05; live delivery gate closed)

R-1–R-10 are implemented locally with development coverage, including advisory review, individually
gated execution, cumulative stage splitting, audit reconstruction, live/durable portal context, and
the R-10 owner-gated plan-draft export plus published-template preference. Terminal plans are
retained as bounded, redacted, **export-only** snapshots in the **existing** durable session backends
(no new table); a retained snapshot is historical export material — never a resumable cursor or
execution authority — so the ratified process-local execution cursor is unchanged. The earlier R-3
worker-proof blocker is superseded: both selected worker/Postgres cases passed and fresh processes
recover completed receipts and the audit chain.

Latest development suites (this increment): agent-platform **2182 passed, 32 subtests**; skills-hub
**296 passed, 103 subtests**; platform-gateway **564 passed, 72 subtests**; audit-service **150
passed**; tool-gateway six-emitter parity **5 passed, 22 subtests**; portal **622 passed (44 files)**
with a clean `tsc --noEmit && vite build`; `validate-policy` **25 rules** and
`validate-policy-scenarios` **169 API / 42 tools**; the closed audit `event_type` enum is **24**. The
default local live-check passes **30 tests** (mocked-I/O pipeline scenarios plus real-route two-step
receipt/postcondition cases with test-only receipts). [tasks.md](tasks.md) records exact evidence
boundaries. These are development proofs against deterministic fixtures, fake/in-memory drivers, and
mocked upstreams — **not** live or release acceptance.

R-11's local check, four-point mapping, and configuration reference are updated. Root `make verify`
passes end-to-end in a single invocation (`VERIFY_EXIT=0`), including the SPEC-063
execution-failure campaign (**797 passed**), re-confirmed after the delivery fix below. The
delivery docs are written — a `0.63.0` `CHANGELOG.md` entry and the dated release note
[`2026-12-05-spec-081-multi-step-remediation-plans.md`](../../agentic-aiops-platform/release-notes/2026-12-05-spec-081-multi-step-remediation-plans.md)
— and the version lockstep is bumped to **v0.63.0** across all 27 surfaces (`make validate-version`
green; `uv.lock` self-versions refreshed with no third-party collision).

The delivery gate is now **closed**. v0.63.0 was built and deployed to the dev cluster and the
real-cluster live acceptance **PASSED** on both legs: the `--live` read-only pre-flight (both
tool tiers gated **401**, zero model call) and the gated, billable one-turn park-and-deny proof
(`PAID_EXIT=0`; `PARK_PROOF` staged exactly one pending mutating card with `mutation_calls=1`,
**zero** dispatch, and `CLEANUP_PROOF` disposed the throwaway proposal/session without approval).

The first billable attempt — run with the free-form multi-step knob **ON** against the real model —
surfaced a genuine defect: the guardrail correctly refused a step naming a non-admitted tool
(`FreeFormStepRejected("tool_not_admitted")`), but the exception was uncaught at the HTTP boundary
and leaked as a **502**. Fixed by converting the refusal to a graceful **fail-closed** at the
boundary — the JSON `chat` route returns **422** (`remediation plan refused: …`) and the two SSE
routes (`chat_stream`, `replan`) project a bounded refusal narrative via `fallback_stream`
(`PLAN_REFUSED_NARRATIVE`) — plus two regression tests (agent-platform 2180 → **2182 passed**);
the orchestration-layer propagation contract is unchanged. The deterministic park-and-deny proof
then ran on the shipped-default free-form-knob **OFF** declared-step path; free-form multi-step
stays covered by the green mocked leg. The dev-k8s source overlay knob is restored to `true`
(the running cluster remains at the accepted knob-off config until the next `make deploy`). What
remains is the release commit, the annotated `v0.63.0` tag, and the push.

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

A remediation-intent turn may synthesize an ordered **plan** (bounded step count, GitOps-pinned
knob) from the diagnosed state and the step-source hierarchy of R-1 — guarded agent-composed
free-form steps for a **stageable** profile (the v1 multi-step source, superseding the single
declared step), with the single runbook-declared step as the tier-3 fallback.
**Only step 1 parks.** When a distinct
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

### R-1: A bounded plan proposal from a remediation-intent turn (guarded free-form for stageable profiles, declared single-step fallback)

A remediation-intent chat turn (the delivered SPEC-078 entry, unchanged) may synthesize an
**ordered plan** of 2..N step proposals. Plan steps come from a **source hierarchy** (operator
direction 2026-12-02; **grounding correction 2026-12-03, approved**): tier 1 is a **published
MULTI-step template** — `remediation_shape` is a single string and widening it to a declared ordered
template is a Non-Goal, so R-10 realizes tier 1 instead as a *published* `remediation_plan` template
(a knowledge skill looked up by exact profile through skills-hub and preferred only when a read-only
applicability check admits it), never by widening `remediation_shape`. Absent an admitted published
template, the multi-step source is **agent-composed free-form steps** (tier 2), admitted **only** for
a **stageable** profile (`remediation_shape` present) and **only under the
guardrail package**: every free-form step is a **single existing policy-admitted tool call**
(deny-by-default allowlist) with a bounded argument schema — no scripts, no opaque-expression
actions — **and** carries a **declared expected post-condition**, **and** free-form composition runs
only on a **complete (non-degraded)** SPEC-076 diagnosis (a partial diagnosis may still drive the
declared single-step fallback, which states its own preconditions). When the knob is on and
candidates compose for a stageable profile, the free-form plan **supersedes** the single declared
step (a single declared shape is not a suitable multi-step template); the **single runbook-declared
step** is the **tier-3 fallback** — byte-identical to the R1 single-proposal path — when no free-form
plan composes (knob off, or no candidates). Free-form composition is additionally gated by the
GitOps-pinned knob `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` (default off in the base overlay,
enabled in dev-k8s for validation; SPEC-072 flag transparency). A **diagnosis-only** profile
(`remediation_shape is None`) **never** gains a mutating step and fails closed even with the knob on
and candidates present (Non-Goal). Before step 1 parks, the composed plan is presented in an
**advisory** SPEC-080 clarification turn (revise / reorder / abort dialogue); a clarification answer
**never** authorizes dispatch — per-step approval remains the SPEC-020/030/031 confirmation by a
**distinct human** (R-3). The plan is a **proposal artifact only**: authoring it dispatches nothing
and parks only step 1. The free-form candidates are elicited in a **separate read-only `executor`
planning turn** that emits the ordered steps as kernel-validated structured output (the SPEC-017 R-2
`response_schema` seam) — it composes a proposal and can never park or dispatch, and each candidate
is still vetted by the guardrail package (operator-ratified 2026-12-03). The deny-by-default
`admitted_tools` allowlist each candidate is vetted against is **derived from the discovered gateway
mutating subset** (`risk_level != "read"`) for the current token — the real deny-by-default edge, so
it needs no separate config and cannot drift, and it fails closed to empty when no gateway is
configured or discovery fails (operator-ratified 2026-12-03, Option 1). A turn that does not request
remediation stays byte-identical to today.

- **Acceptance:** a plan-bearing remediation turn streams one diagnosis narrative and parks
  **exactly one** confirmation card (step 1) carrying additive plan context (step 1 of N + plan
  summary); the remaining steps exist only as kernel-side plan state (assertable in tests), never
  as parked cards; a free-form step naming a non-admitted tool, lacking a declared post-condition,
  or composed on a degraded diagnosis fails closed with **zero** parks; with the free-form knob off
  only the single declared-step fallback composes (never a multi-step plan), and a diagnosis-only
  profile composes nothing even with the knob on and candidates present; advisory review parks no
  mutation, and its owner-only Continue answer stages only step 1 but authorizes no dispatch;
  a non-remediation turn and a single-proposal remediation turn
  are byte-identical to the delivered v0.62.x behavior; the route dispatches nothing.

### R-2: Just-in-time per-step staging with post-execution re-diagnosis

Step k+1 is staged **only** after step k's approved execution completes **and** a fresh SPEC-076
bounded diagnosis against the **post-execution** state confirms the plan's declared expected
post-condition for step k. If the re-diagnosis disagrees (state drifted, step had no effect, new
fault), **nothing further stages** (fail-closed intact) and the turn offers a **re-plan
clarification** carrying the divergence evidence (operator direction 2026-12-02 — the operator's
exec→check→validate→revise loop); an accepted revision produces a **new stage/plan id** with fresh
per-step gates — a parked or approved step is **never** edited in place (immutable single-use claim
fences). No step is ever pre-parked, and no approval obtained for step k authorizes any other step.

- **Acceptance:** scenario test — a two-step plan: approve+execute step 1 (mocked worker receipt)
  → re-diagnosis runs → step 2 parks as a **new** confirmation id with its own gate; a poisoned
  post-condition (re-diagnosis reports the expected state absent) parks **nothing** until a re-plan
  clarification is accepted, then stages under a **new** plan id with the old parked slot untouched;
  at no point do two plan-step cards park simultaneously (the SPEC-080 one-park-per-session guard
  extends to plan steps).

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

### R-4: Additive plan-correlation contract increment (additive stream + durable-card bumps; `execution-request` byte-unchanged)

Plan context rides **additive optional** fields (`plan_id`, `step_index`, `step_count`,
`plan_summary`) on the existing confirmation card, backward-compatible (older clients ignore unknown
fields). **Grounding correction (2026-12-02, approved):** the confirmation card has **no** standalone
"SPEC-031 frame-family" schema — it is projected on **two** lockstep schemas, so both take an
**additive** bump following the `flow_summary`/`approval_kind` precedent: `agent-stream-event.schema.json`
**v14 → v15** (the live `confirmation_request` frame the chat card renders) and `agent-session.schema.json`
(the durable `confirmations[]` card the approver inbox and re-login transcript render from).
`execution-request.schema.json` stays **byte-unchanged** (plan correlation rides audit detail, not the
signed envelope); `agent_role` stays **off every wire field** (SPEC-073 R-3); the phase-6 v2
multi-agent contract remains **not a prerequisite**.

- **Acceptance:** byte-freeze assertion on `execution-request` (unchanged); additive-version
  assertions pin `agent-stream-event` v15 + the `agent-session` durable-card fields as **optional**
  (a v0.62.x-shaped card/frame still validates); a contract-parity test binds the gateway model to
  the v15 schema; packaged-consumer parity tests green; no `agent_role` on any wire field.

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
  the delivered park-expiry path with the plan cleared; abort mints **no** new `event_type` (it
  rides the existing bracket), so the closed enum — now 24 values after R-10's unrelated
  `remediation_skill_draft_generated` addition — is unchanged by abort (drift guard green).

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

### R-9: Over-cap stage splitting with cumulative-context review (no hard stage cap in v1)

When a synthesized plan exceeds `AGENT_REMEDIATION_PLAN_MAX_STEPS`, the kernel does **not** fail
closed: it opens a **stage-splitting clarification** in which the operator reviews stage 1 (≤ cap)
while the remainder is narrated, and each **stage boundary is a forced re-plan point** against a
fresh SPEC-076 diagnosis (operator direction 2026-12-02). Every stage review presents the
**cumulative executed-step summary** so no stage is approved without the whole arc in view; there
is **no hard stage cap in v1** — each boundary already forces re-diagnosis, fresh human review, and
an abort opportunity — and the stage count rides in audit (R-7) for later tuning.

- **Acceptance:** scenario test — a seven-step synthesis with the knob at 3 splits into stage 1 of
  3 via clarification whose payload includes the cumulative summary and the narrated remainder;
  completing stage 1 re-plans stage 2 against a fresh diagnosis with a new stage id; aborting at any
  boundary ends the plan (R-6); a stage review payload without the cumulative summary fails the test.

### R-10: Plan-anchored skill-draft graduation (free-form today, declared tomorrow)

A completed or aborted plan can be converted by its session owner into a **skill draft** through the
delivered SPEC-044/045/057 draft→preview→publish flow verbatim (the SPEC-045 incident-anchored
pattern, re-anchored on the plan): the draft input is the serialized plan (ordered steps with tool
names, bounded arguments, declared post-conditions, and per-step outcomes), the preview offers the
existing rendered/raw toggle + Download .md / Discard, and publishing yields a runbook-declared
template that OQ-1's hierarchy prefers on the next occurrence. Adds **one** new policy action
(`remediation:skill_draft`, dual-gated with the session-owner posture per the SPEC-045 precedent)
and **one additive** audit `event_type` value (`remediation_skill_draft_generated`) with the parity
guards updated; no other audit, contract, or portal-view surface changes.

- **Acceptance:** scenario + rendered-DOM tests — a completed two-step plan exposes "Save as skill
  draft" to the session owner only; the draft preview shows the ordered steps with post-conditions
  and outcomes; Discard leaves no artifact; publish produces a skill whose declared steps reproduce
  the plan's tool sequence; a non-owner gets the structural denial (403 audited); the additive
  event value passes the emitter-parity and contract-parity suites; `validate-policy` green with the
  new action in the bundle vocabulary.

### R-11: Evidence — four-point gate, scenario suite, gated live-check, docs

Record the SPEC-018 four-point-gate mapping for the plan path. Add the R-1…R-10 scenario tests
(including the free-form guardrail fail-closed cases and the skill-draft graduation flow).
Extend the gated `conversational-remediation-livecheck.sh` (mocked leg collected by `make test`)
to drive one authorized two-step plan and assert: step 1 parks with **zero** dispatch, and after a
mocked step-1 receipt the re-diagnosis runs and step 2 parks with **zero** further dispatch and
**no** auto-approval on either gate. Reconcile living docs on delivery: the authorization matrix
(plan steps reuse `remediate:stage`), the configuration reference (the new step-count knob), the
delivery roadmap (R2 promoted/delivered), the spec index, and `CHANGELOG.md`. The configuration
reference gains both knobs (`AGENT_REMEDIATION_PLAN_MAX_STEPS`,
`AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED`).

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
- **In-place operator editing of parked or approved plan steps** — conversational revision
  (advisory clarification, R-1/R-2/R-9) always produces **new** proposals with fresh gates; parked
  and approved steps are immutable (single-use claim fences). A richer plan-editing UX is a named
  candidate for a later increment if operator need appears.
- **Cross-session or cross-operator plans** — a plan lives on one owning chat session.
- **New mutation-path machinery** — no new gate, worker, claim type, dispatch path, or portal
  view; `remediate:stage` is reused per step. The **only** additions are the R-10 graduation
  surface: one policy action (`remediation:skill_draft`, gating a draft, never a mutation) and one
  additive audit `event_type` value.
- **Hand-authoring new runbooks or widening `remediation_shape` to a declared MULTI-step template
  in this spec** — `remediation_shape` stays a single string; the v1 multi-step source is the
  guarded free-form steps of R-1 (which supersede the single declared step for a stageable
  profile), and new declared ordered templates accumulate only through the R-10 graduation flow
  (draft → preview → publish). A diagnosis-only profile never gains a mutating step and still
  fails closed.
- **Adopting any agentscope orchestration surface** (`TeamPipeline`/`GoalPipeline`/`A2AAgent`) —
  kept out by ADR-0017 Decision 5; the plan loop is platform-owned.

## Impact

- products touched: `products/agent-platform` (plan synthesis + guardrail enforcement +
  just-in-time staging + stage splitting + re-plan dialogue + plan-anchored draft assembly),
  `products/operator-portal` (inbox/card step line R-8, stage-review cumulative summary, the
  "Save as skill draft" entry + preview reuse R-10), `products/platform-gateway` (pass-through of
  the additive confirmation fields only), policy bundle (the one new action).
- contracts touched: the confirmation card's two projection schemas — `agent-stream-event` (additive
  v14 → v15) and `agent-session` (additive durable-card fields); **one additive** audit `event_type`
  value (R-10) with parity guards; `execution-request` **byte-unchanged**.
- identity / policy / audit / execution safety impact: no new authority or dispatch path; the
  Decision-2 ceiling and self-approval block apply per step; the advisory clarification never
  authorizes dispatch; audit gains additive correlation detail plus the one draft event value.
- living state docs to update on delivery: authorization matrix, configuration reference,
  delivery roadmap, spec index, `CHANGELOG.md`, dated release note.

## Resolved Open Questions (operator direction 2026-12-02)

> All six draft Open Questions were resolved in the operator's draft review on 2026-12-02 (the
> SPEC-069 precedent: resolved while `draft`, ratified at approval). The open list is **empty**;
> `draft → approved` ratification is the next gate.

- **OQ-1 — Plan source: RESOLVED — source hierarchy with the guardrail package (R-1) plus
  plan-anchored skill-draft graduation in v1 (R-10).** (**Grounding correction 2026-12-03,
  approved:** a runbook-declared MULTI-step template would be preferred whenever a suitable one
  exists, but none ships in v1 — `remediation_shape` is a single string — so the v1 multi-step
  source is **agent-composed free-form steps**, which **supersede** the single declared step for a
  stageable profile; the declared single step is the tier-3 fallback.) Free-form steps are admitted
  only under guardrails: each free-form step is a **single existing policy-admitted tool
  call** with a bounded argument schema (no scripts, no opaque-expression actions), carries a
  **declared expected post-condition** verified by the R-2 re-diagnosis, and composes only on a
  **complete (non-degraded)** SPEC-076 diagnosis — additionally gated by the GitOps-pinned
  `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` knob. The composed plan is reviewed through an
  **advisory** SPEC-080 clarification turn; the clarification is read-only and **never authorizes
  dispatch** — per-step approval by a **distinct human** (SPEC-020/030/031) remains the sole gate.
  Completed/aborted plans graduate into **skill drafts** via the delivered SPEC-044/045/057 flow
  ("free-form today, declared tomorrow"), accumulating runbook knowledge over time.
- **OQ-2 — Step-count bound: RESOLVED — `AGENT_REMEDIATION_PLAN_MAX_STEPS`, default 3, hard cap 5,
  GitOps-pinned** with a startup guard rejecting cap-violating configuration (the SPEC-064 guard
  precedent), overlay-rendered, and documented in the configuration reference. An over-cap synthesis
  does **not** fail closed: it opens a **stage-splitting clarification** (R-9) with cumulative
  executed-step context, each stage boundary is a forced re-plan point against a fresh diagnosis,
  and **no hard stage cap** ships in v1 (stage count rides in audit for later tuning). Divergence
  at a re-diagnosis offers a re-plan clarification producing a **new** plan id — the operator's
  exec→check→validate→revise→repeat loop (R-2).
- **OQ-3 — Staging timing: RESOLVED as recommended — just-in-time with post-execution
  re-diagnosis** (R-2); an approval binds only to the world state the approver saw.
- **OQ-4 — Contract surface: RESOLVED as recommended — additive optional confirmation-card
  fields** (`plan_id`/`step_index`/`step_count`/`plan_summary`, R-4), carried on both projection
  schemas (additive `agent-stream-event` v14 → v15 + the `agent-session` durable card);
  `execution-request` byte-unchanged.
- **OQ-5 — Abort semantics: RESOLVED as recommended — card dismiss + explicit chat abort + TTL
  expiry** reusing the delivered park-expiry path (R-6); all audit through existing event types.
- **OQ-6 — Target version: RESOLVED as recommended — v0.63.0** (MINOR over v0.62.2), pinned only
  on approval per the release-train pattern.

## Changelog

- 2026-11-30: created as `draft` — promotion of the SPEC-078 R2 named fast-follow (trigger: R1
  shipped as v0.60.0 and field-soaked through v0.62.2). Assessment/draft only: no implementation,
  no contract change, no version bump, no deployment; `plan.md` / `tasks.md` authored only on
  `draft → approved` ratification.
- 2026-12-02: **revised draft** — operator review resolved **all six Open Questions** (recorded
  above): R-1 rewritten to the two-tier plan-source hierarchy with the free-form guardrail package
  + `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` knob; R-2 extended with re-plan-on-divergence (new
  plan id, immutable claim fences); R-9 added (over-cap stage splitting, cumulative-context review,
  no hard stage cap in v1); R-10 added (plan-anchored skill-draft graduation — one new policy
  action `remediation:skill_draft` + one additive audit `event_type` value); evidence requirement
  renumbered R-11; Non-Goals and Impact reconciled. Still `draft`; revision is doc-only — no
  implementation, no contract change, no version bump; commit local, push remains a separate gate.
- 2026-12-02: **approved** (`draft → approved`) — the operator ratified the revised draft; the
  binding [plan](plan.md) / [tasks](tasks.md) are authored and target version **v0.63.0** is pinned
  on approval. Approval authorizes implementation to *begin* only — merge, commit/push, deploy, and
  the version bump remain separate gates.
- 2026-12-02: **R-4 grounding correction (post-approval, operator-authorized)** — implementation
  grounding found the confirmation card has no standalone "SPEC-031 frame-family" schema: it is
  projected on `agent-stream-event.schema.json` (live frame) **and** `agent-session.schema.json`
  (durable card). R-8 (inbox **and** live chat card) therefore requires an **additive** bump of both
  (`agent-stream-event` v14 → v15 + the durable card), so the earlier "`agent-stream-event`
  byte-unchanged" claim was corrected; `execution-request` remains byte-unchanged and `agent_role`
  stays off the wire. R-4/Impact/OQ-4, the plan, the tasks, and the index row were reconciled.
- 2026-12-03: **R-1 grounding correction (post-approval, operator-authorized)** — implementation
  grounding found both stageable profiles declare a **single-string** `remediation_shape` and both
  diagnosis-only profiles (`remediation_shape is None`) fail closed at the entry guard, so the
  earlier "declared-template first, free-form only when no suitable template exists" precedence
  could never synthesize a multi-step plan in v1 — and the pre-correction synthesis wrongly composed
  free-form mutating steps for a **diagnosis-only** profile (a latent Non-Goal violation). Corrected
  (operator-ratified): free-form composition is admitted only for a **stageable** profile and,
  when the knob is on with candidates on a complete diagnosis, **supersedes** the single declared
  step; precedence is declared-MULTI-step (none in v1) > free-form-composed > declared-single-step
  (tier-3 fallback); a diagnosis-only profile still fails closed with **zero** mutating steps.
  R-1 heading/body/acceptance, the Non-Goals, and OQ-1 were reconciled.
- 2026-12-03: **R-1 candidate-elicitation mechanism ratified (post-approval)** — grounding found
  R-1 composes the full 2..N plan **upfront** (advisory SPEC-080 review before step 1 parks) while
  the delivered staging seam captures only ONE mutating tool call, and neither the spec nor the
  tasks pinned how the agent's free-form candidates are elicited. Operator-ratified: a **separate
  read-only `executor` planning turn** (`compose_remediation_candidates(...)`) emits the ordered
  candidates as kernel-validated structured output (the SPEC-017 R-2 `response_schema` seam,
  `PLAN_PROPOSAL_SCHEMA`) over a `::orch::planning` sub-session — reusing delivered machinery, adding
  no new tool or wire frame, carrying no mutation authority (`read_only=True`, so it can never park
  or dispatch), and staying knob-gated (default off). The plan (R-1 affected files + chosen approach)
  was reconciled.
- 2026-12-03: **R-1 plan wiring + admitted-tool source landed (Stage 3c, post-approval)** —
  `run_conversational_remediation` now composes the plan end to end: it reads the free-form knob from
  `kernel.settings`, resolves `admitted_tools`, elicits candidates, synthesizes the plan, registers a
  MULTI-step plan in `PLAN_REGISTRY` (R-2), and threads `Step 1 of N` to the step-1 park via
  `plan_step_scope` (R-4) — byte-identical when the knob is off (no discovery, no planning turn, a
  tier-3 single step, nothing registered). Operator-ratified **Option 1** for `admitted_tools`: the
  **discovered gateway mutating subset** (`risk_level != "read"`, the complement of `_filter_read_only`)
  for the token, derived in `_resolve_admitted_tools(...)` — the real deny-by-default edge (the gateway
  `evaluate()` still re-checks each tool per step at dispatch, R-5), needing no separate config and
  unable to drift; it fails closed to empty when no gateway is configured, nothing is discovered, or
  discovery fails. A free-form step 1 shapes the staging prompt so the parked card matches the
  registered plan's step 1; a declared step leaves the R1 prompt byte-identical. The plan (R-1
  affected files + chosen approach) was reconciled.
- 2026-12-03: **R-2 just-in-time step loop core landed (Stage 3d core, post-approval)** — the
  confirm resume stream now chains the plan: after step k's approved execution completes,
  `chain_next_plan_step(...)` (orchestration) re-runs `run_bounded_diagnosis(...)` against the
  post-execution state and confirms step k's declared post-condition via `verify_step_postcondition`
  (ONE read-only `orchestrator` turn over `POSTCONDITION_SCHEMA`, mirroring the R-1 planning turn);
  only on confirmation does it stage step k+1 as a **fresh** park (new confirm id, `Step k+1 of N`
  context via `plan_step_scope`). The confirm endpoint's `_events()` buffers the resume's terminal
  frame and lets step k+1's card **replace** it (the card-as-terminal posture the conversational SSE
  path and the in-resume re-park already use); a natural in-resume re-park ends without a terminal
  frame and is never chained over. `ActivePlan.parked_confirm_id` correlates the just-executed park
  to the plan, so a non-plan confirmation, a knob-off/single-proposal session, or a confirm-id
  mismatch chains nothing (byte-identical to v0.62.x). A **denial** aborts the plan (R-6, no partial
  continuation); the **final** step completing clears it. **Divergence fails closed** — nothing
  further stages, the plan is cleared, and the outcome carries the divergence evidence; the re-plan
  **clarification** dialogue presenting that evidence (and yielding a new plan id on an accepted
  revision) is the immediate follow-on increment. +10 tests (`TestVerifyStepPostcondition`,
  `TestChainNextPlanStep`); full agent-platform suite 2044 passed, 32 subtests.
- 2026-12-03: **R-2 re-plan clarification on divergence landed (Stage 3d follow-on, post-approval)** —
  divergence is no longer silent. When step k's post-condition is not confirmed, `chain_next_plan_step`
  now **retains** the plan as *diverged* (`ActivePlan.diverged` / `divergence_evidence` /
  `replan_confirm_id`; `PlanRegistry.mark_diverged`) and builds a **deterministic, platform-owned**
  re-plan clarification card (`ConfirmationCoordinator.build_replan_clarification_frame`) that carries
  the divergence evidence in the question `context` and offers **Re-plan / Stop**; the card replaces the
  confirm resume's buffered terminal frame (card-as-terminal) and returns `PlanChainOutcome(kind="replan")`.
  Operator-ratified **Approach A**: the card always builds (never model-dependent), so the fail-closed
  halt is never gated on a model choosing to call `AskUser` — this deliberately diverges from the earlier
  "reuse the SPEC-080 clarification *resume* path" wording, because `_resume_clarification` re-drives a
  genuinely agent-parked `AskUser` turn (an `ExternalExecutionResultEvent` keyed to `reply_id`/`tool_calls`)
  which a synthetic park cannot satisfy. The card is answered through the **existing** clarification answer
  endpoint but resumes through a **dedicated** `_replan_events` branch (correlated off `PLAN_REGISTRY`):
  **Stop** clears plan state and ends with a plain terminal message (R-6, no cross-step rollback); an
  **accepted revision** recomposes a **new plan id** via `run_conversational_remediation` on the owner's
  revised direction (fresh diagnosis + fresh per-step gates), superseding the diverged plan — a parked or
  approved step of the old plan is **never** edited in place (immutable single-use claim fences). With HITL
  bridging off the card cannot park, so divergence falls back to the plain fail-closed clear
  (`kind="diverged"`). The re-plan card is **live-only** this increment (no durable record): the in-process
  `PLAN_REGISTRY` correlation the answer needs does not yet survive a restart, so durable re-plan
  persistence rides the abort/expiry increment (R-6). +9 tests (divergence→re-plan card + retained diverged
  plan, diverged-never-chains guard, bridging-off fallback, `build_replan_clarification_frame` ×2,
  `_replan_choice` ×5, and two TestClient answer-route e2e: re-plan→new plan id step-1 card, stop→clears);
  full agent-platform suite 2056 passed, 32 subtests.
- 2026-12-03: **R-5 per-step role axis + policy gate landed (Stage 3e, guard-test increment)** —
  the delivered SPEC-078 in-process SPEC-074 `agent_roles_any` axis and the **unchanged** gateway
  deny-by-default `remediate:stage` evaluation were confirmed to re-run **per step** on the plan path
  with **no new mutation-path code**: both the step-1 composition seam (`run_conversational_remediation`)
  and the step-k+1 chain seam (`chain_next_plan_step`) stage through the single `stage_remediation` seam,
  which binds `EXECUTOR` and calls `_enforce_staging_role_axis()` before any park — so a plan never
  inherits a prior step's authorization and the role stays process-local (off every wire field, SPEC-073
  R-3). `TestPerStepRoleAxisOnPlanPath` drives the full two-step free-form lifecycle and asserts the
  **role-axis evaluation count equals the staged-step count** (2 == 2), that each step stages its **own**
  tool name (step 1 `k8s.restart_deploy`, step 2 `k8s.delete_pod`) so the gateway re-evaluates per step,
  and that no `agent_role` crosses the wire on any step; a scenario test denies the axis at step-2 staging
  and proves it **fails closed at step 2 with step 1 unaffected** (the denial propagates and parks nothing,
  mirroring the single-step posture — the axis is a fail-closed backstop that aborts loudly rather than
  widening); a source-level guard pins both seams to `stage_remediation`. `validate-policy` (24 rules) +
  `validate-policy-scenarios` (163 api + 42 tools scenarios) green with the byte-unchanged bundle. +5
  tests; full agent-platform suite 2061 passed, 32 subtests.
- 2026-12-03: **R-6 abort/expiry clears plan state landed (Stage 3f, post-approval)** — grounding found
  the spec's operator affordances ("card dismiss", "explicit chat abort") are **not** distinct surfaces in
  the delivered code: a parked step card offers only Approve/Deny, there is no chat-abort endpoint (a new
  turn on a live park 409s), and a session delete 409s while a step is parked. The operator ratified a
  **reuse-only mapping** — card-dismiss = Deny (already clears the plan in `chain_next_plan_step`),
  TTL-expiry = `expire_confirmation` (the real gap), chat-abort = session delete (a defensive clear) — with
  **no new endpoint, decision value, or schema**. `expire_confirmation`'s `finally` (the single choke point
  for all three expiry callers) now drops the in-memory plan cursor via `PLAN_REGISTRY.clear` beside the
  existing resolve + `_record_resolution("expired")`, so an expired park aborts the plan identically to a
  deny and a later turn re-plans under a fresh id; `delete_session_route` clears the cursor defensively
  after `forget_session` so a recreated session id can never resume an orphaned plan. Durable plan state
  rides the **existing** SPEC-081 R-4 correlation columns (`plan_id`/`step_index`/`step_count`/
  `plan_summary`): the operator ratified a **trail-only, fail-safe cursor** — the live `ActivePlan` cursor
  stays in-memory (a restart drops it; no step auto-dispatches without its own distinct-human gate), and
  "durable" means the parked step's record resolves to `denied`/`expired` with its plan correlation intact
  (no new table). Abort audits through the **existing** event types (deny→`confirmation_decided`,
  delete→`session_deleted`, expiry→the existing expired record), so the abort path mints **no** new
  `event_type`. R-10 separately adds exactly one value (`remediation_skill_draft_generated`), bringing the
  closed enum to 24 (`test_audit_event_type_enum_adds_only_plan_draft_at_24` green). **Evidence corrected 2026-12-04:**
  the abort-side test pins **one signed request**, one `execution_requested`, and a stored `requested`
  row; step-2 chaining uses mocked post-execution state. It neither runs a worker nor persists a
  completed receipt, so the full R-3 receipt proof remains open. +5 tests (expiry clears the cursor +
  survives an interrupt failure, session
  delete clears the cursor, a later turn registers a fresh plan id, and the abort-side dispatch guard); full
  agent-platform suite 2066 passed, 32 subtests.
- 2026-12-04: **R-1 advisory review landed (Stage 3c2)** — multi-step composition parks a deterministic
  live-only SPEC-080 review before any mutation card. Continue consumes an owner-only single-use
  claim, rechecks current-token discovery and free-form guardrails, and stages only step 1 through
  the existing executor/HITL seam. The gateway rechecks the existing `remediate:stage` action using
  trusted pending metadata; the answer never grants execution approval. Other requests revision or
  reordering under a new plan id and a fresh review, including a revision down to one step; Abort
  stages nothing. Synthetic expiry skips SDK resume and clears the cursor. Single-proposal and
  unscoped paths remain unchanged; contracts, policy bundle, audit enum, and execution envelope are
  unchanged. Lifecycle/safety coverage: 17 new agent-platform tests and 4 new gateway tests.
  Full suites: 2083 agent-platform tests (32 subtests), 559 gateway tests (51 subtests); policy
  validation and both scenario engines green. No browser/live verification or release gate run.
- 2026-12-04: **R-3 guard increment implemented locally; receipt acceptance still open.** A plan park
  must contain exactly one scheduled call matching the server-owned step's tool and arguments;
  empty/batched, stale, changed, and unscheduled proposals fail before any card is registered.
  Plan resume restores executor restrictions, records no reusable browser-flow authority, and
  rejects SDK mutation re-parks outside the chain. Non-plan compatibility and each step's unchanged
  gateway self-approval rule are covered. Full suites: 2097 agent tests (32 subtests), 560 gateway
  tests (53 subtests), 94 non-Docker worker tests (43 subtests); policy checks green.
  The new real-worker/Postgres abort/complete scenarios have **not passed**: fixture development
  failures were followed by an unresponsive Docker prerequisite. Updated fixtures await rerun.
  R-3 remained incomplete at that checkpoint; the later passing evidence below supersedes this
  blocker. No release, browser/live acceptance, commit, push, or deployment occurred.
- 2026-12-04: **R-3/R-7 development proof passed; R-8/R-9 reconciled.** Both selected worker/Postgres
  cases in `20261204T103737Z-4e0cd232fa62` passed: deny step 2 preserves one completed execution;
  independently approve each yields two. Real gateway confirmation-service checks run through an
  in-process adapter; outer route admission/token verification and authenticated audit HTTP ingest
  are outside that probe. Fresh processes recover receipts and reconstruct the directly persisted
  audit envelopes by plan/step ordinals. Agent correlation/audit role stays at call sites; no-card
  staging audits deny and stale gateway ids cannot borrow another park's context. Six-emitter parity
  is green with the unchanged 23-value enum. Splitting, runtime flags/dev source wiring, and portal
  live/durable context tests are complete; both knobs are now in the configuration reference.
- 2026-12-04: **R-11 local two-step check implemented.** The default gated-script leg now drives real
  agent routes, permission ASK, single-call parks, signing, and post-execution diagnosis with a
  test-only legacy receipt fixture. Missing/failed/mismatched receipts and divergent postconditions
  prevent the next mutation park; success yields a fresh step-2 id with no further request or
  automatic approval. The fixture explicitly approves step 1 and denies step 2. No production
  receipt-injection path or live approval was added. Local script: **29 passed**; full agent suite:
  **2122 passed, 32 subtests**. R-10 retention/design and remaining R-11/delivery gates stay open.
- 2026-12-04: **R-10 complete; docs + schema reconciled to shipped behavior.** Bounded export-only
  plan retention landed in the existing durable session backends (≤10/session, ≤64 KiB each, no new
  table, never a resumable cursor); the owner-gated `remediation:skill_draft` export and the
  published `remediation_plan` template preference (tier 1, advisory-reviewed) shipped. The closed
  audit `event_type` enum is now **24** (`remediation_skill_draft_generated`); `skill.schema.json` is
  retitled v4 with the additive proposal-only `remediation_plan` documented; the authorization
  matrix, this spec/plan/tasks, and the orchestration tier comment are reconciled. Verified this
  increment: agent **2180**, skills **296**, gateway **564**, audit **150**, emitter parity **5**,
  portal **622** + clean build, policy **25 rules / 169 api / 42 tools**, local live-check **30**.
  R-11 live two-step and the delivery/release gates stay open (separate gates).
- 2026-12-05: **Delivered as v0.63.0.** The delivery gate closed — root `make verify` green
  (`VERIFY_EXIT=0`, SPEC-063 execution-failure campaign **797 passed**), the L3 deep security review
  clean (**0 findings**), and the R-11 real-cluster live acceptance **PASSED** on both legs (the
  `--live` read-only pre-flight, both tool tiers gated **401** with zero model call; and the gated
  billable one-turn park-and-deny, `PAID_EXIT=0`, exactly one pending mutating card,
  `mutation_calls=1`, **zero** dispatch, throwaway proposal/session disposed without approval). The
  first billable attempt — free-form knob **ON** against the real model — surfaced a genuine defect:
  the guardrail correctly refused a step naming a non-admitted tool (`FreeFormStepRejected`), but the
  exception was uncaught at the HTTP boundary and leaked as a **502**. Fixed to a graceful
  **fail-closed** (JSON `chat` → **422** `remediation plan refused: …`; the two SSE routes project a
  bounded `PLAN_REFUSED_NARRATIVE` via `fallback_stream`) plus two route regressions (agent-platform
  2180 → **2182 passed**); the orchestration-layer propagation contract is unchanged. The
  deterministic park-and-deny proof then ran on the shipped-default free-form-knob **OFF**
  declared-step path; free-form multi-step stays covered by the green mocked leg, and the two-step
  continuation proof rides the `--local` real-route leg (test-only receipts, approve step 1 / deny
  step 2, no auto-approval). v0.63.0 committed (7 split commits), annotated-tagged, and pushed;
  `origin/main` = `1a198200`. The dev-k8s source overlay knob stays `true`; the running cluster
  remains at the accepted knob-off config until the next `make deploy`.
