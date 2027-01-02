# Release Notes

This folder captures milestone-oriented release notes for the workspace.
The current release and complete release history are authoritative in
[VERSION](../../../VERSION) and [CHANGELOG.md](../../../CHANGELOG.md); not every
release has a standalone milestone note in this folder.

During the current pre-release phase, release notes describe implementation
waves and validation outcomes rather than published product releases.

## Available Notes

- `2027-01-02-spec-090-policy-approvals-inbox.md`
  - minor (v0.72.0) — SPEC-090 policy-center approval inbox: the portal
    operator surface for SPEC-089 approvals. A human-authenticated
    `GET /approvals` list endpoint + `ApprovalStore` list methods (InMemory
    and Postgres parity, no migration) serve the new versioned
    `approval-inbox` envelope; two platform-gateway proxy routes forward the
    caller's human bearer **verbatim** (policy-center stays the sole
    verifier; empty `PLATFORM_GATEWAY_POLICY_CENTER_URL` = fail-closed 503,
    upstream 4xx incl. 409/403 pass through, 5xx/transport → 502); two
    additive `policy_approvals:list`/`decide` bundle rules (approver /
    platform-admin) synced byte-identical to all copies; a distinct portal
    "Policy approvals" view reusing the SPEC-031/087 inbox + race patterns
    (metadata-only cards, TTL countdown, truthful 409). Additive-only
    governance: gateway sha256 diff-pin re-baseline, dev-k8s proxy knob, no
    NetworkPolicy/ingress/Secret/migration change. Zero change to any
    delivered SPEC-089 wire contract or the S5 client. An 11-test RTL UI
    pass caught + fixed a latent antd v6 `Space` deprecation; root
    `make verify` exit 0 (policy-center 134, platform-gateway 573, portal
    639). Deployed to dev-k8s (`0.72.0-dev-k8s-69efa950`); live browser
    walkthrough passed 2027-01-02 (approver inbox + approve/deny + history
    attribution + operator nav denial, audit correlated by request id).
- `2027-01-01-spec-089-policy-center.md`
  - minor (v0.71.0) — SPEC-089 policy-center: the standalone tenth product,
    a central PDP + approval hub for first-party MCP servers (first
    consumer: luban-ci-mcp S5). `POST /policy/evaluate` serves the existing
    policy-decision v2 contract via a lift of platform-gateway's engine
    (three-engine drift harness, A-2 delegated-vocabulary boundary);
    approval create/lookup/decide with human-JWKS decide auth, claim-once,
    TTL-as-authority expiry, and a durable Postgres queue (fail-closed 503,
    never a memory fallback); additive `luban-ci:*` bundle rules;
    cluster-network-only dev-k8s ops with deploy-provisioned secrets and a
    default-off knob; R-6 gateway-unchanged sha256 pins + coarse-guard
    proofs. Pre-release review ship-as-is; three Minor remediations
    recorded. S5 live-acceptance network dependency closed 2027-01-01
    (operator-ratified co-deployment; see the SPEC-089 changelog).
- `2026-12-26-spec-088-ansible-check-mode-preview.md`
  - minor (v0.70.0) — SPEC-088 Ansible check-mode preview: a second typed
    write-tier tool `ansible.check_job_template` bound to the same
    controller launch operation, with the gateway pinning `check_mode`
    (required `const true`, backed by a new generic `const` enforcement in
    the MCP adapter's validation subset, fail-closed `INVALID_PARAMETERS`
    on any other value with zero server contact). Returns plan facts only —
    per-task `would_change`/`ok`/`skipped`/`not_checkable` verdicts plus
    counts, never an applied change or verified success; CHECK MODE named
    in the A-2 card headline; the real launch tool/card byte-identical;
    dev mock check path + mock-only livecheck leg; R-5 park drive passed
    on dev-k8s (distinct-human approval, one signed dispatch, changed=0).
- `2026-12-23-spec-087-review-remediation.md`
  - patch (v0.69.1) — post-release review of the SPEC-087 v0.69.0 train:
    orphan reconciliation now answers the truthful structured 409
    `already_resolved` when a racing within-TTL approve won the claim-once
    write (never a false 410 over an approved record), with a regression
    test; R-1 evidence wording scoped to the shipped memory-behavioral +
    Postgres SQL-shape test shape. No requirement, contract, or authority
    change.
- `2026-12-22-spec-087-approval-lifecycle-consistency.md`
  - minor (v0.69.0) — SPEC-087 approval-lifecycle consistency: past-TTL
    orphaned pending confirmations reconcile to `expired` on inbox load
    (claim-once, both backends) and stale confirms answer 410 instead of an
    opaque 404; the confirm-bridge action is batch-scoped so read-only parks
    are owner-confirmable while every mutation still demands the distinct
    approver. Live-verified on dev-k8s; no contract/policy/schema change.
- `2026-12-22-spec-086-write-tier-review-remediation.md`
  - patch (v0.68.1) — post-release review remediation of the SPEC-086
    v0.68.0 train: recursive declared-key projection paired with the
    recursive validation (+depth-2 regression test), atomic mock job-id
    counter, masking claims scoped to the ratified A-2 guarantee, and the
    R-5 full-drive acceptance (park → distinct-human approval → signed
    dispatch → launch → outcome) closed post-deploy. No shipped-surface
    behavior change.

- `2026-12-21-spec-086-ansible-write-tier-runbook-launch.md`
  - product (v0.68.0) — the R6 write-tier machinery proof: one Ansible
    runbook-launch op admitted at `risk_level=write` through the delivered
    SPEC-069 adapter (`ansible.launch_job_template`, mutating-gated,
    launch-and-return with agent-side outcome verification), with ratified
    amendments A-1 (adapter nested declared-key projection), A-2 (curated
    approval-card formatter), and A-3 (posture-aware livecheck). Machinery
    proof only in dev; the production user-delegated write path stays
    SPEC-070/DI-070-gated.

- `2026-12-17-spec-085-settling-window-review-remediation.md`
  - patch (v0.67.2) — post-release review remediation of the v0.67.1 train:
    fixes the settling-window dead zone for knob values ≤ 10 (deadline now
    checked at attempt start; final sleep may overshoot by < one interval;
    fail-closed direction only), restores the portal setup.ts historical
    comment, corrects stale "docs-only v0.67.1" references, aligns the cap
    formula docs to `max(1, min(12, s // 5))`, and adds a T,F,T
    non-consecutive-met fails-closed proof.

- `2026-12-17-spec-085-settling-stability-hardening-and-live-two-step-verification.md`
  - patch (v0.67.1) — hardens the SPEC-085 R-4 settling window per the
    push-gate L3 deep review finding (CWE-693): two consecutive `met=True`
    re-grades required before the chain advances, explicit re-grade cap,
    durable settling trail in the closed audit vocabulary, fail-closed on
    the first-pass grade preserved. Also carries the SPEC-084 G-3 re-drive
    addendum records: the Drive B [[2]] two-step happy path PASSED on the
    real dev-k8s cluster (attempt 1, 2026-12-16) — exactly-once per step,
    zero extra dispatches, always-restore cleanup verified.

- `2026-12-15-spec-085-postcheck-chain-attribution-and-masking.md`
  - product (v0.67.0) — the postcheck-seam fixes the SPEC-084 Drive B
    attempt-8 finding motivated: R-1 step-scoped receipt attribution, R-2
    masking-robust grading via pre-redaction raw evidence, R-3 per-step
    chain scoping, and the R-4 bounded recovery settling window
    (`AGENT_POSTCHECK_SETTLE_SECONDS`, default 0 = off, ceiling 60 s).
    Delivered with 9 new offline proofs; live two-step proof followed in
    v0.67.1.

- `2026-12-11-spec-084-approve-and-execute-live-acceptance.md`
  - verification (v0.66.0) — the harness-only execute-mode live acceptance
    closing the last unproven leg of the diagnose→act loop: every prior live
    acceptance was deny-only/zero-dispatch. Carries the execute controller +
    `mode: "execute"` authorization class (cross-rejected by the deny-only
    loader), the additive adapter approve leg on the production confirm route,
    exactly-once audit-family evidence (amended to count distinct
    execution_ids after the live dual-emitter finding), operator-side recovery
    checks, the gated two-leg livecheck, and the recoverable emptyDir
    fault-marker procedure. **Drive A ([[1]]) PASSED** (attempt 7: one signed
    dispatch, real `k8s.delete_pod`, verified recovery, exactly-once green);
    **Drive B ([[2]]) CLOSED by operator decision** (attempt 8: real step-1
    execution exactly-once, then the delivered postcheck graded `met=False`
    and the controller fail-closed `chain_diverged`, step 2 never dispatched);
    the two-step postcheck grading gap is filed as SPEC-085 (draft,
    non-blocking). No product source, contract, policy, wire, portal, or ADR
    change; no offline guard weakened.
- `2026-12-09-spec-083-schema-guided-remediation-composition.md`
  - feature (v0.65.0) — the opt-in tier-2 free-form path composes against a
    request-local catalog of discovered mutation parameter schemas, a fresh
    tool-name enum, and strict local whole-artifact/per-tool argument validation;
    typed terminal outcomes with no declared-step substitution, current-token
    revalidation at existing staging boundaries, and requester-credential
    continuation. Carries the gated positive live-acceptance machinery
    (provider-boundary budget lease + retry-pinned wrapper + deny/dispose-only
    adapter), the **PASSED** one/two-step positive live acceptance (drive r8,
    zero execution), and the two live-found defect fixes (gateway `web.type`
    description >512 catalog contract; field-aware `structured_redactor`
    projection keeping internal execution arguments raw while every
    display/durable surface masks independently). No contract, policy-action,
    audit-`event_type`, or new-flag change.
- `2026-12-06-spec-082-postcondition-targeted-verification.md`
  - feature (v0.64.0) — makes the SPEC-081 between-step verification seam
    postcondition-targeted: a bounded, read-only, postcondition-scoped probe
    (`observe_step_postcondition`) whose evidence is graded alongside the generic
    re-diagnosis, so a successful action is no longer failed closed merely because
    the generic diagnosis does not surface that specific condition. Flag-gated
    (`AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED`, default **off**; on in dev-k8s),
    drawn from the shared `AGENT_ORCHESTRATION_MAX_STEPS` budget, strict
    fail-closed on contradiction. Adds the `post_execution_verification` audit
    (`met`/`evidence`/`probe_contributed`), structured probe start/result/fallback
    logs, and the bundled Option-C free-form refusal-code WARNING; bundles the R-5
    live-check stageable-prompt fix (a single admitted `k8s.delete_pod`, dropping
    the inspect/report preamble that induced a `tool_not_admitted` refusal). No
    contract or audit-`event_type` change.
- `2026-12-05-spec-081-multi-step-remediation-plans.md`
  - feature (v0.63.0) — multi-step remediation plans: a bounded, human-requested
    plan stages *N individually gated* proposals through the conversational turn
    (opt-in behind `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED`, default **off**),
    each step parking for its own distinct-human approval with zero new
    mutation-path machinery. Additive `agent-stream-event` v14 → v15, Skill schema
    v3 → v4, one new `remediation:skill_draft` policy action, and one additive
    audit `event_type` (23 → 24); the signed `execution-request` stays
    byte-unchanged.
- `2026-11-28-spec-080-clarification-park-patch.md`
  - patch (v0.62.1) — follow-up to the v0.62.0 SPEC-080 agent-initiated
    clarification, from the billable live-check and an L3 deep security review.
    Fixes `GatewayPermissionMiddleware` mis-classifying the read-only external
    `AskUser` builtin (a clarification parked as a *mutating* confirmation with
    approver routing, instead of a `park_kind="clarification"` the session owner
    answers in-line), and the live-check's drive leg asserting a wire
    `message_end` that target-authorization-off never emits (replaced with a
    mode-agnostic completion contract leaning on the `chat_completed` audit). The
    L3 review surfaced one medium-severity access-control finding (CWE-863)
    against the new read-only-external ALLOW branch; the patch binds it to a
    closed name allowlist (`{"AskUser"}`) plus a registration-origin check (no
    `gateway_tool_name`), so a model-selected or gateway-discovered external tool
    cannot ride it past the SPEC-020 approval gate. With `AGENT_ASKUSER_ENABLED`
    off (the default) every deployed path stays byte-identical; no contract,
    schema, or knob changes.
- `2026-11-27-spec-080-agent-initiated-clarification.md`
  - minor (v0.62.0) — agent-initiated clarification (SPEC-080). Adds a second,
    **read-only** HITL park *kind* beside the mutating confirmation: behind the
    opt-in `AGENT_ASKUSER_ENABLED` flag (default **off**), the agent can pose a
    bounded multiple-choice question mid-turn (agentscope's `AskUser` builtin —
    1–4 questions × 2–4 options, `multi_select`, a ≤12-char `header`, optional
    `context`, and an auto-"Other" free-text answer) and resume on the **session
    owner's** in-line answer. A clarification mutates nothing, carries no
    authority, and never enters the approver inbox (owner-answered, not
    approver-routed); it composes the delivered park / resume / expire substrate
    but **not** the SPEC-031 approval lifecycle. Rides agentscope's
    external-execution event pair (the kernel's first
    `RequireExternalExecutionEvent` handler), surfaced through an additive
    **v13 → v14** `agent-stream-event` frame pair (`clarification_request` /
    `clarification_result`) and a new
    `POST /api/v1/sessions/{id}/clarification/answer` resume endpoint. Audit rides
    the existing `chat_started` / `chat_completed` turn events — **no new
    `event_type`**; the closed enum stays at **23**. With the flag off (the
    default) the unscoped single-agent chat path stays **byte-identical** and
    `execution-request.schema.json` is unchanged. The single-select-only `preview`
    field and governance attribution are named fast-follows, deferred. Validated
    across agent-platform (the park / resume / expire legs, the projection, the
    v14 contract-parity pins, the flag-gating byte-identical proofs, and a mocked
    live-check), platform-gateway (the answer proxy + route inventory +
    `ClarificationAnswerAuditTests`), audit-service (the enum-closed-at-23 drift
    guard), and operator-portal Vitest; root `make verify` green across all legs
    (incl. the SPEC-063 campaign **795**, exit 0).
- `2026-11-10-spec-076-bounded-autonomous-diagnosis.md`
  - minor (v0.57.0) — bounded autonomous diagnosis (SPEC-076), phase 5 of the
    ADR-0017 six-phase bounded read-only multi-agent program and the **producer**
    that first binds the SPEC-073/074/075 agent-roles **live**. Adds a
    platform-owned bounded read-only orchestration loop (`services/orchestration.py`,
    `run_bounded_diagnosis`) — an `orchestrator` fanning out read-only
    `diagnostician` members on the **same** delegated token over the existing
    `_ensure_toolkit(read_only=True)` seam, bounded by
    `AGENT_ORCHESTRATION_MAX_STEPS` (default 20) and failing closed to a partial
    diagnosis — behind the new operator-invoked `POST /api/v2/diagnose` (+ gateway
    proxy), gated by the **existing** `chat` action. Realizes the
    **diagnose-before-act** ceiling (Decision 2): the `executor`
    `stage_remediation(...)` mechanism is delivered unit-proven but wires **no
    production trigger** (autonomous resolve deferred); no agentscope orchestration
    surface (Decision 5). The **live** read-only control is in-process SPEC-073
    toolkit narrowing + the loop's `read_only=True` admission and the SPEC-075
    `agent_role` dimension is populated, while the SPEC-074 policy axis lands
    **ready-but-inert** (R-3 keeps the role off every wire field).
    `agent-stream-event`/`execution-request` stay **byte-unchanged** and the
    deployed unscoped single-agent path stays byte-identical. Validated against the
    operator's four named first workflows (two driven end-to-end, all four
    scenario-tested); agent-platform **1774**, platform-gateway **503**,
    `diagnosis-livecheck` **6**, root `make verify` green across all sixteen legs
    (incl. the SPEC-063 campaign **795**, exit 0). Records `FU-076` (unattended
    machine-trigger ingestion), `FU-076-b` (the operator diagnose→act bridge), and
    `FU-076-c` (a live in-process policy-eval point); phase 6 (the v2 multi-agent
    wire contract) remains open.
- `2026-11-02-auto-routing-and-platform-feature-flags.md`
  - minor (v0.53.0) — auto-routing selection + platform feature-flag transparency
    (SPEC-072). Adds a reserved `auto` sentinel on the chat `model` field (an
    explicit, pinnable **Auto (routed)** choice in the portal's `ModelSelect`,
    resolving to SPEC-071's router; `422` on an explicit `auto` when routing is
    unavailable, degrade-to-default on a pinned `auto` whose routing is later
    removed) and a curated feature-flag inventory at a new authenticated
    `GET /api/v1/runtime/flags` (proxying `GET /api/v2/runtime/flags`) behind a new
    `runtime:flags` action + `feature-flags.schema.json` — nine deployment toggles
    as name + on/off boolean, **never a secret value**, rendered read-only in
    Settings ▸ Platform with graceful `403`/absence degradation. All additive; the
    router stays **default-off**, `agent-runtime-metadata`/`agent-stream-event`
    byte-unchanged, no new audit event type. Corrects the architecture-overview
    allow-rule count (nineteen → twenty). `make verify` green (portal vitest 546).
- `2026-11-01-per-turn-model-routing.md`
  - minor (v0.52.0) — per-turn model routing, opt-in/default-off/measured
    (SPEC-071). Adopts agentscope 2.0.11's `ModelRouterMiddleware` (a
    model-selection `on_reply` middleware that clears all four SPEC-018
    adoption-gate points) behind three `AGENTSCOPE_MODEL_ROUTER_*` settings
    (`_ENABLED` default `false`, `_MODEL`, `_CANDIDATES`), giving a "cheap/fast
    model for simple turns, strong model for complex ones" path that composes with
    — not replaces — SPEC-024's audited model choice. No new route, action,
    contract, schema, audit event type, or execution path;
    `agent-stream-event.schema.json` byte-unchanged and no agentscope type leaks
    through the v2 contract. Ships **default-off**; the default-on flip is a
    separate, measurement-gated operator decision (R-3).
- `2026-10-31-dependency-refresh-agentscope-2-0-11.md`
  - patch (v0.51.1) — dependency refresh (agentscope 2.0.11). A routine re-lock of
    the agent-platform inside its declared caret-capped ranges at latest stable
    (agentscope 2.0.8 → **2.0.11**, mcp 1.29.1 → 2.3.0, + mcp-types 2.3.0, certifi
    refresh) plus a PyJWT harmonization to **2.15.1** across all eight backend
    products; `agentscope-runtime` stays at 1.1.6.post2. No manifest range changed
    — a lockfile refresh, not a contract change; no new routes, actions, event
    types, contracts, schemas, audit changes, or execution paths. Adoption posture
    unchanged from SPEC-042 (latest stable only — no alpha/beta/RC/dev; OTel
    instrumentation stays on its permanent `0.xb` channel). Carries the
    kernel-verification leg for the agentscope bump.
- `2026-10-03-spec-066-skill-retrieval-ranking-fidelity.md`
  - minor (v0.46.0) — the skill-retrieval ranking-fidelity slice (SPEC-066,
    extending SPEC-014 R-3), closing the "Semantic (vector) skill retrieval"
    exploration-backlog row on the cheap-lexical step. Ships four measured fixes to
    the `skills-hub` scorer, made unconditional at R-9: the `skill_id` slug scored
    as a fourth field at ×2 (R-1), corpus-derived IDF weighting with no stoplist
    (R-2), sublinear body-length normalization (R-3), and a **query-side-only**
    CamelCase split that leaves every document field byte-identical to
    `to_tsvector('simple', …)` (R-4) — which is what makes the GIN prefilter a sound
    over-approximation and cross-backend parity hold **by construction** (R-5/R-6),
    via an additive `idx_skills_search` → `idx_skills_search_v2` swap (+8 KiB). Adds
    a product-side de-duplication guardrail in `rank()` (R-7) that collapses
    identical bodies before truncation. Re-measured on the shipped PostgreSQL path,
    combined top-1 grade-2 recall rises **19/38 → 24/38** and identifier-owner
    recovery **0/3 → 3/3**, with the paired nDCG@10 bootstrap 95% CI
    **[+0.022, +0.111]** excluding zero; the pre-registered top-1 sign test is
    reported honestly as **directional only** ((7, 2), p = 0.1797), and **two**
    accepted in-window re-orderings (**Q62**, **Q63**) are disclosed rather than
    smoothed. No new route, action, contract, JSON schema, audit event type, or
    execution path; `score` keeps its shape and no consumer reads its magnitude.
    **Vector retrieval remains unauthorized** — the recorded scale trigger (>2,000
    skills or search p95 >300 ms) is the only reopening condition.
- `2026-09-29-spec-065-r5-observability-token-metrics-and-dashboards.md`
  - minor (v0.45.0) — the R5 observability slice (SPEC-065, implementing
    ADR-0014) and the last R5 deliverable. Adds an always-on
    `agent_llm_tokens_total{provider,model,direction}` metric via a
    `TokenUsageMiddleware` on the `on_model_call` hook — streaming-aware, never
    estimated, no session/user/request id (R-1); mirrors every `prometheus_client`
    domain family across all eight services to an OTel instrument of the same name
    pushed over OTLP into OpenObserve when `OTEL_ENABLED=true`, with the `/metrics`
    pull surface unchanged and authoritative and the mirror failing open (R-2);
    ships three config-as-code `version: 5` OpenObserve dashboards (Service
    Health/RED, LLM Token Consumption, Governance & Decision Chain; 36 panels)
    guarded by a new `validate-dashboards` leg that AST-cross-references each
    metric against the services' `OTEL_MIRROR_FAMILIES` so a rename fails the gate
    (R-3); and adds a gated three-leg `observability-livecheck` (mocked default,
    read-only cluster pre-flight, and an explicitly authorized **billable**
    one-turn `deepseek` correlation by `trace_id`) whose mocked leg runs in the
    ordinary suite (R-4). R-5 updates the observability-conventions contract, the
    operator guide, and the config reference. Dollar cost is deliberately deferred
    — agentscope 2.0.8 exposes no provider-derived cost and there is no price
    table, so no `agent_llm_cost_usd_total` is emitted. No new route, action,
    contract, schema, audit event type, or execution path; the only external side
    effect is R-4's single authorized, billable, read-only call, which mutates
    nothing and is cleaned up. Closes R5.
- `2026-09-27-agent-driven-context-compression.md`
  - minor (v0.44.0) — opt-in agent-driven context compression in the
    agent-platform kernel (SPEC-064 R-2), adopting the first of the two agentscope
    2.0.8 surfaces the v0.43.2 refresh pinned but left unwired. A new
    `AGENTSCOPE_COMPRESS_CONTEXT_ENABLED` flag (default `false`) maps to
    `ContextConfig.compression_tool_enabled`, registering agentscope's
    `CompressContext` tool so the agent may summarize its own working context on
    demand via the *same* `_compress_context_impl` the threshold trigger runs; it
    is a kernel-local always-allow (touches no external system), guarded by a
    startup check that `AGENTSCOPE_CONTEXT_TRIGGER_RATIO > 0.2`, and mutates only
    `state.summary`/`state.context` (already persisted and secret-redacted by the
    SPEC-017 snapshot). The `offloader` is deliberately unwired (pod-local
    split-brain vs the shared Postgres snapshot). `GoalPipeline`, the second
    deferred surface, is **kept out** (no caller; its executor/verifier loop fails
    the four-point gate against ADR-0011 and the governed dispatch path).
    Default-off, so unset deployments are byte-identical to v0.43.2; no route,
    action, contract, schema, audit, or execution-path change.
- `2026-09-27-dependency-refresh-agentscope-2-0-8.md`
  - patch (v0.43.2) — a dependency-only re-lock of the eight backend products
    inside their declared ranges at latest stable, prompted by the AgentScope
    2.0.8 release. Moves agentscope 2.0.7.post1 → **2.0.8** (the runtime kernel
    per ADR-0002, so the bump carries the full kernel-verification leg),
    pydantic 2.13.4 → **2.13.5** (pydantic-core 2.46.4 → 2.46.5) across all
    eight, and playwright 1.62.0 → **1.63.0** in tool-gateway; agentscope-runtime
    stays at 1.1.6.post2 (still latest) and co-resolves cleanly, and 2.0.8
    additionally pulls `json-repair[schema]` whose jsonschema/pydantic
    requirements reuse packages already in the tree. Consistent with the
    four-point adoption-gate discipline, the patch adopts **none** of 2.0.8's new
    agent surfaces — `CompressContext` (agent-driven compression), `pipeline`
    (`GoalPipeline`), `A2AAgent`, realtime voice, and RAG LLM reranking are all
    deferred; the first two are tracked in `agentscope-utilization-audit.md` and
    scoped to **SPEC-064**. Redis/Elasticsearch client caps stay parked. No
    manifest range, contract, policy, schema, audit, or execution-path change —
    a lockfile refresh only.
- `2026-09-27-clock-sensitive-document-fixtures.md`
  - patch (v0.43.1) — a test-only fix for two agent-platform operation-document
    tests that hardcoded a `created_at` of `2026-08-27`. The store sweeps rows
    older than `RETENTION_DAYS` (30) on every write, so once the wall clock
    passed 2026-09-26 (the day v0.43.0 shipped) the fixtures aged out of
    retention and the listing/ordering assertions saw an empty result. Both now
    derive timestamps relative to `datetime.now(timezone.utc)`, matching the
    existing `test_cap_evicts_oldest_per_owner` pattern. The failures were
    pre-existing and clock-sensitive, not dependency-induced. The incident-bundle
    provenance dates and the Postgres fake-driver mapping asserts never pass
    through the sweep and are unchanged. No product code, contract, policy,
    schema, audit, or execution-path change; the seven products not under test
    move on version lockstep only.
- `2026-09-20-spec-057-skill-composition-runbooks.md`
  - delivers SPEC-057 in v0.40.0 (nineteenth R5 slice; roadmap row 346's item
    **(b)**): a third, additive skill `kind: composition` — an ordered
    `sub_skills[]` list of published single-target skills that reaches the agent as
    grounded guidance for a multi-target runbook. Realizes **ADR-0011** (a
    composition carries **no authority**; each sub-skill keeps its own gate through
    the shipped `FlowContext` `(skill_id, origin)` identity guard plus ADR-0007
    re-park-on-rebind, so multi-binding re-park needs **no new enforcement
    machinery** and adds no kernel trust state). Skill Format goes **v2 → v3**
    additively; validation is two-layer fail-closed (a pure structural
    `_validate_composition` shared by the validate route + CLI, and a
    store-consulting `_resolve_compositions` in `sync_once` that drops an
    unresolved or nested reference (single-target is structurally guaranteed by
    the scalar `web_target`) and derives + persists the
    display `risk_class`); `get_skill` projects a resolved-sub-skill view; one new
    `SKILLS_COMPOSITION_MAX_SUB_SKILLS` knob (default 8); the portal ships a derived
    risk badge and a read-only Runbook sub-skill list (no composition editor in
    Phase 1); and a mixed browser+infra `samples/acme-admin/composition/` demo
    parks **2** cards on one session. No new policy action, audit event type,
    stream-contract change, or database migration beyond one idempotent
    `sub_skills JSONB` column. Validation evidence (`make verify` 2,738 tests,
    `make policy-diff` zero transitions across 138 pairs, portal 408/32) and
    limitations recorded in the note.
- `2026-09-20-post-web-checks-egress-hardening.md`
  - patch (v0.39.1) hardening the agent kernel's tool auto-allow posture after
    the v0.39.0 `web-checks` consolidation, written from an L3 deep security
    review that surfaced one medium-severity SSRF finding (CWE-918) against the
    SPEC-058 R-1 entry placing outbound-egress `http.get` in the built-in
    `DEFAULT_AUTO_ALLOWED_TOOLS`. The finding is defence-in-depth, not a live
    vulnerability — the tool-gateway `http_connector` origin allowlist,
    loopback/link-local/multicast refusal, scheme and userinfo validation, and
    redirect re-validation all run on every call regardless of the kernel
    allow-list. This patch removes `http.get` from the vetted default so a
    read-tier network-egress tool no longer bypasses the operator card on the
    same footing as in-cluster reads, and adds the additive
    `AGENT_GATEWAY_TOOL_AUTO_ALLOW_EXTRA` variable (unioned with the resolved
    set, unlike the replacing `AGENT_GATEWAY_TOOL_AUTO_ALLOW`) so an environment
    can opt a single tool back in without restating the whole list. The dev-k8s
    overlay opts back in to preserve the local demo behaviour. Kernel default,
    one config variable, tests, and living-doc updates only — no contract,
    policy, schema, audit, or database-migration change.
- `2026-09-19-web-checks-consolidation.md`
  - delivers SPEC-060 and SPEC-061 together in v0.39.0: one `web-checks`
    consolidation train. SPEC-060 rebases the surviving browser samples
    (`adhoc-password-reset`, `skill-graduation`) onto the stateful `acme-admin`
    console and upgrades `skill-graduation` to verify both resets against real
    store state; SPEC-061 then retires the redundant static `browser-check-target`
    app, its `InventoryHealth` runbook, its `browser-check-demo.sh` e2e, and two
    orphaned dev credential sets, narrowing `browser-dev` to the single
    `acme-admin` origin. Review corrections inline the sample-app 28-id contract
    guard, fix a stale living-guide claim, and fully remove the emptied
    `samples/web-checks/` category. Samples, docs, GitOps config, and test
    fixtures only — no product behavior, contract, policy, audit, schema, or
    database migration change.
- `2026-09-17-http-tools-and-acme-admin-skill-suite.md`
  - delivers SPEC-058 and SPEC-059 together in v0.38.0: deny-by-default HTTP
    checks with server-side credential references, signed per-action POST
    approval, shared URL redaction, and a standalone ACME Admin sample with
    four skills demonstrating 0 / 0 / 1 / 1 approval cards. Review hardening
    masks projected Location queries and refuses POST redirects; live testing
    fixes the default GET auto-allow entry and demo assertions. Includes the
    deployment guides and four browser walkthroughs, with validation evidence
    and limitations recorded in the note. No new policy action, audit event,
    shared schema, or database migration.
- `2026-09-13-post-release-review-studio-panel-refresh.md`
  - patch (v0.37.1) closing the in-depth **code and documentation review** of
    the v0.37.0 Studio split. All six of SPEC-056's load-bearing invariants were
    re-derived from shipped source rather than from the delivery's own claims
    and every one holds — birth-fixed `session_type` with no setter, the list
    scope enforced in the SQL `WHERE` clause, the create route dual-gating on the
    pre-existing `session:skill_graduate` with no policy or bundle drift, `mode`
    never reaching the stream, masking or HITL paths, the OQ-2 backfill deferring
    its relation reference inside the PL/pgSQL `EXECUTE`, and development
    sessions excluded from shift material by both the picker scope and a
    structural 400. One behavioural regression the split introduced is fixed:
    SPEC-034 R-2's inbox decision callback still refreshed only the *operation*
    workspace, so a decision on a development session left the Studio panel's
    **awaiting approval** tag stale until the next 30s poll. The path is
    reachable rather than theoretical — `APPROVAL_DECIDER_ROLES` is a subset of
    `STUDIO_ROLES`, and `effective_self_approval` defaults to *permitting*
    self-approval at `tier_1` while forbidding it at `tier_2`, so a decider can
    resolve a `tier_1` card on a development session of their own; browser
    mutations are `tier_2` and were never affected, so the blast radius is one
    amber tag living up to 30s too long, cosmetic and self-healing. Both
    instances now refresh, the second call being inert whenever the development
    instance was never enabled, and a regression test written first fails
    against the previous form. Also retires two surviving copies of the
    in-place-promotion wording v0.37.0 had corrected only in the walkthrough
    (`declare_skill_target`'s route docstring and `test_skill_graduation.py`'s
    module docstring, both docstring-only) and corrects three `studio-guide.md`
    claims that had drifted from the shipped portal — what the mode actually
    fixes, two workspace instances rather than five, and a missing **Studio**
    entry also meaning signed-out. No contract, policy, schema, audit, migration
    or knob change: the stream contract stays at v11 and Skill at v2, and the
    other seven products move on version lockstep only.
- `2026-09-13-studio-skill-development-workspace.md`
  - release train (v0.37.0) delivering SPEC-056, the eighteenth R5 slice: the
    portal's one **Chat** entry splits into **Chat** (*operation* sessions) and a
    new **Studio** (*development* sessions) over **one shared chat core**
    parameterized by a `mode`, backed by an additive `session_type` enum on both
    agent-session schemas and every mirror that is **fixed at birth and
    immutable** (no setter anywhere; the Postgres upsert re-types only in the
    expired-reclaim branch, and the declare-target route never writes it), with a
    new enum-value parity drift guard beside the existing property-set-equality
    ones. Each entry lists only its own type, scoped **in the SQL `WHERE`
    clause** so a client cannot coerce it, over two mode-scoped
    `useSessionWorkspace` instances with per-mode namespaced active-session keys
    and development polling gated on `STUDIO_ROLES` (= `SKILL_GRADUATE_ROLES`).
    Authoring controls move to their right homes (**Design B** — Draft-as-skill
    stays in Chat; Declare-target and Graduate-as-skill move to Studio, whose
    create dialog now takes an *optional* target; no conversion in either
    direction). The shift-summary picker reads the operation-scoped workspace and
    `build_digest` additionally **rejects** a `development` id with a new
    structural `DevelopmentSessionRejected` → 400 (plan §9), checked after the
    foreign gate and before any fact is read. The gateway's create route
    dual-gates `session:create` plus the existing `session:skill_graduate` for a
    development session — **no** new policy action, bundle change, content-hash
    bump or audit event type, `make policy-diff` zero transitions across all 138
    pairs. R-5 is pinned by rendering one fixed transcript (markdown reply, tool
    evidence, a masked-secret change request, a pending HITL card) in **both**
    modes and comparing the transcript surface byte-for-byte, with a companion
    asserting the header *does* differ. No `samples/` demo ships (nothing
    otherwise-unexercised, so ADR-0008 rule 2 does not bind); the operator
    documentation is a new `## Studio` section in the portal user guide. The
    OQ-2 backfill was exercised against a **real Postgres 16.14** and found the
    `to_regclass` guard was decorative — PostgreSQL resolves the relation in the
    inference's `IN (SELECT …)` subquery at parse-analysis time, so a cluster
    without the SPEC-055 authoring-trace DDL would have aborted the schema
    bootstrap rather than skipped the inference; it now runs inside a `DO` block
    with dynamic `EXECUTE`, pinned structurally and verified on the real server.
    `make verify` green (2616 tests), portal 400/32 green, `npm run build` clean.
    Also carries a drive-by antd v6 `Spin tip` → `description` migration at the
    two pre-existing call sites the new ChatView suite first reached.
- `2026-09-11-post-release-doc-review-and-redaction-cache.md`
  - patch release (v0.36.3) closing the in-depth *documentation* review that
    followed the v0.36.2 code review, plus two low-severity code-quality items
    re-derived from `prose_redaction.py` while re-reading it. No credential
    leak, no behaviour change, no contract/policy/schema/audit change (stream
    contract stays v11, Skill v2). The one shipped-code change caches the
    deferred `skill_draft.REDACTION_VALUE_PATTERNS` import that
    `_secret_shape_patterns()` re-ran three times per streamed delta, into a
    module global resolved once — identical behaviour, pinned by a test that
    poisons the source after the first call and fails against the uncached
    form. The documented items: the module docstring's hold limit now names
    the v0.36.2 anchor hold it lagged; three tutorial sites calling the
    `#reset-status` success read a `web.snapshot` corrected to `web.extract`
    (a snapshot enumerates interactive elements only, and the status line is a
    plain `<p role="status">`); the v0.36.2 note's deploy state corrected to
    the batched deploy; and a recorded known limitation — three generated
    repowiki articles fabricate an Identity Broker user-management CRUD
    surface (`/identity/register`, `register_user`, a `UserProfile` class) the
    broker does not implement, its real surface being twelve routes with user
    management delegated to Keycloak. Recorded not patched, since the repowiki
    is a regenerable cache whose hand-edits revert. `make verify` green (2552
    tests, +1). This release also carries the cluster build/deploy batched out
    of v0.36.2, so both patches' masking fixes go live together.
- `2026-09-11-post-release-code-review-credential-masking-edge-cases.md`
  - patch release (v0.36.2) closing an in-depth code review of the
    credential-masking surface v0.36.1 introduced (`prose_redaction.py` and the
    two `redact_secret_query` twins). Where every v0.36.1 entry closed a defect
    observed in a live run, these seven were found by reading the new code,
    then reproduced against it before being fixed. Six are edges where a
    credential still reaches a human-readable or persisted surface: a secret in
    a URL's *userinfo* rather than its query, masked in both twins so a DSN
    `scheme://user:pw@host` no longer sails through the `if not parsed.query`
    early return; a non-HTTP DSN recognised in prose (`URL_TOKEN` widened to
    any RFC-3986 scheme, userinfo harvested beside the query values); a pinned
    shape (PEM/JWT/Bearer/AKIA) split across stream deltas now held by its
    anchor up to a 512-char cap, closing a limit the class docstring had
    explicitly declared; an uppercase scheme split across deltas
    (`_scheme_hold` lowercases the tail it compares against the lowercase
    `URL_SCHEME_STARTS`); the `web.navigate` exception path masking the URL
    Playwright interpolates into `str(exc)` before it reaches
    results/evidence/audit; and `is_credential_literal` gating length *before*
    stripping sentence punctuation, so `Secret1!` is not cut to seven and
    rejected. The seventh is the opposite failure — an over-mask where
    `credential_literals` harvested a whole `key=value` token and collapsed
    "the `newpw=***` field" to "the `***` field", losing the non-secret name.
    The masking vocabulary is unchanged (still 20 substrings / 4 shape
    patterns); no contract, policy, schema, or audit change; `make verify`
    green (2551 tests, +42), each fix pinned by a test confirmed to fail
    pre-fix (36 red on a source-only stash). The review's remaining non-leak
    findings are tracked for the follow-up code-and-doc review, not dropped;
    the cluster rebuild was batched into that v0.36.3 follow-up, not cut
    standalone.
- `2026-09-11-post-live-test-credential-masking-and-hitl-hardening.md`
  - patch release (v0.36.1) closing findings from live browser runs of both
    password-reset samples plus one live HITL session. The organizing finding
    is that a credential an operator types into the chat reaches six
    human-readable surfaces and at v0.36.0 only two masked it —
    `web.navigate`'s result (SPEC-049 R-5) and a change-request card's
    arguments (SPEC-055 R-7). This batch closes the other four: every browser
    result *after* the navigation (nine emission sites, previously one, so a
    `web.click` frame re-serialized the plaintext one frame after
    `web.navigate` had masked it); the `tool_call` evidence frame's
    `parameters`, which the kernel emits before the gateway is ever called and
    R-7 does not reach; the minted session title, built from the first user
    message — the one carrier no tool-side redactor sees, and one that crosses
    an identity boundary because an approver's inbox lists a pending card by
    title; and the model's own prose, in both the durable transcript and the
    live stream, for both roles, via a new `prose_redaction.py` that absorbs
    the title heuristic so it is declared once. Also fixes an expired approval
    card wedging the transcript (the portal's 410/409 branches cleared
    `confirmationPending` without setting `completed`, and the kernel's
    `expire_confirmation` rebuilt the agent on a provider default so the
    interrupt landed on nothing) and concurrent `web.*` calls racing on one
    page (Playwright's `fill()` types into whatever holds focus, so two
    parallel fills both reported success while one value was silently lost);
    corrects six stale model-facing `web.*` descriptions that still asserted
    the pre-SPEC-054 hard-deny and made the ad-hoc sample unreachable through
    chat, plus `DEFAULT_SYSTEM_PROMPT` guidance so a model attempts the step
    and lets the platform gate it instead of substituting its own refusal for
    the operator's decision; and corrects four sample claims the platform
    cannot satisfy. Records a regression the prose fix introduced — paragraph
    breaks landing one hold-length early, mid-word — and the testing lesson:
    concatenated-delta assertions conserve text and so cannot detect a
    misplaced frame boundary, which is why the suite was green while the render
    was corrupt. No contract, policy, schema, or audit change; `make verify`
    green (2509 tests, 8 products), images rebuilt at the release sha
- `2026-09-09-develop-as-you-go-skill-graduation.md`
  - release train (v0.36.0) delivering SPEC-055 (seventeenth R5 slice, the C
    phase of the A→B→C HITL redesign, implementing **ADR-0009**): lets an
    operator **graduate a troubleshooting session** into a replayable
    executable-flow skill. Adds a dual-backend durable **authoring trace**
    keyed by session with a `draft → graduated | discarded` lifecycle and a
    retention policy independent of the 30-day `execution_records` sweep,
    captured as a by-product of each already-approved *and* already-signed
    mutation at **both** signing sites (per-action and flow-unlock), gated on
    the platform's single risk→action mapping so it fails closed on an
    unclassified tier, with secrets parameterized at capture and a
    best-effort/fail-safe store; advances the skill contract **Skill v1 → v2**
    additively with an optional `kind` and `steps` replay list and relaxes
    ingestion so `risk_class: write` is valid **without** a `web_target` (a
    `web.*` step still requires one, and an executable flow must declare
    `write` unconditionally); adds deterministic no-model **graduation**
    (`POST /api/v1/sessions/{id}/skill-graduate`) whose
    `revalidate_blast_radius` runs before the draft exists and checks the
    recorded **declared target** (an authorization scope named before
    mutating) against every step's **observed origin** (what the gateway
    reported the mutation landed on, recorded at the receipt seam and only for
    a `succeeded` result), producing a previewable, downloadable **draft for
    human merge** that is never auto-published and persisted nowhere
    server-side; gates it with one new policy action
    (`session:skill_graduate`, deliberately not folded into
    `session:skill_draft`) and one new audit event type (`skill_graduated`);
    replays a graduated browser flow under SPEC-051's **one** gate with no new
    executor, its `steps` list never an input to that gate (budget from the
    gateway knob, `FlowState` declaring no `kind`/`steps`), credentials
    resolved from credential-set references at replay, while an infra
    executable flow's steps park per-action (the asserted OQ-2 fallback); and
    closes the two approval-seam secret-masking gaps SPEC-054 recorded and
    deferred (**R-7**) — `should_mask` flipped to fail closed against a curated
    `KNOWN_SAFE_FIELDS` allow-list, and an `action` card's raw `parameters`
    redacted in place so nothing plaintext persists, streams, or renders in the
    expander, with no contract change and a byte-identical signed `args_digest`
    — plus `web.evaluate.expression` joining `OPAQUE_VALUE_FIELDS`. Three new
    knobs, one new `samples/web-checks/skill-graduation/` demo exercised by its
    own `demo.sh` per ADR-0008, and a portal test-harness drain for a React 19
    + jsdom scheduler-teardown race that made a fully passing vitest suite exit
    non-zero
- `2026-09-07-action-approval-and-change-request-card.md`
  - release train (v0.35.0) delivering SPEC-054 (sixteenth R5 slice, the B
    phase of the A→B→C HITL redesign): makes **action** approval first-class
    beside **flow** approval through an explicit `approval_kind: flow | action`
    discriminator on the confirmation frame and durable record (computed on one
    kernel branch with `flow_summary` present iff `flow`, so a card's kind and
    its headline can never disagree — the structural fix behind the v0.34.1
    headline-leak patch; stream v9 → v11, retro-fitting SPEC-053's unrecorded
    v10 clause and declaring the latent `display_hint`); relaxes the gateway's
    `BROWSER_FLOW_NOT_BOUND` hard-deny so an unbound allowlisted browser write
    parks a per-action signed gate (N writes → N cards, no flow-unlock),
    shipped together with the fail-closed replacements (kernel
    `FLOW_CONTEXTS`/`FLOW_APPROVALS` clearing wherever the gateway clears its
    binding, reference-only unbound `web.fill_credential`, and the ADR-0010
    signed authority-provenance discriminator the execution-runtime worker
    forwards and the gateway enforces one-directionally with a new
    `BROWSER_FLOW_AUTHORITY_STALE` refusal); turns every action card into a
    secret-masked **change request** (a display-only `{summary, fields[]}`
    projection assembled as a sibling of `parameters` so the signed
    `args_digest` stays byte-identical) with the card `message` persisted for
    durable inbox/re-login replay parity; and adds a
    `validate_secret_vocabulary.py` leg to `make verify` plus an unbound
    per-action browser-write sample (`samples/web-checks/adhoc-password-reset/`,
    a no-`web_target` runbook so the session stays platform-enforced unbound)
    exercised by its own `demo.sh` per ADR-0008. No new policy actions, no new
    audit event types; additive contract change
- `2026-09-06-post-live-test-flow-headline-leak-gate.md`
  - same-area patch (v0.34.1) from a live test of v0.34.0: a session that
    first bound a browser flow and later parked an unrelated non-browser
    mutation (`k8s.delete_pod`) rendered that action card wearing the
    lingering flow's headline, because the card's `flow_summary` was attached
    on ambient session state (a bound `FLOW_CONTEXTS` entry) with no check
    that the parked batch carried a browser write. The gate now uses
    `_tool_names_have_browser_write` — the same write-tier predicate
    (`BROWSER_WRITE_TOOLS`) that arms flow-unlock in `_record_flow_approval`,
    extracted into one shared helper so card framing and unlock authority can
    never disagree; a non-browser or read-tier-only batch falls back to
    action-level rendering and the durable record (approver inbox + re-loaded
    owner transcript) is corrected too. Kernel-only, pinned by
    `TestConfirmationFrameFlowHeadline`; no contract, policy, audit, or
    portal change
- `2026-09-05-skill-transparency-and-approval-card-legibility.md`
  - release train (v0.34.0) closing the 2026-09-05 post-live-test feedback
    on the browser-flow approval experience: delivers SPEC-052 (a read-only
    rendered/raw skill content viewer in the portal Skills table via a new
    platform-gateway single-skill detail proxy reusing the `skills:read`
    action and skills-hub's existing `get_skill`; no shared-contract change,
    skills-hub unchanged) and SPEC-053 (one additive optional `flow_intent`
    frontmatter key — ≤ 200 chars, requires `web_target` — authoring the
    plain-language line the single HITL card leads with, carried card-level
    on the existing SPEC-051 R-6 `flow_summary` path from the gateway flow
    binding through the kernel confirmation frame + durable record to the
    portal card; display-only, never a security input; additive contract
    change, stream v9 → v10), plus two portal quick wins (the per-call block
    renders the parsed DOM label as prose with the raw args behind a
    "Technical details" expander, and the post-approval indicator becomes a
    labelled "Agent is working…" spinner row above the evidence). No new
    policy actions, no new audit event types
- `2026-09-05-post-live-check-confirmation-card-flow-headline.md`
  - next-day patch (v0.33.1) from a live test of v0.33.0: the operator's
    live HITL confirmation card rendered without its browser-flow
    description while the approver inbox card showed it, because the
    `confirmation_request` SSE frame is serialized through
    `AgentStreamEvent`, which had no `flow_summary` field — the kernel's
    headline was dropped at that boundary, while the durable record the
    inbox and the post-decision card read still carried it.
    `AgentStreamEvent` gains the optional field (stream schema v8 → v9),
    `_normalize_stream_event` passes it through a defensive coercion that
    keeps only the contract's five string fields, and
    `agent-session.schema.json` declares it on the durable card items (a
    latent gap); pinned by three contract tests — backend plus two shared
    contracts touched, the portal was already correct and is unchanged
- `2026-09-04-browser-flow-hitl-gate-enforcement.md`
  - delivers SPEC-051 (v0.33.0, thirteenth R5 slice): completes SPEC-049
    R-4 platform-side — one HITL gate per mutating browser flow. The
    agent-platform kernel now parks exactly one confirmation card for a
    `write`-class flow's first write-tier interaction, records a
    session-scoped flow authority keyed on the session **and** the flow
    identity (`skill_id` + `origin`), and auto-signs every subsequent
    unlocked `web.*` write under the approving card (still persisted,
    audited, receipted, and bounded by the gateway origin/risk_class/
    step-budget deviation guard). A `FlowContext` maintained from each
    `web.navigate` makes the authority flow-scoped, so a rebind re-parks
    (the ADR-0007 cross-flow trade-off eliminated);
    `AGENT_BROWSER_FLOW_APPROVAL_TTL` (default `900`, `0` disables) bounds
    it. Makes the card flow-semantic (R-6): the headline names the bound
    skill's title/description/target origin/risk class (e.g. "Reset User
    Password in Admin Portal") rather than a bare `web.click`, carried
    from the gateway flow binding through the kernel confirmation frame
    (and a new durable `flow_summary` JSONB column) to the portal card,
    with the tool action kept as secondary detail. Reconciles the
    password-reset sample to a single gate on the destructive "Confirm
    reset" click. Delivered under ADR-0008 (requirement-to-test
    traceability + exercised sample); tracked with ADR-0007. No new
    policy actions, no new audit event types, contracts unchanged
- `2026-09-04-spec-050-browser-tools-expansion-and-samples.md`
  - delivers SPEC-050 (v0.32.0, twelfth R5 slice): the browser tool
    surface grows from six to fifteen tools — nine new `web.*` tools
    (`web.select`, `web.press_key`, `web.upload_file`, `web.evaluate`
    write tier; `web.extract`, `web.wait_for`, `web.hover`,
    `web.scroll`, `web.switch_frame` read tier), each inheriting the
    SPEC-049 server-side guards (origin allowlist, flow binding,
    deviation guard, HITL gate, credential masking). `web.evaluate`
    is HITL-gated write tier with result bounding and a
    defense-in-depth mutation guard (never the security boundary);
    `web.upload_file` allowlists paths under the new
    `GATEWAY_BROWSER_UPLOAD_DIR`; `web.switch_frame` denies
    cross-origin frames and `web.navigate` resets to the main frame.
    Tutorial content moves into a self-contained top-level `samples/`
    tree under a strict tutorial → platform arrow: sample skills
    install out-of-band via `make deploy-samples` /
    `make undeploy-samples` into a generic `skills-samples` ConfigMap
    mounted at `/skills/samples` (skill id
    `samples/password-reset-resetuserpassword`), the base overlay
    names no specific sample, and the former `platform-runbooks`
    ResetUserPassword copy plus its base wiring are removed; no new
    policy actions, no new audit event types, contracts unchanged
- `2026-09-02-spec-049-browser-web-check-tools.md`
  - delivers SPEC-049 (v0.31.0, eleventh R5 slice): a bounded,
    deny-by-default `web.*` tool surface lets the agent verify
    internal web applications — navigate, read pages via ref-minted
    snapshots, bounded JPEG screenshots, and (behind the existing
    HITL gate + signed execution) sign in and click. tool-gateway
    gains a stateful Playwright-over-CDP `BrowserConnector` (library
    only, no browser binary in the image; sessions pooled per chat
    session id so an owner-bound flow survives the approver's HITL
    resume), a server-side origin allowlist
    (`BROWSER_ORIGIN_NOT_ALLOWED` denial), flow binding with a
    deviation guard and one HITL approval per mutating flow, named
    credential sets whose secrets never enter prompts or snapshots
    (leak-asserted tests), skills-hub `web_target`/`risk_class`
    frontmatter, a committed `browser-dev` runtime profile
    (`chromedp/headless-shell` sidecar + `browser-check-target`
    sample app + credential-secret sync + `browser-check-demo.sh`),
    and agent-platform invariant tests pinning that the write-class
    web tools can never auto-allow; the base deployment stays
    byte-identical
- `2026-09-02-spec-048-policy-testing-rollout-controls.md`
  - delivers SPEC-048 (v0.30.0, tenth R5 slice): the policy bundle
    change workflow gains rehearsal, regression, and verification
    controls around the existing engines without touching evaluation
    semantics — a load-time SHA-256 bundle fingerprint on both
    gateways' readiness surfaces and the policy matrix (unchanged
    `policy:read` gate), a scenario-expectation harness pinned into
    `make verify` (131 api / 19 tools expectations over the exact
    engine path, mechanical full-grant coverage so a new grant with
    no recorded intent fails the gate), a `make policy-diff`
    per-(role, action) outcome-transition impact report sharing the
    harness evaluator, the rollout runbook in the configuration
    reference (edit → sync → verify → diff → commit → deploy →
    confirm hash, ConfigMap+restart posture), and copy-parity
    coverage extended to the GitOps overlay copy; no new policy
    actions, no new audit event types, bundle schema and semantics
    unchanged; live check confirmed readiness hashes matching the
    canonical file byte-for-byte on both gateways
- `2026-09-01-post-live-check-audit-events-initial-load-recovery.md`
  - remediation batch (v0.29.3) from the post-v0.29.2 live-check
    observation (Events tab stuck in its initial empty posture next
    to a populated Summary until a manual Refresh): server logs
    proved every gateway 200 served a full page, and the gateway log
    exposed the trigger — a stale expired stored session booting the
    shell signed-in until the silent refresh cleared it, so the
    first audit auto-load 401'd and the initial-load effect latched
    (`!error` guard plus `[allowed]`-only deps). The effect is now
    keyed on the session object as well, clearing latched errors and
    retrying once on identity-lifecycle moves, pinned by a
    stale-session 401 → fresh sign-in → auto-recovery test — one
    component touched, no API / contract / route changes
- `2026-09-01-post-review-remediation-audit-view-hooks.md`
  - review remediation batch (v0.29.2) from the post-v0.29.1 code &
    doc review of the SPEC-047 delivery: the drill-down `useCallback`
    that had landed after the role-gate early return in `AuditView`
    (a Rules-of-Hooks violation that unmounted the whole portal when
    the gate flipped on sign-out or token refresh) moved beside the
    other hooks and is typed to the panel's exported `DrilldownPatch`
    contract, pinned by a role-flip regression test; the SPEC-047
    index line, spec changelog, and delivery roadmap annotate the
    v0.29.1 share-bar retirement — one component touched, no API /
    contract / route changes
- `2026-09-01-post-spec-047-hardening-audit-summary-tables.md`
  - patch hardening batch (v0.29.1) from the operator review of the
    live v0.29.0 Summary tab: the SPEC-047 share cell's progress bar
    is retired (R-4 keeps the one-decimal percentage via the same
    shared formatter) and the bucket tables gain a fixed layout with
    narrow right-aligned count/share tracks so the `name` column
    absorbs the width evenly and the percentage can never wrap; one
    component touched (`AuditSummaryPanel.tsx`), no API / contract /
    route changes, all 259 portal tests green unchanged; the
    pie-chart alternative raised in the same review was adjudicated
    and withdrawn in favor of the compact table
- `2026-08-31-audit-summary-drilldown-and-readability.md`
  - delivers SPEC-047 (v0.29.0): the audit Summary tab becomes a page
    you can act on — a headline statistic row (total + decision chain,
    zeros as 0), collapsible bucket sections (expanded by default,
    section total in the header), a share column per bucket row
    (one-decimal percentage + neutral bar), and drill-down from every
    aggregate value into the Events tab under merged filters; backed
    by the additive **`outcome`** filter dimension on the three audit
    read routes (events / summary / export, four contract enum values,
    422 otherwise) forwarded by the gateway under the unchanged
    **`audit:read`** gate, and `OUTCOMES` joining the portal's pinned
    filter vocabulary behind the existing drift guard; no new routes,
    no new policy actions, no new event types, both contract schemas
    unchanged
- `2026-08-31-audit-reporting-and-export.md`
  - delivers SPEC-046 (v0.28.0): the audit trail gains two read-only
    reporting surfaces that ride the existing **`audit:read`** grant —
    a deterministic summary aggregate over any filter window (bucket
    tables by event type / outcome / service, top actors, and the
    decision-chain counters, zeros included) and a bounded RFC-4180
    CSV export of the filtered envelopes under the new
    **`AUDIT_EXPORT_MAX_ROWS`** cap (default 10000) with honest
    `X-Audit-Export-Truncated` / `X-Audit-Export-Rows` headers; new
    **`audit-summary.schema.json`** contract, gateway pass-through
    (30 s export leg, allowlisted headers), and the portal Audit view
    becomes tabbed (**Events** / **Summary**) with a shared filter
    toolbar, **Export CSV** under the SPEC-040 Blob posture, and a
    vitest drift guard re-syncing the filter vocabulary to the
    contract (20 event types / 7 emitter services); no new policy
    action, no new event type, envelope columns only
- `2026-08-31-post-review-hardening-tool-name-rewrite.md`
  - review-remediation patch (v0.27.6) closing the v0.27.4/v0.27.5
    code review (approve-with-minor): the rewrite's match boundary
    now excludes a leading dot so an already-dotted mention can never
    re-match a pathological suffix key (trailing boundary stays
    word-only so sentence-final names still rewrite), plus four new
    boundary/collision tests; doc review found no findings; portal-
    only, no backend changes
- `2026-08-31-dotted-tool-names-everywhere.md`
  - same-day patch (v0.27.5) broadening v0.27.4: the sanitized →
    dotted tool-name rewrite now covers every rendered surface,
    including inline code spans and fenced blocks — the v0.27.4
    shield assumed configuration surfaces need the sanitized form,
    but the sanitized form has no external consumer and
    `AGENT_GATEWAY_TOOL_AUTO_ALLOW` normalizes dots on input; tool
    lists (which the model backticks) now render dotted too;
    transcripts still keep the model's original words; portal-only,
    no backend changes
- `2026-08-31-dotted-canonical-tool-names-in-chat-prose.md`
  - same-day patch (v0.27.4) in the v0.27 train: chat reply prose and
    incident triage-report summaries now show the registry's dotted
    canonical tool names (`k8s.get_pods`) instead of the sanitized
    form the model writes (`k8s_get_pods`) — a presentation-only,
    render-time rewrite keyed off the `/api/v1/tools` catalog; code
    spans and fenced blocks keep the sanitized form that
    configuration surfaces expect, durable transcripts stay
    untouched, and a failed catalog fetch degrades to no mapping;
    portal-only, no backend changes
- `2026-08-31-chat-markdown-tool-identifier-rendering.md`
  - same-day patch (v0.27.3) from a live test of v0.27.2: the chat
    markdown renderer no longer strips underscores from tool
    identifiers (`k8s_delete_pod` used to render "k8sdeletepod") —
    code fences and inline code spans are fenced from every block/
    inline pass, and the underscore emphasis passes require non-word
    context (CommonMark flanking); escape-first contract and the
    http(s)-only link allow-list untouched; portal-only, no backend
    changes
- `2026-08-30-session-availability-gate-and-gateway-postures.md`
  - same-day patch (v0.27.2) from a live test of v0.27.1: the
    incident-detail **Continue in chat** button now renders disabled
    with an explanatory tooltip whenever the incident's triage session
    is expired, not yet visible, or owned by another operator (gated
    at render time on the caller's own session list; the chat
    **Draft as skill** keeps a 404 toast as a race-window safety net);
    `GET /api/v1/runtime` now carries the platform `version`; the
    identity-service sign-in legs ride the house proxy error model
    (4xx passthrough, 5xx/transport → structured 502) — no routes,
    actions, or event types change
- `2026-08-30-post-release-review-remediation.md`
  - same-day patch (v0.27.1) closing the one High finding from the
    v0.27.0 code & doc review: the incident skill-draft assembler now
    strips the triage `session_id` from the envelope alongside
    `triage_raw`, restoring the "never anyone's session" invariant on
    the incident anchor; the purity fixture carries a session id and
    the assertion pins the strip; spec-trio and release-note wording
    corrected to match — no routes, actions, or event types change
- `2026-08-30-incident-skill-draft-and-preview.md`
  - delivers SPEC-045 (v0.27.0), the seventh R5 slice: a triaged
    incident becomes team-authored guidance — any caller holding the
    new deny-by-default **`incident:skill_draft`** action (dual-gated
    with `incident:read` per the SPEC-043 pattern, granted to the
    operational roles) drafts a validated Skill Format v1 Markdown from
    the incident envelope (minus `triage_raw` and the triage
    `session_id`) plus the validated triage report — never anyone's
    session, never connector dispatches — with a deterministic **409**
    when no validated report
    exists; both entry points (the new incident toolbar action and the
    existing chat session action) now open the validated draft in a
    read-only preview modal (rendered + raw toggle, mode badge,
    Download .md / Discard) before any client-side download; audited
    as **`incident_skill_draft_generated`**; ephemeral by construction
    — nothing about a draft is persisted
- `2026-08-30-skill-authoring-export.md`
  - delivers SPEC-044 (v0.26.0), the sixth R5 slice: one route turns
    the durable record of a session into a validated Skill Format v1
    Markdown draft — digest-only generation input, deterministic
    redaction + cap guardrails, provenance block, and a facts-only
    skeleton degradation that keeps generation 500-free — validated on
    skills-hub's own ingestion code path (new read-only
    `POST /api/v1/skills/validate`) before it reaches the operator,
    then downloaded client-side from the portal's **Draft as skill**
    session action; gated by the new deny-by-default
    **`session:skill_draft`** action (documents-create grant pattern)
    and audited as **`skill_draft_generated`**; ephemeral by
    construction — nothing about a draft is persisted
- `2026-08-29-bounded-pane-review-follow-ups.md`
  - same-day patch (v0.25.2) closing the two minor follow-ups from
    the v0.25.1 code review: the bounded-pane height is single-sourced
    via a `--bounded-pane-max-height` custom property (the CSS rules
    and the overflow comparison can no longer drift apart), and the
    v0.25.1 post-motion re-measure race fix gains a fake-timer
    regression test — portal rendering and tests only, no backend
    runtime change
- `2026-08-29-portal-live-check-polish.md`
  - same-day patch (v0.25.1) remediating the v0.25.0 live-check
    feedback: bounded panes pin their structural chrome (the digest
    tab bar and the narrative collapse header stay visible while only
    the content region scrolls), the **Raw JSON** tab is renamed
    **Digest data** to say what it shows, and the digest reference
    codifies the house layout rule (tables for repeated records,
    description lists for single objects, bullets for long text,
    chips for identifiers) — applied to the incident report Triage
    tab; portal rendering and documentation only, no backend runtime
    change
- `2026-08-29-incident-report-document-type.md`
  - delivers SPEC-043 (v0.25.0), the fifth R5 slice: the operations
    document repository gains its second type — **`incident_report`** —
    a durable, attributed report assembled verbatim from
    incident-service facts (incident envelope, validated triage
    report, connector dispatches) plus the linked triage session's
    digest under the existing two-tier own/foreign posture, with the
    inherited digest-only narrative, draft→publish lifecycle, and
    role-based access matrix; gated by the combination of the existing
    **`documents:create` + `incident:read`** actions — no new policy
    actions, no new audit event types, read-only with respect to
    incident state
- `2026-08-28-post-release-review-remediation.md`
  - same-day patch (v0.24.1) remediating the v0.24.0 review findings:
    the zero-tolerance vitest deprecation guard broadens to cover
    antd's aggregated emission mode (`ConfigProvider warning={{ strict:
    false }}`), plus release-note and tasks.md accuracy polish — test
    and documentation only; no runtime behavior, actions, event
    types, or dependency versions change
- `2026-08-28-dependency-hygiene.md`
  - delivers SPEC-042 (v0.24.0), the fourth R5 slice: the portal
    migrates off every deprecated antd v6 API (**Drawer `width` →
    `size`**, **Alert `message` → `title`**) behind a zero-tolerance
    vitest deprecation guard, applies the managed refresh adopt set
    (**TypeScript 5.9, vite 8 + plugin-react 6, vitest 4, jsdom 30**,
    `engines.node >=22.22.2`) and the **React 19** migration with a
    behavioral gate, and all eight backend products re-lock inside
    their declared ranges (**agentscope 2.0.7.post1**, fastapi 0.141.1,
    uvicorn 0.52.4, cryptography caps raised to 50.x after the
    signing call-site review) — latest stable only, no beta/RC; no new
    routes, actions, event types, or audit changes
- `2026-08-28-components-tech-stack-and-status.md`
  - same-day follow-up polish (v0.23.4) on the Settings component
    table: rows now list the **tech stack underneath** each component
    (React · Ant Design, FastAPI · Python, AgentScope · FastAPI, the
    LLM provider and model, store backends with their server versions,
    policy rules) instead of the redundant component version, and the
    status column adopts one vocabulary — *ready / degraded / not
    ready / unavailable*; informational backend fields only, no new
    actions or event types
- `2026-08-28-platform-components-blurb-prose-voice.md`
  - same-day operator polish patch (v0.23.3): a live **Key platform
    components** table in Settings → Platform (versions and readiness
    from the gateway's health and runtime probes), the AI one-liner
    **blurb** surfaced on Documents list rows, the detail card, and the
    Markdown export, and a prose prompt retuned to a concise,
    human-oriented operator briefing — additive and presentational; no
    new actions, event types, or approval-path change
- `2026-08-28-shift-summary-narrative-expanded.md`
  - same-day portal polish patch (v0.23.2): the AI-generated handover
    narrative in the Documents drawer now opens expanded by default and
    stays collapsible to its header — presentation only; digest, export,
    and audit posture unchanged
- `2026-08-28-mutating-tool-name-regression.md`
  - same-day patch on the SPEC-037/038 signed-execution path (v0.23.1):
    parked mutating calls carried the sanitized model-visible tool name
    into the signed envelope, so the execution worker invoked the
    gateway with `k8s_delete_pod` and every approved `k8s.delete_pod`
    run failed closed with `TOOL_NOT_FOUND`; the park now emits the
    dotted canonical name end-to-end — no new actions or event types
- `2026-08-28-documents-readability-and-digest-reference.md`
  - delivers SPEC-041 (v0.23.0), the third R5 slice: an operator-facing
    digest reference guide, tabbed table-shaped digest rendering in the
    document drawer (tier-aware, Raw JSON retained), bounded scrollable
    digest and prose panes with an expand affordance, and a
    deterministic counts-only summary line computed at creation and
    shown with each document in the lists — no new policy actions or
    audit event types
- `2026-08-28-shift-summary-handover-narrative-export.md`
  - delivers SPEC-040 (v0.22.0), the second R5 slice: a deterministic
    `handover` digest section (decisions, execution outcomes, open
    items, quiet flag), the generated narrative flipped to default
    under a digest-anchoring prompt contract, Documents moved from
    Control to Workspace, and client-side Markdown export for offline
    handover — no new policy actions or audit event types
- `2026-08-27-document-read-audit-integrity.md`
  - same-day patch on the SPEC-039 document repository (v0.21.1):
    document listings are envelope-only (digest/prose omitted) and the
    portal drawer loads full documents through the audited single
    fetch, so cross-owner reads of published documents always emit
    `document_read`; also corrects the guide's deletion wording and
    adds the "Your first shift summary" get-started walkthrough
- `2026-08-27-operations-document-repository.md`
  - delivers SPEC-039 (v0.21.0), the first R5 slice: a platform-owned
    operations document repository — typed substrate with a role-based
    access matrix (draft→publish replaces per-document grants), cap 20
    per owner, 30-day TTL, provenance anchoring, and document audit
    (`document_created` / `document_published` / cross-owner
    `document_read`) behind new deny-by-default `documents:create` /
    `documents:read` actions; Phase 1 ships the shift-summary type
    (deterministic digest with two-tier own/metadata-only foreign
    coverage gated on `approvals:list`, fail-soft digest-only prose
    layer) plus the session-rename (`session:update`) and session-id
    copy add-ons, and the portal Documents control view
- `2026-08-27-isolated-execution-worker.md`
  - delivers SPEC-038 (v0.20.0) and closes R4: approved mutating calls
    leave agent-service via an authenticated internal handoff to the
    new `execution-runtime` worker, which independently re-verifies the
    SPEC-037 envelope signature and parked-arguments digest, executes
    through the tool-gateway under the forwarded confirmer token,
    authors the signed receipt (first-write-wins), and emits the
    correlated execution audit events; blocking bounded-timeout resume
    await, `execution_id`-keyed single-flight idempotency on a pinned
    single replica, fail-closed `worker_unavailable` posture with no
    in-process fallback, and infrastructure-enforced isolation
    (ClusterIP-only, no HTTPRoute, `execution-handoff-secret`)
- `2026-08-27-signed-execution-requests.md`
  - delivers SPEC-037 (v0.19.0): approved mutating calls gain a
    tamper-evident execution chain — HMAC-signed execution requests
    bound to the parked arguments' digest at approval resume (missing
    signing key fails closed), argument-digest verification at the
    invocation boundary, durable execution records and signed receipts
    on the SPEC-031 Postgres posture, `execution_requested` /
    `execution_completed` / `execution_rejected` audit events
    correlated with the decision chain, a read-only receipt badge on
    decided confirmation cards, and the `execution-signing-secret`
    deploy wiring; the isolated execution worker stays Phase 2
- `2026-08-26-live-check-patch.md`
  - v0.18.1 patch from the v0.18.0 live check: the chat markdown
    renderer gains nesting-aware list handling (indented sub-bullets
    nest instead of rendering as literal "- text"; ordered items get
    their `<ol>` back), the SPEC-036 seeded-transcript typewriter is
    reverted (the reveal applies to live arrivals only), and pod-log
    excerpts in replies move to fenced code blocks rendered in a
    fixed-height scrollable box
- `2026-08-26-server-inbox-pagination-and-seeded-reveal.md`
  - delivers SPEC-036 (v0.18.0): the approvals History tab moves to
    server-side pagination (split store queries with a windowed total,
    paginated inbox API, gateway pass-through, server-driven portal
    tab) so decisions past the old 100-row payload cap stay reachable,
    and the typewriter reveal cascades across every reply of a
    cold-seeded transcript instead of only the most recent one
- `2026-08-26-decision-sync-arrival-polish.md`
  - delivers SPEC-035 (v0.17.0): the four v0.16.0 live-test findings —
    transcript segment boundaries (agent-service block join +
    live-stream paragraph break) so resumed headings render, a
    time-based settle window with a visibility kick so slow resumed
    turns land without refresh, progressive arrival reveal with a
    stronger flash and scroll-into-view, session-tag park timing with a
    stale-response guard, plus the approvals banner line and
    History-tab pagination
- `2026-08-26-approval-owner-ux-polish.md`
  - delivers SPEC-034 (v0.16.0): five portal usability enhancements from
    the v0.15.0 live approval test — arrival highlight for post-decision
    content in the owner window, instant session-panel refresh on applied
    decisions, Pending/History tabs in the Approvals view, separated
    inbox entries with structured provenance headers, and a banner note
    on unanswered-request expiry
- `2026-08-26-confirmation-card-turn-anchoring.md`
  - delivers SPEC-033 (v0.15.0): the v0.14.1 live validation found a
    multi-park session stacking every confirmation card under the
    newest turn — parked records now persist their parking turn
    ordinal (additive column with in-place migration), the session
    detail carries it additively, and transcript seeding anchors each
    card under the exchange that parked it, with the legacy
    newest-turn anchoring kept as the fallback for pre-delivery
    records
- `2026-08-25-owner-decision-sync-reseed-patch.md`
  - closes v0.14.1: the SPEC-032 poll applied through `setSession`,
    whose stash-then-restore hands back the stale cached turns for the
    session already on screen — the owner window stayed deaf after an
    external decision; the new `reseedTurns` path replaces live turns
    and the cache entry authoritatively, with regression tests
- `2026-08-25-owner-side-live-decision-sync.md`
  - delivers SPEC-032 (v0.14.0): the owner's open chat window syncs
    externally made decisions live — a bounded, change-gated
    poll-while-pending on the session-detail surface (5s, torn down
    when no card is pending or any stream is active, settle window for
    the trailing resumed-turn content) flips the card with decider
    attribution and surfaces the resumed turn without a refresh;
    portal-only, no backend/contract/policy changes
- `2026-08-25-confirmation-race-and-restart-sweep-patch.md`
  - closes v0.13.1: SPEC-031 review remediations — the confirm route
    persists the durable outcome at claim time (racing approvers get
    `409 already_resolved` even mid-stream of the winner's resume,
    never a bare 404), and the Postgres startup sweep only expires
    pending rows older than the HITL confirmation TTL so a sibling
    replica's restart never kills a live park
- `2026-08-25-approval-inbox-persistent-confirmation.md`
  - delivers SPEC-031 (v0.13.0): durable confirmation lifecycle records
    on the shared Postgres posture (cap 50 per session, cascade delete,
    TTL-scoped startup expiry, registry rehydration), an additive owner-transcript
    `confirmations` session-detail surface so cards survive re-login and
    pod restarts, a decider-scoped approvals inbox
    (`GET /api/v1/approvals/inbox` behind the new `approvals:list`
    action — metadata-only, pending + 30-day history incl. expired),
    structured `409 already_resolved` race semantics, and the portal
    Approvals view with pending-count badge and persistent owner-side
    cards
- `2026-08-25-require-approval-policy-semantics.md`
  - delivers SPEC-030 (v0.12.0): `require_approval` as a first-class,
    enforced policy outcome with approval tiers (`tier_1` operator
    self-confirmation, `tier_2` designated approver with self-approval
    blocked), evaluated in both gateway engines and bridged onto
    `chat:confirm` with structured 403s and blocked-attempt audit;
    default `tier_2` rule on `tools:mutate`, matrix third state
    (`approval_requirements`), portal tier badges + read-only cards,
    and the Settings view restored as a read-only Session & Identity
    panel (add-on R-6)
- `2026-08-25-skills-secret-sync-patch.md`
  - closes v0.11.1: `sync-skills-secrets.sh` preserves
    `SKILLS_AUDIT_CLIENT_SECRET` across its rewrite of the shared
    skills-hub `runtime-secrets.env` (same pattern as the OTLP-header
    preservation), fixing the wipe that 401'd every skills-hub audit
    emission after a plain `make deploy`; version lockstep and
    lockfiles refreshed for the patch
- `2026-08-25-skills-usage-audit-trail.md`
  - delivers SPEC-029 (v0.11.0): skills-hub emits `skill_searched` /
    `skill_retrieved` per authenticated query and one `skills_synced`
    per source per sync cycle via the canonical fire-and-forget emitter
    (fourth parity-guard member), correlated with caller `tool_invoked`
    events through forwarded `x-request-id`; plus the pre-milestone
    review remediation (three operator guides, drift-guard parity
    suite, audit-service 95% / incident-service 92% coverage) and the
    audit-secret rollout-race fix in `sync-audit-secrets.sh`
- `2026-08-24-multimodel-runtime-and-live-discovery.md`
  - closes v0.10.0, the multi-model runtime train: SPEC-024 per-turn
    model selection with session pinning and audit attribution, SPEC-025
    evidence persistence with replayed prop-identical evidence cards,
    SPEC-026 per-provider curated model series with `<PROVIDER>_MODELS`
    override and consolidated `default` runtime profile, SPEC-027
    live `/models` discovery behind a fail-soft ladder (live → memory →
    Postgres → curated), and SPEC-028 the `luban` provider for
    team-hosted OpenAI-compatible servers (Ollama/vLLM/llama.cpp) with
    token auth, an operator hosting guide, and reference Ollama K8s
    manifests; plus four review remediations (confirm-route
    stale-pin degradation, fallback-response provider attribution,
    discovery-cache bootstrap connection leak, Ollama readiness probe
    under token auth)
- `2026-08-23-post-release-ux-hardening.md`
  - closes v0.9.1, the post-SPEC-023 portal UX & stream hardening: fixes
    the stale-session "(no response received)" defect end to end (the
    gateway opens the upstream chat stream eagerly and maps upstream
    4xx→pass-through / 5xx→502; the portal retries once without the
    session id on a 404 so the agent auto-creates a fresh session, and
    tracks server-gone sessions in `missingRef` so they never re-prime the
    pointer), remediates the live-walkthrough UX findings (session-creation
    gating, evidence-card parity, sticky request banner, markdown table
    header/body reconnect, version tag), and reworks the folded sidebar
    into a navigable icon rail. A code + doc review returned approve; its
    two findings (httpx error-body cleanup hardening, a stale drawer-parity
    comment) are remediated here. Patch — no API, contract, or
    deployment-shape change.
- `2026-08-22-portal-framework-rebuild.md`
  - delivers SPEC-023 (v0.9.0): the operator portal rebuilt as a
    Vite + React 18 + TypeScript SPA on antd / Ant Design X — a
    platform-owned SSE contract adapter (schema v6, unit-tested), the
    SPEC-022 multi-session workspace UI (session panel, switch/resume
    with transcripts, anchored confirmation cards, parked-delete 409
    posture, incident deep links), browser voice composition with a
    recognition-language selector (`input_modality=voice` metadata only,
    HITL stays click-gated), full view-migration parity (audit,
    permissions, tools, skills, incidents) with role-scoped navigation,
    immutable-cache hashed assets with a no-store SPA shell, and the
    vanilla trio removed at delivery
- `2026-08-22-post-release-hardening.md`
  - closes v0.8.1: post-v0.8.0 code-review hardening — atomic set-once
    Redis session titles (dedicated NX title key), gateway session-list
    proxy 4xx passthrough parity, twelve new store/proxy tests,
    `is_parked`/`has_pending` dedupe, `select-runtime-profile.sh`
    guard against `mutating-dev`, and the documented
    delete-vs-in-flight-turn limitation; no API or contract changes
- `2026-08-22-multi-session-operator-workspace.md`
  - delivers SPEC-022 (v0.8.0), backend-first: session workspace
    lifecycle API (list cap-50 / title + transcript detail /
    owner-only delete with 404 anti-enumeration and 409 parked) under
    the new deny-by-default `session:list` / `session:delete` actions
    with a durable `session_deleted` audit event; voice-readiness
    `input_modality` contract (metadata only, HITL stays click-gated);
    the SPEC-021 dev opt-in promoted to the committed `mutating-dev`
    kustomize profile; plus two walkthrough fixes closed in-release
    (session-detail proxy 4xx passthrough, audit `EventType` enum
    sync)
- `2026-08-22-bounded-mutating-actions.md`
  - delivers SPEC-021 (v0.7.0): the platform's first write capability
    (`k8s.delete_pod`), triple-gated — tool-gateway risk-tier admission
    behind `GATEWAY_MUTATING_TOOLS_ENABLED`, read-only-by-construction
    agent auto-allow, and SPEC-020 HITL confirmation with `mutating`
    badges on stream schema v6 — under the deny-by-default
    `tools:mutate` action; disabled by default in dev-k8s with opt-in
    RBAC, the Approval & HITL Governance Guide, and a deterministic
    `mutating-demo.sh`
- `2026-08-21-durable-otlp-secret-provisioning.md`
  - closes 0.6.1: fixes the OTLP ingest 401 regression where sibling
    secret-sync scripts wiped `OTEL_EXPORTER_OTLP_HEADERS` from five
    service Secrets; provisioning now merges the header cluster-side
    and file rewrites preserve it, restoring authenticated telemetry
    push to OpenObserve for all seven services
- `2026-08-21-hitl-confirmation-bridging.md`
  - delivers SPEC-020: kernel ASK decisions surface as inline approval
    cards (park/resume bridging via `confirmation_request` /
    `confirmation_result` frames and `POST /api/v1/chat/confirm` under
    the new deny-by-default `chat:confirm` action), platform-owned
    permission gating (the allow-list is the only auto-approval
    surface), TTL-safe expiry, `confirmation_decided` audit events, and
    stream schema v5 full-output evidence transparency
- `2026-08-20-portal-transparency-and-navigation.md`
  - delivers SPEC-019: sectioned portal navigation (Chat / Control /
    Workspace) with auto-hiding sections and a logo-row version chip,
    live permission matrix endpoint (`GET /api/v1/policy/matrix`)
    evaluated from the enforced bundle with server-side role scoping and
    a Permissions view, read-only Tools and Skills inventory views behind
    new platform-gateway proxies, new `policy:read` / `skills:read`
    policy actions for all operational roles, and dev-k8s skills-query
    wiring for the platform-gateway client
- `2026-08-17-r3-incident-triage-and-collaboration.md`
  - delivers Release 3 with SPEC-015: new `incident-service` product
    (Alertmanager webhook + manual intake, fingerprint dedupe, dual-backend
    store), operator-initiated agent triage with validated triage reports,
    pluggable connector framework with the built-in audit sink, read-only
    `incidents.list` / `incidents.get` tools, the portal Incidents panel,
    dev-k8s wiring, and a deterministic e2e demo smoke test
- `2026-08-15-skills-and-grounded-guidance.md`
  - opens Release 2 with SPEC-014: canonical skill contract, new
    `skills-hub` product (federated multi-source ingestion, deterministic
    ranked retrieval, dedicated query-credential registry), read-only
    `skills.search` / `skills.get` / `skills.list` tools in tool-gateway,
    skills discipline in the agent prompt, two adapted open-source sample
    sources, dev-k8s wiring, and a deterministic e2e demo smoke test
- `2026-08-12-durable-audit-trail.md`
  - delivers SPEC-013: canonical audit-event contract, new `audit-service`
    product (in-memory + PostgreSQL stores, retention), authenticated
    fire-and-forget ingestion from three services, `audit:read`-gated query
    API proxied via platform-gateway, and the operator portal audit view
  - ships the operator portal shell redesign alongside: two-column
    sidebar/drawer layout, sidebar-footer user and version cards, and
    accessibility polish
- `2026-08-11-r1-close-operator-guide.md`
  - closes Release 1 with SPEC-012: operator guide suite (getting started,
    configuration reference, troubleshooting, tool configuration, architecture
    overview), policy management tooling (`sync-policy`, `validate-policy`),
    and the completion of all 12 Release 1 specs
- `2026-08-10-r1-hardening-grounded-responses-and-evidence-ux.md`
  - summarizes the Release 1 hardening wave: SPEC-011 completion (grounded
    responses with v3 evidence frames), audit log visibility, cluster-wide
    read-only access, permission allow-list and token-rotation fixes, and
    the portal's inline per-turn evidence/audit UX
- `2026-07-30-release-1-tool-execution-and-service-identity.md`
  - summarizes Release 1 (read-only operations copilot): the SPEC-007 tool
    execution framework and the SPEC-008 broker-mediated token delegation
    that completes the authenticated end-to-end tool path
- `2026-07-26-release-0-runtime-and-dev-k8s-overlays.md`
  - summarizes the current Release 0 runtime/provider refactor and the
    GitOps-oriented development Kubernetes overlay and rollout improvements
