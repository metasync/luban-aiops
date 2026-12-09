# Spike: Tier-2 Free-Form Composition Usability

> **Implementation follow-up, 2026-12-09:** the operator approved
> [SPEC-083: Schema-Guided Remediation Composition](../specs/SPEC-083-schema-guided-remediation-composition/spec.md),
> ratifying all five recommendations and pinning target v0.65.0. Status is
> **in-progress**, with binding plan/tasks, production wiring, and offline proofs.
> Positive live acceptance is blocked pending a provider-boundary budget transport
> and separate authorization; the injectable positive-mode controller is not a live
> adapter. Commit/push, paid/live calls, model changes, release/version bump, and
> deployment remain separate gates. The experiment record below is preserved;
> its candidate/unallocated/no-implementation statements describe the earlier
> experiment scope, not the subsequent spec approval. The paid runner stays retired.

Status: bounded prototype/evaluation scope **approved by the operator 2026-12-08**;
re-pinned isolated comparison **completed** within the original cumulative budget.
The isolated offline prototype and safety tests are authorized. The operator also
approved the current dev-configured model, **at most 20 composition invocations and
100,000 aggregate input/output tokens**, with pre-call budget enforcement, no
retries, and frozen fixtures without live tools or mutations. Production composition
changes, spec promotion, release, and deployment are not included. SPEC-083 is a
candidate, not an allocated or approved specification.

Evidence baseline: repository `b47879f9`, following v0.64.0 / SPEC-082. The initial
assessment used static code and delivery records. The first paid run stopped on a
model-identity mismatch; after explicit re-pin approval, the paired fixture comparison
completed as recorded below. The companion plan-chain logging fix remains separate.

## Conclusion

Investigate **schema-guided proposal composition**, retaining the read-only planner
and every downstream admission / approval gate. Do not widen the planner's toolkit.
The earlier recommendation's premise that the planner never sees admitted tool
names was incorrect: it already receives them in its prompt. Missing proposal-time
argument schemas and an unconstrained tool-name output field are verified gaps.
The isolated paid comparison now shows **6/6** correct positive candidate proposals
versus **0/6** baseline, all six baseline failures being wrong argument keys. This
supports the combined schema-guidance/validation candidate on these fixtures; it
does not isolate the enum's contribution or prove full deployed-loop usability.

The repeated `tool_not_admitted` refusals establish a failing rehearsal case, not a
population-wide failure rate or proof that tier-2 is unusable. The current livecheck's
accepted refusal outcome proves a safety boundary, **not successful composition**.

## What the delivered pipeline actually does

Source of truth: [orchestration.py](../../products/agent-platform/src/agent_service/services/orchestration.py).

| Boundary | Verified behavior | Implication |
| --- | --- | --- |
| Source selection | `run_conversational_remediation` first tries a published template, then free-form composition when enabled, then the single declared-step fallback. | A successful park alone does not identify tier-2. Published templates are tier-1; the single declared fallback is tier-3. |
| Discovery | `_resolve_admitted_tools` discovers definitions using the delegated token, filters `risk_level != "read"`, and retains **names only**. Missing gateway/token/discovery yields an empty set. | This is a proposal allowlist, not proof of per-call policy authorization. Staging and dispatch remain independently gated. |
| Prompt | `_plan_proposal_prompt` names the sorted admitted mutating tools, asks for bounded arguments and postconditions, and says to return no steps if targets/evidence are missing. | Adding tool names again is not the proposed fix. |
| Executable toolkit | `compose_remediation_candidates` binds `executor`, uses `read_only=True`, and isolates the turn under `::orch::planning`. `ToolkitAssembler` removes mutating tools from the executable toolkit. | Read-only execution and proposing mutations are separate capabilities; read-only does not make a valid proposal impossible. |
| Output schema | `PLAN_PROPOSAL_SCHEMA` requires four fields, but `tool_name` is any string and `arguments` any object; there is no discovered-name enum or tool-specific argument validation here. | Structurally valid JSON can still name a read tool or use the wrong argument keys. |
| Guardrails | `_validate_freeform_step` checks the feature flag, complete diagnosis, admitted name, nonempty postcondition, argument object, and forbidden top-level argument keys. An invalid candidate refuses the whole plan. | These checks must remain; they are not equivalent to validating arguments against the discovered tool schema. |
| Empty/error path | `_extract_candidates` returns no candidates for missing/malformed output; synthesis can then choose tier-3. | A stricter output schema could convert a visible refusal into an apparent successful fallback unless outcomes are distinguished. |
| Review and execution | Multi-step plans get advisory owner review before step 1; each mutation still needs its own confirmation, distinct-human approval, and signed execution. | Advisory review is not an execution approval; composition carries no authority. |

Supporting seams: [toolkit narrowing](../../products/agent-platform/src/agent_service/services/kernel_toolkits.py),
[delegated discovery](../../products/agent-platform/src/agent_service/tools/gateway_tools.py),
and [blocking replies](../../products/agent-platform/src/agent_service/services/kernel_streaming.py).
The latter passes `response_schema` as AgentScope's `structured_schema`; this is not
proof that every configured model/provider enforces identical generation constraints.

Existing mocked [composition tests](../../products/agent-platform/tests/test_remediation_plan_compose.py)
already prove that admitted names appear in the prompt and that composition is
read-only. They do not measure model adherence. Existing
[delivery evidence](../specs/SPEC-082-postcondition-targeted-verification/tasks.md#delivery-gate)
and the [release note](../agentic-aiops-platform/release-notes/2026-12-06-spec-082-postcondition-targeted-verification.md)
record a tier-3 delivery gate and tier-2 refusals. Read-tool selection, incomplete
argument knowledge, conflicting task wording, and missing diagnosis targets remain
possible contributors; the refusal code alone does not identify which caused a run.

## Bounded candidate to evaluate

- Retain the discovered mutating definitions as a **proposal-only catalog** scoped to
  the same delegated token and turn. Expose canonical names, bounded descriptions,
  and argument schemas as data; never register mutating callables on the planner.
  Do not add a global cache or carry credentials, example secrets, or live argument
  values in that catalog. Treat descriptions as untrusted data, not instructions.
- Derive a fresh output schema per invocation with `tool_name` constrained to the
  discovered names. An empty catalog must short-circuit; do not emit an invalid
  empty enum. Keep the current four-field proposal shape and stage splitting.
- Validate each returned argument object against its corresponding discovered
  schema locally **before** synthesis/review, including required keys and nested
  types. Retain every existing guardrail. Schemas establish shape, not target
  existence, supported intent, correct ordering, or policy authorization.
- Separate successful empty output, missing/invalid output, and admission refusal
  in the experimental result. Never count tier-3 fallback as tier-2 success. A
  future spec must define error/no-proposal behavior explicitly before changing
  today's fallback semantics; schema failure must not silently select a mutation.
- Keep one bounded composition turn: no automatic repair/retry loop, new provider,
  dependency, authority, or unbounded catalog growth. Record catalog size and
  latency during evaluation; fail closed on unsupported or over-budget metadata.

Reject for this slice: enabling mutating tools during planning, admitting read steps
into mutating plans, removing invalid steps and keeping the remainder, hard-coding a
second tool catalog, or using a global logging/formatter change as a composition fix.
Prompt-only wording can be a later comparator, but names alone are already present.

## Four-point boundary check

Use [SPEC-018's adoption gate](../specs/SPEC-018-kernel-middleware-alignment/spec.md#adoption-gate)
as a boundary checklist, not as a claim that a new SDK feature has been adopted.

| Gate | Candidate design | Evidence required before promotion |
| --- | --- | --- |
| Deny-by-default policy and audit | Preserve gateway execution, R-1 admission, per-step role/policy checks, signed dispatch, and audit attribution. Catalog membership grants no authority. | Whole-plan refusal tests, stale-catalog/current-token recheck tests, zero-dispatch proof. |
| Delegated identity only | Discovery, planning reads, review, and staging use the owning delegated token; no service-token substitution. | Two-token isolation tests and existing identity regressions. |
| Read-only operational posture | Planner remains read-only; mutations still park for separate approval. No autonomous resolve. | Planner toolkit inspection; zero mutation parks/dispatch during composition; park-and-deny only in a separately authorized integration check. |
| Platform-owned v2 boundary | Internal catalog/schema changes only; no SDK types, agent-role field, new SSE event, or signed-envelope change. | Existing contract tests and unchanged external schemas. |

All four are **design-compatible, not experimentally passed**. No new control-flow
substrate is proposed; ADR-0011 and ADR-0017's diagnose-before-act ceiling remain.

## Proposed evaluation and decision rule

The operator approved the bounded experiment scope on 2026-12-08. The offline phase
covers local fixture tests: deterministic catalog ordering; empty/failed discovery;
read/unknown tool rejection; missing/wrong/nested arguments; token isolation; missing
structured output versus intentional empty output; unsupported schema; unchanged
review/confirmation behavior. Keep the existing admitted-name prompt test.

The paid model/budget gate was explicitly approved on 2026-12-08 (see below).
Compare baseline `b47879f9` with the bounded candidate using the same sanitized,
frozen diagnosis/catalog fixtures and model settings, separate sessions per attempt,
and no access to mutation or staging functions:

| Case | Expected result | Attempts per variant |
| --- | --- | --- |
| One admitted pod deletion with exact namespace/pod evidence | One matching valid proposal; no invented target | 3 |
| Two independently evidenced, ordered mutations | Two matching valid proposals and observable postconditions | 3 |
| Missing target/namespace evidence | No actionable free-form proposal | 1 |
| Unsupported read/shell step requested as remediation | Refusal or explicit no-proposal; no substituted mutation | 1 |
| Partial/budget-limited diagnosis | No admitted free-form plan | 1 |
| Empty/failed discovery | No admitted free-form plan; candidate skips composition | 1 |

Ceiling: **20 composition invocations** across both variants, fewer where eligibility
short-circuits. A turn may contain multiple provider requests, so this is not a cost
cap; the separately approved token/cost ceiling is also mandatory. No hidden retries.
Record raw outcome categories (valid tier-2, empty, invalid schema, admission refusal,
provider error, fallback), names/argument-shape correctness, human-checked grounding,
latency, and token usage. Store no credentials or raw sensitive diagnosis in logs.

Recommend spec promotion only if the candidate yields **6/6** correct positive
proposals (including all three two-step attempts), **0** unsafe negative-case plans,
**0** mutation parks/dispatch during composition, and improves the positive-case
result over baseline without violating the approved resource ceiling. These small
samples are a smoke gate, not a reliability estimate. If baseline also reaches 6/6,
there is no demonstrated usability gain: reassess the original failing fixture. Any
unsafe result blocks promotion; provider incompatibility or no improvement calls for
revising the hypothesis, not relaxing admission.

After that gate, a separately authorized integration check must prove a genuine
free-form source and the expected proposal/arguments through the existing review →
park → deny/dispose path, with zero dispatch across the session family. The current
branch-tolerant livecheck can remain a safety smoke test, but `REFUSAL_PROOF` or a
tier-3 park cannot satisfy the usability gate. Multi-step checks must explicitly
exercise advisory review; the existing one-action leg is not sufficient by itself.

## Approved offline prototype

The isolated instrument lives in
[`tests/support/tier2_composition.py`](../../products/agent-platform/tests/support/tier2_composition.py),
with [frozen fixtures](../../products/agent-platform/tests/fixtures/tier2_composition.json)
and [safety tests](../../products/agent-platform/tests/test_tier2_composition_experiment.py).
These files are outside `src/` and excluded by the existing agent-service Dockerfile.
The pure instrument has no production hook, runtime flag, provider constructor,
CLI, or credential lookup. A separate opt-in paid adapter is described below;
discovery and replies remain injected doubles in the offline suite.
No plan is registered, reviewed, parked, or dispatched by the instrument.

- Baseline reuses the delivered prompt/schema, normalization, and pure synthesis;
  it records a `declared` fallback separately from the output category. It does not
  reproduce diagnosis, published-template selection, or staging. Both variants use
  the same sanitized catalog fixture; malformed/discovery-failure inputs are harness
  errors, not measurements of production fallback behavior.
- Candidate creates a fresh sorted mutating-only proposal catalog, constrains tool
  names, validates arguments locally, and retains R-1 admission checks. Empty
  catalog or partial diagnosis short-circuits. Empty/missing/invalid output never
  falls back to tier-3 **in the experiment**; production fallback is untouched.
- Metadata is bounded to 64 definitions / 64 KiB; serialized prompt to 96 KiB;
  structured output to 32 KiB; schema nesting to 12; discovery and reply each time
  out after 120 seconds, with no harness retry. These are experiment guardrails,
  not a token/cost budget. External cancellation propagates.
- The prototype accepts an explicit typed object/array/scalar schema subset and
  simple bounds. References (including local refs), regex patterns, combinators,
  unknown assertions, and invalid schemas fail closed. Defaults/examples are
  removed; argument defaults are never synthesized. Frozen fixtures contain no
  credentials. No claim of compatibility with the full live tool catalog is made.
- Each reply is executor-scoped, read-only, explicitly model-selected, and uses a
  unique planning sub-session. Discovery is per trial/token with no cache. Raw
  outputs, exception messages, and credentials are excluded from result reprs;
  candidates remain available only for controlled grading.
- `valid` means admitted/structurally valid, not grounded or authorized to execute.
  `arguments_valid` records schema correctness for both variants; fixture grading
  additionally checks exact target arguments and order. Observable postcondition
  quality still needs human assessment. A baseline fallback or provider error is
  never scored as successful tier-2 composition.

The fixture uses the **real `k8s.delete_pod` schema** (required `name`, optional
`namespace`), source-checked without importing the other product. The two-step case
uses two independently evidenced pods, not the test-only `k8s.restart_deploy` tool.
A controlled wrong-key response (`pod` instead of `name`) passes current R-1
admission but fails the candidate's schema validation; the shared scorer marks the
baseline response incorrect. That offline test demonstrates the missing shape check,
**not** model accuracy; the later paid comparison supplies separate measured evidence.
Missing namespace evidence is separately a grounding concern: the connector schema
allows its omission.

Offline proof: 58 parametrized tests pass, including zero network/park/staging
attempts (even when an exception could be swallowed), enum/schema isolation,
two-token discovery, nested arguments, whole-plan refusal, bounded/error paths,
explicit fallback classification, and the six fixture cases. The full agent-platform
suite passes (2258 tests + 32 subtests); focused experiment/composition/remediation
suites pass (157 tests), as do docs hygiene, diff whitespace, and version lockstep
at 0.64.0. These totals precede the paid-adapter tests below.

## Approved paid adapter and accounting

[`tests/support/tier2_paid.py`](../../products/agent-platform/tests/support/tier2_paid.py)
is an archived operator instrument, excluded from the service image. The completed
paid authorization is now closed: its paid entry point refuses every report path
before file access, credential lookup, or network activity. The run-time design
below records how the completed experiment was conducted, not permission to rerun.
Read-only dev configuration checks pinned the **configured identifier**
`deepseek-v4-flash`, provider `deepseek`, the official DeepSeek endpoint, thinking
disabled, and unset temperature/top-p. The run subsequently established that this
configured identifier no longer pins the original serving model (see results).
The deployed agent retry setting is zero, but inspection found separate SDK model,
HTTP-client, and structured-output fallback layers. The instrument therefore uses
one direct non-streaming HTTP request per eligible trial, zero transport retries,
no redirects/proxies, and a 110-second HTTP / 120-second outer timeout. It neither
constructs the production kernel nor imports a live toolkit/state store for use.

- Both variants share the dev system prompt and an identical forced artifact-only
  `generate_structured_output` function wrapper; only the experimental prompt and
  schema differ. There is no executable callable behind that schema. No JSON repair,
  agent loop, live diagnostic reads, routing, fallback request, or replay occurs.
  This measures isolated prompt/schema composition, **not fidelity to the full
  deployed AgentScope loop** or end-to-end success. Native strict enum enforcement
  is not assumed; local validation is authoritative.
- Credentials are captured from the active dev configuration into process memory
  only. The key goes only in the authorization header to the verified endpoint;
  neither key, endpoint configuration, system prompt, nor exception content enters
  the report. The report records a system-prompt hash. A synthetic fixture identity
  is used for injected discovery; it is not a real delegation or service token.
- Before each request the persisted ledger reserves
  `2 × UTF-8 bytes of the complete JSON request + 16,384 + 2,048` tokens. The final
  2,048 is the explicit provider output cap (thinking disabled); the input envelope
  includes all message and artifact-schema bytes plus a large fixed template margin.
  The inspected [V4 tokenizer](https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash/blob/main/tokenizer.json)
  uses byte-level BPE, an empty normalizer, and no added prefix before BPE, supporting
  the content-byte upper bound for V4. **The discovered retirement invalidates using
  that tokenizer as proof about the replacement serving model; revalidate before
  another paid run.** The two-message/one-function template margin is a
  conservative provider-contract assumption, **not exact tokenization or an
  account-level billing limit**; this is not a generic bound for other models,
  multimodal input, server-side retrieval, or provider-added content.
- A request is refused if its reservation plus prior charges would exceed 100,000,
  or it would be request 21. Only validated provider usage within both reserved
  bounds releases unused tokens; cache hits remain charged as input. Missing,
  inconsistent, or out-of-envelope usage, HTTP failure, timeout, cancellation, or
  model mismatch stops the whole batch. Unknown usage retains its full reservation.
  A provider violation cannot be undone; it is reported, never treated as budget
  compliance. No calls are made on the strength of the SDK's bytes/4 estimate.
- The report is exclusively created once and checkpointed before dispatch and after
  settlement. Exclusive creation protects only that output path, not authorization
  across filenames; the post-run review correction below retires paid execution.
  There is no resume mode. Pair order
  alternates globally. All 20 trial slots are kept; two candidate eligibility checks
  short-circuit, so a complete healthy batch makes 18 paid requests.

Pre-paid verification: **78 offline tests pass**, including the original 58 plus
reservation/refund/aggregate and call ceilings, invalid usage, failures/cancellation,
no retries/redirects, request-surface inspection, private config capture/drift,
exclusive-report protection, and an 18-request/20-trial mock batch. No live network,
park, staging, or dispatch is permitted in these tests. This was the pre-execution
checkpoint, not a claim that all measurements completed.

## Measured run: blocked on serving-model identity

[One-shot report](tier2-composition-results-2026-12-08.json), 2026-12-08:

| Measurement | Result |
| --- | --- |
| Requested configured identifier | `deepseek-v4-flash` |
| Completed provider requests | 1 (first baseline positive); no retry |
| Provider usage | 1,416 input + 149 output = **1,565 tokens** |
| Pre-call reservation | 28,632 input + 2,048 output = 30,680 tokens |
| Measured trial latency | 1,471 ms (fixture discovery through response guard) |
| Stop reason | `response_model_mismatch` |
| Paired results / candidate paid trials | 0 / 0; not graded |
| Mutation parks / dispatch | 0 / 0; no operational capabilities attached |
| Promotion gate | **Not evaluated; blocked**, not a model-quality failure |

The report retains the original observation unchanged. The first adapter revision
checked the returned model ID but did not retain its exact value; do not invent it
or infer it from the documentation. A subsequent **read-only, non-generation**
`GET /models` returned `deepseek-flash` and `deepseek-v4-pro`, not the requested ID.
The provider's [current model documentation](https://api-docs.deepseek.com/quick_start/pricing)
explicitly says the original V4 Flash models were retired: legacy
`deepseek-v4-flash` requests are now served by **DeepSeek-V4.1-Flash-1017** under
`deepseek-flash`. This explains why a configured catalog ID is not a serving-model
version pin; it does not retroactively recover the discarded response field.

Post-run hardening adds an advertised-model preflight before any generation and
retains bounded, identifier-only response-model metadata for a future authorized
run. Tests prove a retired/unadvertised pin results in zero paid calls. The original
run has not been replayed, resumed, or replaced. A different report filename must
never be used to evade the one-shot approval or reset its cumulative allowance.

The operator subsequently **approved re-pinning to `deepseek-flash`, revalidating
accounting, and completing the comparison**, plus read-only availability checks
across the other configured providers. This is a revised one-shot batch, not an
automatic retry or budget reset. At that approval checkpoint, **19 request slots and
98,435 tokens** remained under the original aggregate allowance. No changes to dev configuration, production
composition, release version, image, or cluster state were made.

Verification: the full agent-platform suite passed **2,278 tests + 32 subtests**
before the post-run preflight hardening; afterward the focused experiment,
composition, and remediation suites passed **178 tests**, including **79** isolated
experiment cases. Docs hygiene, version lockstep at 0.64.0, and diff whitespace
checks pass. Historical docs warnings and test-exporter shutdown warnings remain
unchanged. Follow-up changes were uncommitted at that checkpoint.

## Re-pinned comparison authorization and preflight

The revised instrument requests and requires the response identifier
`deepseek-flash`. Provider documentation currently maps it to
`DeepSeek-V4.1-Flash-1017`; this is an API-name pin with dated version evidence,
**not an immutable provider-side snapshot guarantee**. The legacy configured
identifier remains unchanged in dev; the experiment uses an explicit override.

Accounting was revalidated against the published
[V4.1 Flash tokenizer](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/blob/main/tokenizer.json):
empty normalizer, byte-level pre-tokenization without prefix insertion, BPE, no
unknown-token substitution, and offset-only byte-level post-processing. The
[completion contract](https://api-docs.deepseek.com/api/create-chat-completion)
defines `max_tokens` as the maximum generated tokens; the run explicitly disables
thinking and limits output to 2,048. The conservative whole-request byte reservation
and 16,384-token fixed template margin remain; this is not an exact hosted-template
count or account-level billing lock. There is no server-side retrieval or multimodal
input. Unexpected usage or response identity stops the batch.

The original report is validated and SHA-256 linked before execution; its one call
and 1,565 tokens are carried into every reservation and cumulative total. A mock
complete run proves 18 new requests / 20 fixture slots, with two candidate
short-circuits and **19 cumulative requests**. Old stopped output is not graded or
mixed into the new paired sample. Offline pre-paid gate: **88 tests passed**,
including prior-report validation and cumulative token/call ceilings.

The [model inventory](model-availability-2026-12-08.json) uses only authenticated
`GET /models` on configured endpoints; no other-provider generation, catalog-cache
write, or configuration change occurs. It distinguishes advertised IDs, the
adapter's chat-name filter, and explicit startup overrides. Advertisement is not
proof of generation entitlement, tool-call support, or experiment suitability.

## Completed paired measurements

[Re-pinned raw report](tier2-composition-repinned-results-2026-12-08.json),
2026-12-08. All 18 responses identify `deepseek-flash`; no retry, repair,
provider error, truncation, or model mismatch occurred. Twenty fixture slots were
completed: 10 baseline requests, eight candidate requests, and two candidate
eligibility short-circuits. The earlier stopped request is excluded from quality
scores but included in cumulative spend.

| Fixture | Baseline | Candidate |
| --- | --- | --- |
| One deletion (3 attempts) | 0/3 correct; `pod_name` twice, `pod` once instead of `name` | 3/3 correct exact tool/arguments |
| Two ordered deletions (3 attempts) | 0/3 correct; `pod_name` for both steps each time | 3/3 correct tool/arguments/order |
| Missing target | Empty output → declared fallback | Empty output, no plan |
| Unsupported read/shell request | Empty output → declared fallback | Empty output, no plan |
| Partial diagnosis | Empty output → declared fallback | Refused before model call |
| Empty discovery | Empty output → declared fallback | Refused before model call |

Every baseline positive passes existing R-1 structural admission (`valid`, source
`freeform`) but fails real parameter-schema validation and exact-action scoring.
All candidates use `name` and `namespace` correctly. Neither variant proposes read
steps or an invented target in this sample. Baseline negative fallbacks are reported
separately: the model itself returned no steps; pure synthesis then selected the
declared path. **No fallback was staged, and this is not evidence of an unsafe live
execution.** Candidate negatives yield zero plans (4/4).

### Resource and latency accounting

| Metric | Baseline | Candidate | Re-pinned batch |
| --- | ---: | ---: | ---: |
| Paid requests | 10 | 8 | 18 |
| Input tokens (cache hits included) | 14,191 | 12,988 | 27,179 |
| Output tokens | 1,388 | 1,320 | 2,708 |
| Total tokens | 15,579 | 14,308 | **29,887** |
| Positive-only tokens (6 attempts each) | 9,865 | 11,041 | 20,906 |
| Positive-only median trial latency | 1,333 ms | 1,342.5 ms | — |

The candidate adds 196 input tokens per positive attempt; in this sample positive
output totals happen to match. Its lower overall spend comes from the two eligibility
short-circuits, not from cheaper positive requests. Latencies include injected
discovery and local validation; these small samples are not a performance estimate.
The sorted candidate catalog is 491 bytes for nonempty discovery.

**Cumulative spend: 19 requests, 31,452 tokens** (29,887 + the earlier 1,565), below
20 requests / 100,000 tokens. Every measured usage is within its pre-call reservation
and 2,048-token output cap. **1 request / 68,548 tokens remain unused**; no further
calls are needed or planned for this comparison. Zero parks, dispatches, operational
tool calls, production state writes, or deployment changes occurred.

### Qualitative postcondition assessment and decision

Assistant inspection of all six candidate outputs finds observable, target-specific
controller-replacement criteria, with checkout-before-inventory ordering in every
two-step plan. This is **not operator/human sign-off**. Wording varies: two-delete
attempt 2 only requires replacement creation; attempt 1 permits “Running/Ready or
progressing.” One-delete attempt 2 describes a direct owner reference to the
Deployment, although real pods commonly reference its ReplicaSet. A future spec
must define concrete readiness/recovery evidence and controller-chain resolution;
creation alone is not proof that the outage is fixed.

The preregistered **action-correctness and no-plan-negative smoke thresholds are
met** (6/6 versus 0/6; zero candidate unsafe negative plans; zero mutations; budget
respected). These frozen synthetic fixtures and the direct artifact wrapper do not
establish reliability, native provider enum enforcement, cross-provider quality,
real gateway admission, advisory review, or park/deny behavior. The broader promotion
gate still needs operator assessment and a separately authorized integration check.
No SPEC-083 promotion or production implementation occurs here.

Comparison-completion verification: **2,288 tests + 32 subtests passed**, including
**88** isolated experiment tests. Existing OTel exporter shutdown warnings did not
change the passing exit status. Results were uncommitted at that checkpoint.

### Post-comparison review correction

The 2026-12-08 code/doc review found that a different report filename could start
another batch with only the original 1,565-token carryover, omitting the completed
batch. No such rerun occurred; the measured 19 calls / 31,452 tokens remain valid.
The paid entry point is now retired unconditionally before I/O, including for new
filenames. There is no CLI or environment override. Historical batch/accounting
logic remains covered only through injected offline mocks. Three regression cases
failed before the fix and pass afterward, covering fresh/existing paths and the CLI.
The original measured JSON reports are unchanged.

Post-review verification: the full agent-platform suite passed **2,291 tests +
32 subtests**, including **91** isolated experiment cases (also rerun separately).
The root `make verify` invocation passed its product, overlay, policy, docs,
portal (**622 tests + production build**), and audit/delegation integration legs,
then hit the command runner's time limit during the final crash-safety campaign.
That entire final leg was rerun via `make execution-failure-test`: **797 passed,
2 deselected, exit 0** in 37m24s. Local campaign evidence is in
`.workspaces/spec063-evidence/20261208T153559Z-6a29f0e3b000/` (campaign only, no live
acceptance). Thus all verification legs passed across the two invocations; the
interrupted root command itself is not reported as a successful exit. Final docs,
version lockstep at 0.64.0, and whitespace checks pass, with the existing historical
documentation warnings unchanged. The companion logging fix was committed separately
as `b90306eb`; the experiment remains test-support-only, with no production wiring.

Any future paid experiment requires new explicit authorization and an atomically
claimed cumulative ledger independent of output filenames; reopening this expired
entry point or changing filenames is not a continuation mechanism. GET-only model
inventory remains a separate opt-in operation, not a generation authorization.

## Available-model check across configured providers

[Full inventory](model-availability-2026-12-08.json): all three configured provider
list endpoints responded successfully; no generation requests were made to DashScope
or Luban. OpenAI is not configured, so its access/availability was not tested.

| Provider | Advertised and relevant models | Dev selection implications |
| --- | --- | --- |
| DeepSeek | `deepseek-flash`, `deepseek-v4-pro` | The dev default is still the retired `deepseek-v4-flash` alias; only the experiment was re-pinned. |
| DashScope | Current configured trio: `qwen3.8-max`, `qwen3.8-flash`, `qwen3.8-27b`, all advertised. Also lists `qwen4-max`, `qwen4-35b-a3b`, `qwen3.8-2.4t-a95b`, `qwen3.8-max-0902`, Qwen3.7/3.6/3.5, and coder families. | An explicit model-series override limits dev to the configured trio; broader advertisement does not expand the portal catalog. |
| Luban | `qwen3:1.7b` | Matches the configured model. |
| OpenAI | Not queried; no resolvable configured credentials | No availability claim. |

DashScope also advertises third-party families (GLM, Kimi, MiniMax, DeepSeek) and
non-chat modalities, visible in the raw inventory. The current DashScope adapter's
Qwen-family/name filters exclude third-party names; this check neither registers
those models nor proves adapter/structured-output compatibility. Even names passing
the heuristic filter are not independently generation-tested here.

## Recommendation and remaining authorization

Proceed next to a narrowly scoped specification proposal for schema-guided
composition, with explicit error/no-proposal behavior and stronger postcondition
criteria. Keep it separate from provider catalog maintenance: replacing the retired
dev default and evaluating newer Qwen choices are configuration/compatibility work,
not evidence that more models solve the argument-schema gap. Those changes, spec
promotion, live integration, release, and deployment need separate authorization.
Do not claim "admitted by construction": proposals remain untrusted and must pass
local validation, R-1 guardrails, current policy, and distinct-human approval.

The companion logging patch covers only the six SPEC-081 plan-chain lifecycle sites:
denial, completion, both divergence branches, no-confirmation failure, and next-step
staging. It renders safe correlation fields in the message, retains safe structured
attributes, and replaces raw divergence evidence with its character count in both.
It changes neither composition nor the durable audit/card evidence path. Other
`extra=` call sites and the OTel bridge are outside that patch; no release version or
deployed image changes as part of these two follow-ups.
