# SPEC-083: Schema-Guided Remediation Composition

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-08
- approved: 2026-12-09
- delivered: 2026-12-09 as v0.65.0
- release slice: R4 bounded-action usability follow-up; **v0.65.0**, pinned on approval
- depends on: [SPEC-081](../SPEC-081-multi-step-remediation-plans/spec.md), [SPEC-082](../SPEC-082-postcondition-targeted-verification/spec.md)
- related ADRs: [ADR-0011](../../adr/0011-composition-carries-no-authority.md), [ADR-0017](../../adr/0017-bounded-read-only-multi-agent-orchestration.md)

> **Approved 2026-12-09:** the operator directed implementation of SPEC-083,
> ratifying all five recommendations below. The implementation plan and task list
> follow this approval. Commit/push, version bump, model-configuration changes,
> paid calls, live acceptance, release, and deployment remain separate gates.
> The completed experiment's paid entry point remains retired.
>
> **Implementation status:** production wiring and offline proofs are implemented;
> canonical root `make verify` passed, including all 797 crash-safety cases (exit 0).
> Final verification evidence is recorded in [tasks](tasks.md). The provider-boundary
> budget transport/live adapter is installed and offline-proven (lease +
> retry-pinned model wrapper + deny/dispose-only real-app drive, reachable only via
> an explicit `--authorization <file>`). **Positive live acceptance PASSED
> (2026-12-09, drive r8)** under the separately ratified dev-k8s authorization:
> both the one-step and two-step `freeform` scenarios composed the exact authorized
> targets/order against live crash-looping evidence, traversed owner advisory
> review (two-step), parked for a distinct human, and were DENIED with zero
> execution/approval across the derived-session family; cleanup restored the
> rehearsal workload. Two live-found defects were fixed under separate
> ratifications: the gateway `web.type` description exceeded the 512-character
> catalog contract (whole-catalog fail-closed, fixed at the connector), and the
> reply boundary's blanket prose-literal redaction over-masked the composition's
> structured execution arguments (fixed with a field-aware
> `structured_redactor` projection: internal execution input stays raw — the
> same class as the raw parked payload signing re-reads — while prose fields
> keep the literal guarantee and every display/durable surface masks
> independently, unchanged). **Delivered 2026-12-09 as v0.65.0**: root `make
> verify` green end-to-end (agent-platform 2493 + 32 subtests, tool-gateway
> 1087, portal 622, SPEC-063 campaign 797 passed exit 0), the 27-surface
> lockstep bump, split commits, and the annotated tag landed in the release
> train; the offered L3 deep review (no findings), push, dev-k8s deployment,
> and post-deploy verification are recorded in [tasks](tasks.md).

## Summary

Make opt-in tier-2 free-form remediation proposals use a request-local catalog of
discovered mutation parameter schemas, a discovered-name output enum, and strict
local argument validation before review or staging. An attempted tier-2 path that
produces no usable proposal must end without silently substituting a tier-3
mutation; published-template preference and the free-form-disabled declared path
remain unchanged.

## Motivation

The [composition spike](../../workspace/tier-2-composition-usability-spike.md)
verified that the planner already receives admitted mutating **names**, but not
parameter schemas. Its output schema allows arbitrary tool-name strings and
argument objects. Existing R-1 admission is necessary but does not validate
arguments against the actual tool schema.

The approved isolated comparison on `deepseek-flash` produced **6/6 exact-action
candidate positives versus 0/6 baseline**, plus no candidate plan on all four
negative fixtures. Every baseline positive used `pod_name` or `pod` instead of the
required `name`. Cumulative spend was **19 requests / 31,452 tokens**, including
the initial model-mismatch stop. These frozen synthetic fixtures and direct
artifact-only provider calls demonstrate the combined guidance/validation benefit,
not production-loop reliability, cross-provider compatibility, or human sign-off.
Raw reports remain unchanged; this spec neither repeats nor extends that budget.

Three additional gaps shape this slice:

- Empty/malformed planning output can currently become a declared-step fallback;
  that must not masquerade as successful tier-2 composition.
- Syntactically valid postconditions can mistake replacement creation or
  “progressing” for recovery, or assume a pod directly references its Deployment.
- The current branch-tolerant livecheck accepts refusal or tier-3 parking as safety
  evidence. Neither proves usable schema-guided composition or advisory review.

## Requirements

### R-1: Request-local proposal catalog, not executable authority

For the existing free-form path, discover definitions with the current requester's
own delegated token and retain a bounded, deterministic proposal-only catalog.
Never register a mutating callable on the read-only planner.

Acceptance criteria:

- Require a stageable profile, complete diagnosis, delegated identity, and the
  existing `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED` flag before tier-2 elicitation.
  Partial/budget-limited diagnosis stops tier-2 before a provider request. A
  diagnosis-only profile remains unable to stage mutations.
- Use the existing gateway discovery boundary; accept explicitly classified
  `write`/`admin` tools only. `read` definitions do not enter the proposal catalog.
  Missing/unknown risk metadata, duplicate canonical names, malformed mutation
  schemas, or oversized input fail the whole catalog closed, not a partial subset.
  Read-tool parameter schemas need not conform to the mutation-schema subset.
- Copy and sort by canonical name. Expose only name, bounded description, and
  sanitized parameter schema; no credentials, runtime arguments, examples,
  defaults, or executable callbacks. Treat all catalog text as untrusted data.
- Catalog and validators are local to the attempt; no global cache, cross-token
  reuse, or persistent schema snapshot. Two concurrent callers with disjoint
  discovery must get disjoint name enums and validators.
- Discovery failure, missing identity, or empty mutation catalog causes no
  composition call, no plan registration, no review park, and no mutation park.
  An empty enum is never sent to a provider.
- Catalog membership means discoverability, not per-call policy authorization.
  Existing role checks, policy evaluation, approval, and dispatch remain mandatory.

### R-2: Bounded schema guidance and authoritative local validation

Derive a fresh structured-output schema per attempt and validate the complete
returned artifact locally before any normalization, synthesis, or review. Provider
schema adherence is helpful, never trusted as the validation boundary.

Acceptance criteria:

- Preserve the four proposal fields: `tool_name`, `arguments`, `intent`, and
  `expected_postcondition`. Require all four and reject extra artifact/step fields.
  `tool_name` is an enum of that attempt's catalog names; `arguments` is an object;
  intent and postcondition are nonblank bounded strings. `steps: []` is valid
  no-proposal output, not a plan.
- Include the matching parameter schemas in the proposal prompt as data. Use the
  existing `jsonschema.Draft202012Validator` dependency to validate the artifact
  and each argument object against its own catalog definition. Apply all existing
  SPEC-081 admission checks as additional restrictions.
- Support an explicit Draft 2020-12 subset: single `type` values (`object`, `array`,
  `string`, `integer`, `number`, `boolean`, `null`), `properties`, `required`,
  `items`, boolean/schema `additionalProperties`, `enum`, `const`, string-length,
  numeric minimum/maximum (including exclusive bounds), array-length/uniqueness,
  and object-property-count constraints. The root parameter type must be `object`;
  every schema node must have an explicit supported type and pass schema checking.
- Reject references (local and remote), definitions, regex/pattern/format keywords,
  combinators, conditionals, unknown assertion keywords, and boolean schema nodes
  other than `additionalProperties`. Do not silently weaken an unsupported schema
  or retrieve any referenced resource. Strip known nonassertive annotations
  (`description`, `title`, `default`, `examples`, `$comment`) from parameter schemas;
  retain only the bounded top-level tool description for prompt context.
- Enforce the discovered schema's `additionalProperties` semantics; do not invent
  stricter or looser connector schemas. Never rename `pod`/`pod_name` to `name`,
  coerce types, fill defaults, invent namespace/target values, repair JSON, drop a
  bad step, truncate proposals, or retain the valid subset of an invalid plan.
- Reject non-JSON values, nonfinite numbers, oversized/deep structures, and invalid
  payloads before expensive validation. Bounded traversal precedes copying/schema
  checking; validators never fetch resources. Validation errors expose a stable
  code, not schema fragments, arguments, or raw provider exception text.
- Use these fixed limits (UTF-8 bytes for serialized sizes; characters for text):

  | Surface | Limit |
  | --- | --- |
  | Raw discovery response / definitions | 256 KiB / 256 definitions |
  | Sanitized mutation catalog | 64 tools / 64 KiB |
  | Tool name / description | 128 / 512 characters |
  | Individual parameter schema | 16 KiB |
  | Serialized composition prompt / output artifact | 96 KiB / 32 KiB |
  | Schema or artifact depth / total nodes / entries per collection | 12 / 4,096 / 128 |
  | Candidate steps per elicitation | 5 |
  | Intent / expected postcondition | 512 / 2,048 characters |

- Byte/depth limits apply before and after sanitization, without truncating data
  into apparent validity. They are resource bounds, not token or billing limits.
  The five-proposal bound does not replace `AGENT_REMEDIATION_PLAN_MAX_STEPS`:
  validate all proposals first, then retain existing stage splitting/re-planning
  when the configured stage cap is smaller. Reject more than five, never truncate.

### R-3: Explicit terminal outcomes for attempted tier-2 composition

Keep source selection explicit: tier-1 published template first where currently
eligible; otherwise opt-in tier-2; tier-3 only when free-form is disabled. Entering
the tier-2 eligibility/catalog path counts as an attempt even if no model is called.

Acceptance criteria:

- Represent these outcomes internally without overloading an empty candidate list:

  | Outcome | Required behavior |
  | --- | --- |
  | `valid` | Validate every step; synthesize a `freeform` plan |
  | `no_proposal` | Valid empty list; bounded explanation; zero review/staging |
  | `ineligible` | Partial diagnosis, missing identity, or empty catalog; zero model calls and zero staging |
  | `invalid` | Catalog/output/schema/admission violation; bounded refusal and zero staging |
  | `unavailable` | Discovery/provider failure or deadline expiry; bounded failure and zero staging |

- Every non-`valid` tier-2 result is terminal for that remediation attempt. No
  declared-step substitution, application-level retry/repair loop, automatic model
  switch, template retry after tier-2, or implicit opt-out from free-form to obtain
  a mutation.
- Keep existing valid tier-1 selection and free-form-disabled tier-3 behavior,
  including their existing safety checks. Do not silently impose the new catalog
  subset on published templates as an unrelated compatibility change.
- Use existing assistant/error responses and bounded refusal codes; add no SSE
  frame, HTTP endpoint, or shared schema. Preserve the current 422 admission-error
  mapping where applicable. Internal typed results must preserve existing kernel
  reply unpacking and unrelated callers.
- Keep one read-only `executor` elicitation turn on the derived planning session
  with the same delegated token and the existing model-selection precedence. Do
  not widen its toolkit. Existing admitted read tools remain read-only; their
  availability is not permission to propose read steps in a mutating plan.
- Discovery has a 10-second cap within a 120-second total composition deadline,
  bounded further by any remaining parent deadline. Cancellation propagates and
  cleans up without a fallback or background continuation. Add no outer retry.
  A kernel turn can contain multiple provider requests, including inherited SDK
  structured-output behavior; this requirement does not prove those layers are
  retry-free or establish a one-request cost cap. The live gate must bound/count
  actual requests at the provider boundary and block if its approved no-retry or
  cumulative-spend policy cannot be enforced.

### R-4: Grounded proposals and honest postconditions

The prompt and acceptance fixtures must distinguish shape correctness, target
support, an observable action effect, and service recovery. JSON Schema establishes
only the first; this slice does not introduce a deterministic semantic verifier.

Acceptance criteria:

- Instruct the planner to use targets and ordering supported by the completed
  diagnosis. Missing target/namespace evidence, unsupported read/shell intent, or
  uncertainty produces no proposal, not a substituted mutation. Namespace omission
  being schema-valid for `k8s.delete_pod` does not establish namespace grounding.
- Describe concrete observable postconditions for the intended outcome. For a
  controller-managed pod replacement intended to recover service, replacement
  creation or “Running/Ready or progressing” alone is insufficient: specify the
  evidenced namespace/controller scope and Ready/health evidence appropriate to
  the goal. Do not infer a direct pod-to-Deployment owner reference; resolve the
  Pod → ReplicaSet → Deployment chain only when evidence supports that chain.
- Missing UID/owner-reference/health evidence stays an explicit evidence gap. Do
  not synthesize it, infer ownership from a name prefix, expand connector fields,
  or weaken recovery criteria merely to make a positive fixture pass.
- Fixture grading checks exact tool/arguments/order separately from human review
  of postconditions. Prompt assertions are not represented as enforced semantic
  authorization or proof of recovery.
- Preserve SPEC-082's fail-closed between-step verification. Document that current
  single-step and terminal-step completion do not establish verified business
  recovery; this spec changes neither that verifier scope nor the completion model.

### R-5: Revalidation at existing staging boundaries; no new authority

Use current delegated discovery to revalidate free-form proposals at the existing
review/staging boundaries. Keep plan review advisory and every mutation independently
subject to the delivered approval and signed-execution machinery.

Acceptance criteria:

- Validate before presenting a plan for review. After the owner accepts advisory
  review, rediscover with the current owning token and revalidate all unexecuted
  free-form steps, including the remainder, before staging step 1.
- Before each later free-form staging turn, recheck the selected unexecuted step
  against current discovery and existing guardrails. Single-step free-form plans
  receive the same immediate pre-staging check without requiring a new plan card
  or persistent plan registry entry. An unchanged request-local result can serve
  the immediate no-await validation boundary; never reuse a pre-review catalog
  across a human wait or an intervening execution.
- A removed tool, invalid schema, changed schema rejecting the arguments, disabled
  free-form flag, or unavailable discovery stops staging. Do not repair the plan or
  substitute a tool. Clear consumed review/plan state through the existing cleanup
  path; retries cannot stage the same review twice. Executed history is not replayed.
- Keep existing stage prompts scoped to the selected concrete action. The final
  confirmation card is still the human-visible execution proposal; catalog checks
  are not a new signed binding and cannot claim to authorize an eventual call.
  This slice does not redesign confirmation persistence or before-signing checks.
- Preserve per-step role/policy checks, one park per session, self-approval denial,
  distinct-human approval, signed at-most-one dispatch, deny/dispose cleanup,
  divergence handling, and stage-boundary re-planning. No composite/batch approval,
  automatic approval, or automatic resolve is introduced.

### R-6: Safe evidence and compatibility boundaries

Make composition outcomes diagnosable without logging proposal bodies or creating
new external contracts.

Acceptance criteria:

- Record stable outcome/refusal code, plan source when present, catalog count/byte
  size, elapsed time, and existing session/request correlation. Render safe log
  fields in messages as well as structured attributes; no global formatter change.
- Exclude raw diagnosis, metadata descriptions, schemas, proposed arguments,
  postconditions, provider output, exception messages, and credentials from new
  logs and audit metadata. Reuse the existing redacted evidence path where needed.
- Keep the audit `event_type` enum closed; any composition-phase metadata rides
  existing event types. Existing model/token attribution remains in force.
- Shared `agent-stream-event`, `agent-session`, `execution-request`, skill schemas,
  policy actions, provider catalogs, and version lockstep remain unchanged.
- Reuse the existing opt-in free-form flag with its shipped default off. Do not add
  a new runtime switch, turn it on in GitOps, or repin a deployed model in this slice.

### R-7: Offline proof and separately authorized positive live acceptance

A refusal proves a safety boundary, not usable composition. Delivery needs both the
negative safety matrix and a genuinely positive tier-2 path; existing experiment
results are supporting evidence, not the production acceptance result.

Acceptance criteria:

- Offline tests cover exact real `k8s.delete_pod` arguments; one/two-step positives;
  wrong/missing/nested arguments; read/unknown names; every supported/unsupported
  schema category; extra artifact fields; malformed/missing/empty output; partial
  diagnosis; unsupported intent; bounds/deadlines/cancellation; two-token isolation;
  stale/changed discovery before/after review and between steps; whole-plan refusal;
  no fallback; and existing tier-1/flag-off behavior.
- Stub provider/discovery calls and instrument forbidden network, mutation, review,
  and staging seams so attempts cannot disappear inside caught exceptions. Verify
  zero parks/dispatch during composition itself. Integration doubles separately
  prove advisory review, exact staging prompts/cards, deny/dispose, and no execution.
- Retain the existing branch-tolerant livecheck as a safety smoke test. Add a
  separately gated positive-composition mode with mocked-I/O coverage; never count
  its `REFUSAL_PROOF`, declared fallback, or template source as a positive pass.
- Before a live drive, obtain separate approval naming environment, model/provider,
  exact synthetic targets, total provider-request/token ceilings, time budget,
  retries (none unless explicitly approved), and cleanup. Perform a read-only
  preflight for usable schemas, sufficient target/controller/health evidence,
  flags, distinct approver identity, and the absence of a winning tier-1 template.
  Record compatibility for the entire discovered mutation catalog: one unsupported
  mutation definition blocks this path even if the desired pod tool is compatible.
  If prerequisites are missing, report **blocked**, not passed; do not modify the
  catalog, connectors, live skills, policy, or model selection to force a pass.
- The positive drive must prove **both** a one-step and a two-step `freeform` plan
  through the production entry point, exact expected actions/arguments/order,
  acceptable grounded postconditions, and a first mutation card with the expected
  call. The two-step case must visibly traverse owner advisory review before that
  card. Deny/dispose the card without approving a mutation; no second mutation card
  or execution is allowed. Verify zero execution across every derived session,
  retain sanitized source/audit/card evidence, and clean up all pending parks.
- Native provider schema support is not presumed. An incompatible chosen provider
  is a blocked usability gate with a safe terminal outcome, not license to repair,
  retry, switch models, or weaken local validation. Other-provider comparison is
  a separate budgeted workstream, not a delivery claim of universal compatibility.
- The canonical root `make verify`, focused composition/confirmation regressions,
  contract checks, and documentation/version checks must pass before delivery.
  Report offline validation, paid fixture results, and live acceptance separately.

## Non-Goals

- Autonomous resolve; mutating planner tools; read steps in a mutating plan;
  diagnosis-only profiles gaining mutations; new orchestration or authority paths.
- A universal JSON Schema interpreter, remote reference resolution, schema repair,
  argument coercion/defaulting, or a hard-coded replacement tool registry.
- Template-schema migration; new approval/signature binding or dispatch checks;
  new public endpoints, wire fields, policy actions, or audit event types.
- Connector projection expansion for UID/controller-chain/health evidence;
  deterministic target-grounding validation; terminal/single-step recovery verifier
  redesign. Missing evidence may block positive acceptance and must remain visible.
- Retrying the completed experiment, new paid comparisons, provider catalog/default
  maintenance (including the retired dev `deepseek-v4-flash` alias), default-on
  rollout, release, deployment, or version changes without their separate gates.

## Impact

- Products touched on implementation: agent-platform composition and internal
  discovery/validation seams plus their tests; platform-ops livecheck and its
  mocked-I/O tests. No intended tool-gateway, execution-runtime, or portal behavior
  change; their existing safety/contract regressions remain acceptance gates.
- Primary existing seams: `services/orchestration.py` (source selection, proposal
  prompt/output, review/staging and chaining), `tools/gateway_tools.py` (bounded
  delegated metadata access), and internal kernel reply handling only if required
  to distinguish missing/invalid/unavailable structured output. No SDK types cross
  the platform-owned boundary.
- Contracts touched: **none**. No new dependency; agent-platform already declares
  `jsonschema`. No deployment/configuration changes in this implementation slice.
- Identity/policy/audit/execution: same delegated requester and executor-scoped
  read-only planning; additional proposal checks grant no authority. No expansion
  of ADR-0017's autonomy ceiling or ADR-0011's composition trust model.
- Living docs on delivery: composition/source-hierarchy sections of agent-platform
  README and relevant operator/configuration/testing guides; platform-ops livecheck
  instructions; changelog, spec index, and delivery roadmap. Preserve delivered
  specs/release notes as historical records; use explicit follow-up links.

## Open Questions

None. All five recommendations were ratified by the operator's implementation
instruction on 2026-12-09; the resolved decisions are retained below.

### Resolved decisions (2026-12-09)

1. **Scope and terminal behavior:** recommend R-1–R-3 under the existing opt-in flag,
   including no tier-3 fallback once tier-2 is attempted. Tier-1 and flag-off tier-3
   stay unchanged. This intentional behavior change needs explicit acceptance.
2. **Schema/resource limits:** recommend the explicit subset and fixed bounds in
   R-2, whole-catalog fail-closed on unsupported mutation metadata, and current-token
   revalidation in R-5, with no new dependency or approval/signing redesign. The
   trade-off is lower availability when any discovered mutation schema is unsupported;
   initial compatibility is a preflight gate, not assumed from the one-tool fixture.
3. **Grounding/recovery boundary:** recommend R-4's stronger proposal criteria while
   explicitly retaining the connector-evidence and terminal-verifier limitations.
   Missing evidence blocks the live gate; it is not silently added to this scope.
4. **Acceptance gates:** recommend offline safety plus both positive live scenarios
   in R-7. Spec approval authorizes implementation, not billable/live execution;
   name the model, environment, budget, and cleanup in a later drive authorization.
5. **Release target:** recommend v0.65.0 as the next minor feature slice, pinned only
   on approval and rechecked if release order changes. Keep model maintenance,
   cross-provider testing, commit/push, release, and deployment separately gated.

## Changelog

- 2026-12-09: delivered as v0.65.0. Delivery gate closed: root `make verify`
  green end-to-end (every product suite, portal tests/build, policy/version/
  secret/password validations, delegated proofs, SPEC-063 campaign **797
  passed, exit 0**); a load-surfaced portal vitest teardown race fixed by
  raising the documented scheduler-drain ceiling (3 → 6, test-harness only).
  27-surface lockstep bump verified (validate-version OK; each uv.lock exactly
  one self-version line; all eight frozen SERVICE_VERSION imports 0.65.0).
  Split commits: composition feature, gateway catalog-contract fix, gated
  positive-acceptance machinery, portal drain ceiling, spec/guidance records,
  and the release commit carrying the bump + delivered flips; annotated tag
  `v0.65.0`. The offered L3 deep review returned no findings; push, dev-k8s
  build/deploy (`0.65.0-dev-k8s-eff906d0`), and post-deploy verification
  (pods Ready, all services 0.65.0, portal 200) closed the same day — see
  [tasks](tasks.md).
- 2026-12-09: positive live acceptance PASSED (drive r8, dev-k8s, deny-only,
  zero execution) under the ratified authorization; evidence archived in
  `.workspaces/spec083-r8-evidence/`. Live-found fixes ratified and implemented:
  gateway `web.type` description bounded to the catalog contract; field-aware
  composition structured-output projection (`redact_composition_artifact` via
  the `structured_redactor` reply seam) — internal execution arguments stay
  raw, prose keeps literal masking, all display/durable surfaces mask
  independently. Full agent-platform suite green (2493 passed + 32 subtests).
  Release train (verify, v0.65.0 bump, commits, tag, review, deploy) pending.
- 2026-12-09: implementation in progress; bounded catalog/validation, typed outcomes,
  staging revalidation, requester-token continuity, safe evidence, and offline
  acceptance proofs implemented. The provider-boundary budget transport/live adapter
  is installed and offline-proven; the positive CLI stays blocked without an explicit
  authorization file, and live acceptance still requires separate drive approval.
- 2026-12-09: approved for implementation; all five recommendations ratified,
  target v0.65.0 pinned. Paid/live acceptance and release operations remain gated.
- 2026-12-08: created as `draft` following the authorized isolated comparison and
  code/doc review. Drafting only; five recommendations pending. No production
  composition change, implementation plan/tasks, paid drive, or release authorized.
