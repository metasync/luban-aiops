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
alongside the generic re-diagnosis. The change is additive and flag-gated; with the
flag off (the shipped default) the deployed path is byte-identical to v0.63.0.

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
`expected_postcondition`), never from model-authored plan prose. The probe's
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
  (`FreeFormStepRejected`), the agent-service now WARNING-logs the stable refusal
  `code` (e.g. `tool_not_admitted`) with the `session_id` at the `routes.py` 422
  boundary, so a refusal is diagnosable **without re-spending a billable call**.

## Live-check stageable prompt fix (R-5)

While validating v0.63.0, the `conversational-remediation-livecheck` stageable
prompt was found to embed an "inspect first / report pod health" preamble that led
the model to compose a **leading read step**, which the R-1 guardrail correctly
rejected (`tool_not_admitted`, observed as three HTTP 422 refusals) — so the
live-check could not demonstrate a clean tier-2 park. Because this release already
touches the remediation-plan seam and its acceptance live-check, the operator folded
the prompt correction into scope. The `STAGEABLE_MESSAGE` now requests **exactly
one** admitted mutating action (a single `k8s.delete_pod` of the degraded sample-app
pod) with an explicit "no separate inspect/list/report step" instruction; the
park-and-deny behavior and safe cleanup are unchanged, and the leg still never
approves or executes a real mutation.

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
  (result log carries length, never text); and the Option-C refusal code is logged.

The real-cluster live acceptance — the read-only pre-flight plus the gated,
billable one-turn park-and-deny proof that exercises the reworded R-5 prompt —
runs against the deployed v0.64.0 cluster as the delivery gate; its result is
recorded below once executed.

### Live acceptance (delivery gate)

_Pending_ — the gated billable `DRIVE_TURN=1` leg runs only with explicit
operator go-ahead against the deployed v0.64.0 dev cluster. The reworded R-5
prompt is expected to validate the tier-2 plan, park a confirmation card (HTTP
200), and be denied cleanly with zero dispatch and safe cleanup, exactly as
before; the R-1 probe itself is proven by the unit tests above (the live-check
never approves/executes a real mutation, so it does not itself exercise the
probe).
