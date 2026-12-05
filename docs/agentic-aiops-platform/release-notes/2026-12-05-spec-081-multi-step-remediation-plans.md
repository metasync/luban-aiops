# Multi-Step Remediation Plans: N Individually Gated Proposals (v0.63.0)

Date: 2026-12-05

A feature release delivering **SPEC-081 multi-step remediation plans**. A bounded,
human-requested remediation plan can now stage *N* ordered steps through the
conversational turn instead of a single declared step — but a plan is **not** a
batch authorization. It is *N* individually gated proposals: every mutating step
parks for its own independent, distinct-human approval, dispatches nothing on its
own, and never inherits authority from a sibling step. Free-form plan composition
is opt-in behind `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` (default **off**), so
with the flag off every deployed path is unchanged. The release is additive across
the contract layer and introduces no new gate, worker, claim type, dispatch path,
or portal view.

## The capability

When an operator asks a remediation-intent question about a *stageable* profile
(and the free-form knob is on), the turn synthesizes a bounded ordered plan of
guarded steps. Each step must carry complete diagnosis, a discovered **admitted**
tool, bounded arguments, and a declared postcondition before it can park. The plan
is capped by `AGENT_REMEDIATION_PLAN_MAX_STEPS` (default `3`, startup range 1..5);
a longer proposal is not truncated but **split into reviewed stages**, each stage
carrying cumulative executed-step context and a fresh diagnosis at its boundary.

Steps are staged **just-in-time**. Step *i+1* is proposed only after step *i*
returns a receipt and the runtime re-diagnoses, so a plan never pre-commits a
later mutation on the strength of an earlier approval. Both the live chat card and
the durable approver-inbox record render the same `Step i of N — <summary>` line,
sourced from four additive `confirmation_request` fields.

Conversational revision — an advisory clarification, or a deterministic re-plan
offer when the world diverges from the plan — always produces **new** proposals
with **fresh** gates. Parked and approved steps are immutable behind single-use
claim fences; there is no in-place editing of a step that would let an approved
intention drift from what was approved.

## The load-bearing invariant

ADR-0011 forbids composite approval, automatic multi-dispatch, and cross-step
transactions/rollback. SPEC-081 is built to sit **under** that ceiling, not to
test it:

| Forbidden | How the plan path keeps it forbidden |
|---|---|
| Composite / batch approval | Each step parks on its own `remediate:stage` gate; no plan-level approve exists |
| Automatic multi-dispatch | Zero `execution_requested` until a distinct human approves that specific step |
| Reusable cross-step authority | An approval binds one step's signed envelope; it never authorizes a sibling |
| Self-approval | The SPEC-030 distinct-human block is unchanged and applies per step |
| Autonomous resolve (R3) | Still deferred behind the ADR-0017 Decision-2 revisit trigger — unmet, unopened |

Autonomy-ladder framing: this release extends **R2** (approval-gated bounded
action) to a multi-step composition while remaining strictly beneath the R2
ceiling. **R3** (autonomous resolve / auto-dispatch) is untouched.

## Plan-anchored skill-draft graduation (R-10)

A *completed* plan exposes an owner-gated **Save as skill draft** affordance,
gated by the new `remediation:skill_draft` policy action — which gates a *draft*,
never a mutation. It produces a **published** `remediation_plan` template on a
`kind=knowledge` Skill: a profile plus ordered `tool_name`/`arguments`/`intent`/
`expected_postcondition` steps, with argument values **masked**.

The template is proposal-only historical export material. It carries **no**
execution authority and deliberately excludes the executable-flow fields
(`steps`, `sub_skills`, `web_target`, `risk_class`, `flow_intent`) — enforced by a
schema `allOf` conditional so a `remediation_plan` can never smuggle flow
authority into a knowledge skill. Replaying a saved template requires fresh
diagnosis, advisory review, admission, and an independent distinct-human approval
per step; masked arguments require human editing before reuse. A v3 consumer that
ignores `remediation_plan` still ingests the body as grounded guidance, so the
bump is additive.

Terminal plans are retained as bounded, redacted, **export-only** snapshots in the
**existing** durable session backends. No new plan-cursor table is introduced, and
a retained snapshot is never a resumable cursor or execution authority — the
ratified process-local execution cursor is unchanged.

## Contract and schema impact

| Surface | Change | Breaking? |
|---|---|---|
| `agent-stream-event` | **v14 → v15**: optional `plan_id`, `step_index`, `step_count`, `plan_summary` on `confirmation_request` (display/correlation only) | No — older clients ignore the fields |
| `agent-session` | Matching plan fields on the `confirmations[]` card (flow_summary/approval_kind precedent) | No |
| `execution-request` | **Byte-unchanged** — plan fields are never part of `args_digest` nor on the signed envelope | No |
| Skill schema | **v3 → v4**: optional proposal-only `remediation_plan` on `kind=knowledge` | No — additive |
| Audit `event_type` | Closed enum **23 → 24**: adds `remediation_skill_draft_generated` | No — add-only enum |
| Policy | One new action `remediation:skill_draft`; plan steps reuse `remediate:stage` | No |

## Configuration

| Knob | Default | Notes |
|---|---|---|
| `AGENT_REMEDIATION_PLAN_MAX_STEPS` | `3` | Startup range 1..5; longer proposals split into reviewed stages |
| `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` | `false` | `true` in the dev-k8s source overlay; deployment separately gated. Exposed as `remediation_plan_freeform` in `runtime:flags` |

No default flips: free-form plan composition ships **off**.

## Verification

Development verification is complete and green:

- Root `make verify` passed end-to-end in a single invocation (`VERIFY_EXIT=0`) —
  every leg: agent-platform **2180**, tool-gateway **1085**, platform-gateway
  **564**, skills-hub **296**, audit-service **150**, portal **622** (44 files)
  with a clean `tsc && vite build`, policy **25 rules / 169 api / 42 tools**,
  version/secret/password-policy validation, and the SPEC-063 execution-failure
  campaign (**797 passed**).
- The R-11 gated live-check's **mocked** leg (collected by `make test`) asserts
  the two-step ceiling: park → zero dispatch → re-diagnose → park → zero dispatch
  → no auto-approval, with test-only receipts and no live mutation.

The real-cluster live acceptance (the `--live` read-only pre-flight plus the
gated, billable one-turn park-and-deny proof) runs against the deployed v0.63.0
cluster as the delivery gate; its result is recorded below once executed.

### Live acceptance (delivery gate)

**Passed** against the deployed v0.63.0 dev cluster, with no live mutation
dispatched:

- **Read-only pre-flight** — the intent-carrying chat entry is deployed and gated
  on both tiers (agent `POST /api/v2/chat` → 401, gateway `POST /api/v1/chat` →
  401); no model call.
- **Billable one-turn park-and-deny** — run with the free-form knob **off** (the
  shipped default) so the turn is deterministic on the declared-step path: an
  approver token holding `chat` but not `remediate:stage` was denied **403**
  naming the staging widening (R-3/R-5); the diagnosis-only `servicenow-incident`
  profile failed closed **4xx** (R-2); and one authorized `k8s-pod-degradation`
  turn completed, was audited as `chat_completed`, and requested **zero**
  execution — the proposal **parked** for a distinct human (`mutation_calls=1`)
  with no auto-approval, then the throwaway proposal was denied and its session
  deleted (`disposed_without_approval=true deleted=true`).

The free-form multi-step ceiling (park → zero dispatch → re-diagnose → park) is
proven deterministically by the mocked leg in `make verify`. A free-form step that
violates the R-1 guardrail package fails **closed and gracefully**: the whole plan
is refused with zero parks, surfaced as a bounded **422** on the JSON chat route
and a refusal narrative on the SSE routes — never an uncaught error.
