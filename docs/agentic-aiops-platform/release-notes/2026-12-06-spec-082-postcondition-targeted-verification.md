# Postcondition-Targeted Step Verification (v0.64.0)

Date: 2026-12-06

A feature release delivering **SPEC-082 postcondition-targeted step
verification**. SPEC-081 established multi-step remediation plans and, at its R-2,
a between-step verification seam: after a step's approved execution the runtime
re-diagnoses and grades the step's declared postcondition before staging the next
step. That seam was correct but graded against the **generic** profile
re-diagnosis, so a postcondition the profile does not happen to surface could fail
closed *spuriously* — a successful action halted merely because the generic
diagnosis did not mention it. This release makes the seam **postcondition-targeted**
by adding a bounded, read-only, postcondition-scoped probe whose evidence is graded
alongside the generic re-diagnosis. The probe is additive and flag-gated: with the
flag off (the shipped default) the plan-staging **verdict** is byte-identical to
v0.63.0 (the generic-only grading path). R-4 observability — the
`post_execution_verification` audit phase and the Option-C refusal log — is
always-on and additive, so the audit/log stream gains those entries regardless of
the flag.

## The gap it closes

Plans stay **mutating-only** — reads belong to diagnosis and to post-action
verification, not to the human-approved plan. Keeping reads out of plans preserves
SPEC-081's clean HITL unit ("one confirmation card = one mutation") and its
non-self-certification posture (the agent never verifies with the same call it
mutated with). The verification already existed as the R-2 seam; the only gap was
that it was not aimed at the specific condition the step declared.

## The capability

On the resume/chain path, once an approved step's execution completes and the
shared-budget headroom remains, the seam runs **one** additional read-only
`diagnostician` turn — `observe_step_postcondition`, over a derived
`::orch::postcheck::probe` sub-session, riding the **same** delegated token and the
existing `reply_text(read_only=True)` seam, dispatching nothing. Its prompt is
composed from the executed step's *declared* fields (`intent` / `tool_name` /
`expected_postcondition`) — the structured step record, not raw plan narrative.
On the declared-template path those fields come from the published runbook; on
the free-form path they are themselves model-authored, but only after passing the
SPEC-081 R-1 admission guardrails. The probe's
evidence text is appended to the generic re-diagnosis, and
`verify_step_postcondition` grades the postcondition over the **combined**
evidence.

The probe inherits every bounded / no-dispatch / no-park / role-process-local
property of the diagnosis fan-out (ADR-0011 / ADR-0017): it reads only, proposes
nothing, and never widens authority. On any error, timeout, or empty result it
falls back to grading the generic re-diagnosis alone (the v0.63.0 behavior) and is
recorded as unavailable — a probe failure never crashes the chain. Consistent with
the R-2 fail-closed posture (OQ-4), a verdict that **contradicts itself** across
the combined evidence is graded strictly as *not met*: absent clear confirmation,
`met=false`.

## Bounded by the shared budget

The probe is drawn from the **existing** `AGENT_ORCHESTRATION_MAX_STEPS` budget —
no new step-count knob is introduced. When the generic re-diagnosis has already
spent that budget, the probe is **skipped** and the seam grades the generic
diagnosis alone (fail-closed verdict preserved). The probe adds at most **one**
read-only billable turn per executed plan step, and only on the resume/chain path
— never during plan synthesis or the initial diagnosis.

## Verification observability (R-4)

- The `post_execution_verification` audit phase now records the verdict, `met`,
  `evidence`, and a `probe_contributed` flag. A not-met verdict audits as
  `outcome="error"` so the fail-closed signal is durable. This rides the **existing
  closed** audit vocabulary — the `chat_completed` `event_type` with a free-form
  `phase` detail — so **no new `event_type`** is introduced and the enum stays
  closed.
- Structured probe **start / result / fallback** logs are emitted. The result log
  records only the evidence **length** (`evidence_chars`), never its text, so a
  probe that surfaces a secret cannot leak it into logs.
- Bundled **Option-C**: when the R-1 free-form guardrail refuses a plan
  (`FreeFormStepRejected`), the agent-service WARNING-logs the stable refusal
  `code` (e.g. `tool_not_admitted`) with the `session_id` and `request_id` at the
  `routes.py` 422 boundary, so a refusal is diagnosable **without re-spending a
  billable call**. The code rides the log **message** (printf-style), not a
  `LogRecord` extra — `configure_logging()` installs `basicConfig`'s default
  formatter, which renders only the message and drops extras, so an earlier
  extra-only form of this log was invisible in the deployed logs; the delivery
  follow-up corrects it and asserts on the rendered message in the unit test.

## Live-check stageable prompt fix (R-5)

The `conversational-remediation-livecheck` `STAGEABLE_MESSAGE` was tightened to
request **exactly one** admitted mutating action (a single `k8s.delete_pod` of one
pod of the healthy `scratch-restart-demo` rehearsal deployment — an approval-only
rehearsal, not a real outage) with an explicit "no separate inspect/list/report step"
instruction, dropping the earlier "inspect first / report pod health" preamble; the
park-and-deny behavior and safe cleanup are unchanged, and the leg still never
approves or executes a real mutation.

**Delivery correction.** This reword is a best-effort prompt tightening only. It
does **not** make the live acceptance leg exercise the tier-2 free-form path, and
the original framing of this section (that it would "demonstrate a clean tier-2
park") was inaccurate. The free-form elicitation turn is **read-only by
construction** — it excludes the mutating toolkit — so regardless of prompt wording
the model can still compose a non-admitted read step, and the mutating-only
`_resolve_admitted_tools` admission then refuses the **whole** plan with
`tool_not_admitted` (a bounded 422). That refusal is **expected** SPEC-081 R-1
fail-closed behavior (v0.63.0's release note documents it), not a defect this
release removes, and R-2 explicitly kept the admission / plan-synthesis pipeline
out of SPEC-082's scope. Accordingly — **exactly as at v0.63.0** — the live
delivery gate runs with the free-form knob **off** (the shipped default), proving
the park / zero-dispatch / deny ceiling deterministically on the **tier-3
declared-step** path; the tier-2 free-form ceiling stays proven by the mocked leg
in `make verify`.

## Contract and schema impact

| Surface | Change | Breaking? |
|---|---|---|
| `execution-request` | **Byte-unchanged** | No |
| `agent-stream-event` | **Byte-unchanged** | No |
| Audit `event_type` | **Unchanged** — the verdict reuses `chat_completed` with a `post_execution_verification` phase; enum stays closed | No |
| Plan / card schemas | **Byte-unchanged** — no read step is ever added to a `RemediationPlan` | No |
| Policy | **No change** | No |

## Configuration

| Knob | Default | Notes |
|---|---|---|
| `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED` | `false` | `true` in the dev-k8s source overlay; deployment separately gated. Off falls back to the v0.63.0 generic-only verdict. The probe draws from the existing `AGENT_ORCHESTRATION_MAX_STEPS` budget — no new step-count knob. |

No default flips: the postcondition probe ships **off**.

## Verification

Development verification is complete and green:

- Root `make verify` passed end-to-end — every leg: agent-platform **2190**
  (including `test_conversational_remediation.py` **85** and the
  `test_conversational_remediation_livecheck.py` mocked scenario legs **30**),
  tool-gateway **1085**, platform-gateway **564**, skills-hub **296**, portal
  **622** (44 files) with a clean `tsc && vite build`, policy **169 api / 42
  tools**, version/secret/password-policy validation, the delegated
  custody/runtime/multi-process/edge proofs, and the SPEC-063 execution-failure
  campaign (**797 passed, exit 0**).
- Unit coverage proves the probe combines with the generic diagnosis; probe
  error/empty → fallback; contradiction → fail closed; budget-exhausted → skip;
  no dispatch; flag-off == v0.63.0; the `post_execution_verification` audit
  records `met`/`evidence`/`probe_contributed`; the structured probe logs fire
  (result log carries length, never text); and the Option-C refusal code is
  rendered in the WARNING **message** (asserted on the record's `getMessage()` —
  what survives the deployed formatter, not a dropped extra).

The real-cluster live acceptance — the read-only pre-flight plus the gated,
billable one-turn park-and-deny proof — ran against the deployed v0.64.0 cluster
(image `0.64.0-dev-k8s-aa0aca0e`) as the delivery gate.

### Live acceptance (delivery gate)

**Passed** against the deployed v0.64.0 dev cluster, with no live mutation
dispatched:

- **Read-only pre-flight** — the intent-carrying chat entry is deployed and gated
  on both tiers (agent `POST /api/v2/chat` → 401, gateway `POST /api/v1/chat` →
  401); no model call.
- **Billable one-turn park-and-deny** — run with the free-form knob **off**
  (`AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED=false`, the shipped default) so the
  turn is deterministic on the **tier-3 declared-step** path, mirroring v0.63.0:
  an approver token holding `chat` but not `remediate:stage` was denied **403**
  naming the staging widening (R-3/R-5); the diagnosis-only `servicenow-incident`
  profile failed closed **4xx** (R-2); and one authorized `k8s-pod-degradation`
  turn (`LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN=1`) completed, was
  audited as `chat_completed`, and requested **zero** execution across the whole
  session family — the proposal **parked** for a distinct human (`PARK_PROOF`:
  session `ses-03240fd8…`, `confirm_id ae9e28ec…`, `mutation_calls=1`) with no
  auto-approval, then the throwaway proposal was denied and its session deleted
  (`CLEANUP_PROOF`: `disposed_without_approval=true deleted=true`).

The postcondition probe (R-1) is **not** exercised by this leg — it fires only on
the resume/chain path after an approved step executes, and the live-check never
approves or executes a real mutation. The probe is proven by the unit tests above
and the mocked scenario legs in `make verify`, as is the tier-2 free-form ceiling
(park → zero dispatch → re-diagnose → park); a free-form step that violates the
R-1 guardrail fails closed as a bounded **422** (`tool_not_admitted`), which the
Option-C log now renders diagnosably.
