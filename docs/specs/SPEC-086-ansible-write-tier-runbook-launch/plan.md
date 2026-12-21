# SPEC-086 Plan: Ansible Write-Tier Runbook Launch

> **Binding** — approved 2026-12-21; implementation authorized to *begin*.
> Commit/push, version bump, release, and deployment remain separate gates.

## Approach

The boundary study's key finding (verified in code at v0.67.2): the
park/mutate gate is **risk-tier-driven and connector-agnostic**, so a
write-tier MCP tool inherits HITL park/resume, `tools:mutate` policy, signed
execution, isolated worker, durable claim, and kernel-side masking with **no
connector HITL code**. The net-new work is:

1. **Binding config** — one new `AdmittedTool` entry at `risk_level="write"`
   in `ansible_binding.py`, with a gateway-owned bounded `parameters_schema`;
   remove `controller.job_templates_launch_create` from `DENIED_SERVER_TOOLS`.
2. **Mock extension** — add a `controller.job_templates_launch_create` tool to
   `mock_ansible_mcp_server.py` that records launches and returns a job id +
   `status="pending"`, then transitions to `successful`/`failed` on subsequent
   `get_job` polls.
3. **Four write-tier contracts** — launch→outcome (binding description + agent
   polling), confirmation-card payload (inherited HITL card), idempotency
   (inherited durable claim), blast-radius scoping (gateway-owned schema).
4. **Tests + policy scenario** — prove the write tool parks, denies for
   ungranted roles, launches exactly once, and verifies outcome via reads.

The adapter (`mcp_adapter.py`) gains **one bounded, server-agnostic
extension** (amendment A-1, ratified 2026-12-21): nested-object declared-key
validation + projection, so a bounded `extra_vars` object forwards only its
declared keys. **No launch→outcome logic** enters the adapter — OQ-6 holds:
that contract lives in the binding (tool description + result semantics) and
the agent (polling read tools). The agent-platform confirmation service gains
a **curated card formatter** (amendment A-2, ratified 2026-12-21) so the
approval card names the runbook/inventory/`extra_vars`; the kernel is
unchanged.

## Design Per Requirement

### R-1: Binding promotion (blast-radius scoping)

- **Affected files:** `products/tool-gateway/src/tool_gateway/ingestion/ansible_binding.py`,
  `products/tool-gateway/src/tool_gateway/ingestion/mcp_adapter.py` (A-1
  nested-key projection)
- **Chosen approach:** Add one `AdmittedTool` entry to `ANSIBLE_ADMITTED_TOOLS`:
  - `server_name="controller.job_templates_launch_create"`
  - `name="ansible.launch_job_template"`
  - `risk_level="write"`
  - `category=CATEGORY`
  - `parameters_schema`: gateway-owned, declaring `job_template_id` (string,
    required), `inventory` (string, required), `extra_vars` (object, optional,
    with a fixed declared key set pinned at implementation: `target_host`
    (string) and `app_version` (string) — the deploy-runbook variables the
    mock's `Deploy App` template consumes). The schema declares nested
    `properties` for `extra_vars`; the A-1 adapter extension validates and
    projects nested declared keys only, so an LLM-invented argument — at the
    top level **or inside `extra_vars`** — can never reach the server.
  - `description`: explicitly states "Launches a runbook job template. Returns
    a job id and initial status (pending) — **not** a verified success. Poll
    `ansible.get_job` to confirm the terminal outcome."
  - Remove `controller.job_templates_launch_create` from `DENIED_SERVER_TOOLS`;
    the other two (`workflow_job_templates_launch_create`, `projects_update`)
    stay.
- **Alternatives considered:** Promoting workflow-launch too (rejected —
  OQ-1: one op first, named-need trigger for the rest). Dynamic/server-sourced
  schema (rejected — OQ-3: the injection surface must stay fixed at config
  time).
- **Inherited backstop:** `ToolRegistry.register` refuses non-read tier unless
  `allow_mutating` is set (`GATEWAY_MUTATING_TOOLS_ENABLED`). The read-tier
  posture (base, `mutating-dev` off) renders byte-identical — the tool is
  absent, not merely denied.

### R-2: Launch→outcome contract

- **Affected files:** `ansible_binding.py` (tool description),
  `mock_ansible_mcp_server.py` (launch tool + job-state transition),
  `products/tool-gateway/tests/test_ansible_mcp_ingestion.py` (outcome tests)
- **Chosen approach (OQ-2: launch-and-return):** The adapter's `_normalize`
  returns the server's structured content as `status="success"` with
  `data={"job_id": N, "status": "pending"}`. This means "the launch was
  accepted", not "the runbook succeeded". The binding's tool description makes
  this explicit. The agent polls `ansible.get_job` / `ansible.get_job_stdout`
  to verify the terminal outcome. No adapter code change.
- **Mock design:** The launch tool records a new job with `status="pending"`,
  returns `{"job_id": N, "status": "pending"}`. On the next `get_job` poll,
  the mock transitions the job to `successful` (or `failed` for a designated
  failure template). `get_job_stdout` returns canned stdout matching the
  terminal state.
- **No-false-success:** The launch result never contains `status="successful"`;
  a failed job surfaces as `status="failed"` with stdout; a still-running job
  is `status="pending"` — never fabricated as success.
- **Alternatives considered:** Launch-and-poll-until-terminal inside the tool
  (rejected — OQ-2: adds kernel control flow, keeps the connector thin).

### R-3: Confirmation-card payload

- **Affected files:** `products/agent-platform/src/agent_service/services/hitl_confirmations.py`
  (A-2 curated formatter `_cr_ansible_launch_job_template` + registration in
  `_CHANGE_REQUEST_FORMATTERS`); agent-platform confirmation/card tests (card
  payload + masking assertions)
- **Chosen approach:** The inherited `GatewayPermissionMiddleware` parks the
  write-tier call as `PermissionBehavior.ASK` → `RequireUserConfirmEvent`.
  Because the delivered fail-closed masking (SPEC-055 R-7) masks every
  parameter of an uncurated tool, a curated formatter (mirroring
  `_cr_http_post`) is required for a meaningful card: summary names the
  runbook + inventory; fields render `job_template_id`/`inventory` verbatim
  and `extra_vars` shape-preserving with secret-named keys masked
  (`_mask_secret_keys`). The raw `parameters` sibling still masks `extra_vars`
  wholesale via the inherited `redact_parameters` (fail-closed) — no
  secret-bearing value reaches the frame or the durable record through the
  raw `parameters`. In the projection, secret-named `extra_vars` keys are
  masked; a value under a generically-named declared key renders verbatim by
  design (the ratified A-2 trade-off, as for `http.post` body values —
  SPEC-055 R-7: a secret in a generically-named field is invisible to
  `is_secret_param`). That scoped guarantee is the masking proof. The
  formatter is a display projection, never a signing input (`args_digest`
  unchanged).
- **Dry-run preview:** Deferred (OQ-6). No `--check` surface ships.
- **Alternatives considered:** Shipping dry-run preview in this slice
  (rejected — adds `--check` mode + non-checkable-module complexity not needed
  for the machinery proof).

### R-4: Idempotency / double-launch guard

- **Affected files:** inherited durable claim / worker (no product change);
  `products/tool-gateway/tests/test_ansible_mcp_ingestion.py` (double-dispatch
  test)
- **Chosen approach (OQ-4):** The worker's at-most-one-dispatch property
  (SPEC-038/063) is inherited: the durable claim ensures exactly one dispatch
  per approved card. A re-park/resume doesn't re-fire because the claim is
  already consumed. The single-flight key derives from the durable claim /
  approval id, never from model-authored arguments. A timed-out launch
  reconciles by querying `ansible.get_job` — never re-fires.
- **Test:** A double-dispatch attempt against the mock yields one launch
  record; the audit trail shows the reconciliation, not a second dispatch.
- **Alternatives considered:** Model-authored idempotency key (rejected —
  OQ-4: the key must derive from the durable claim, not from untrusted args).

### R-5: Dev/CI machinery proof and identity posture

- **Affected files:** `shared/platform-ops/gitops/runtime-profiles/ansible-dev/mock_ansible_mcp_server.py`
  (launch tool), `shared/platform-ops/gitops/runtime-profiles/ansible-dev/ansible.env`
  (machinery-proof-only comment), `ansible_binding.py` (machinery-proof-only
  comment on the write entry), `shared/platform-ops/e2e/ansible-mcp-check.sh`
  (A-3: write-tier reconciliation — the dev overlay merges `mutating-dev`, so
  the enabled-posture assertions admit the write tool; the denied-verb
  negative switches to `ansible.launch_workflow_job_template`; the
  disabled-posture branch stays byte-identical)
- **Chosen approach:** Extend the existing mock with a
  `controller.job_templates_launch_create` tool. The `ansible-dev` and
  `mutating-dev` profiles are already merged into dev-k8s. The dev write runs
  under `acting_service` (the binding's default `target_identity_mode`),
  flagged "machinery proof only — never a production posture" on every surface.
  The production `user_delegated` path stays gated on SPEC-070/DI-070.
- **Livecheck:** A mocked leg inside `make verify` (the existing
  `test_ansible_mcp_ingestion.py` patterns); any billable/live leg separately
  authorized per the SPEC-084 pattern. CI makes no live external call.
- **Alternatives considered:** Building a new mock from scratch (rejected —
  the existing mock is reusable with a launch-tool addition).

### R-6: Audit, attribution, and living-docs reconciliation

- **Affected files:** inherited audit family (no product change);
  `docs/guides/configuration-reference.md`, `docs/guides/tool-configuration.md`,
  `docs/agentic-aiops-platform/delivery-roadmap.md`, `docs/specs/README.md`,
  `CHANGELOG.md`, release note
- **Chosen approach:** `audit_attribution` already folds in
  `target_identity_mode` and `failure_class`. The existing write-tier audit
  family covers the new tool. No new event type. `execution_id`-keyed
  exactly-once counting (the SPEC-084 dual-emitter amendment) holds.
- **Alternatives considered:** New audit event type for launch (rejected —
  OQ-6: the existing family suffices).

## Sequencing And Dependencies

1. **R-1 binding promotion** — depends on nothing (config-only change)
2. **R-5 mock extension** — depends on nothing (parallel with R-1)
3. **R-2/R-3/R-4 tests** — depend on R-1 + R-5 (the write tool + mock launch
   surface must exist)
4. **R-6 docs reconciliation** — depends on R-1..R-5 being implemented
5. **Delivery gate** — `make verify` green, version bump, commit/push, release

## Test Strategy

- **Unit tests** (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`):
  - the new write tool is admitted at `risk_level="write"`; the other two
    mutating ops stay denied
  - the read-tier posture (no `allow_mutating`) renders byte-identical — the
    write tool is absent
  - `map_arguments` forwards only schema-declared keys; an LLM-invented
    `extra_vars` key is dropped
  - the launch result contains `job_id` + `status="pending"`, never
    `status="successful"`
  - outcome verification: success, failure (stdout surfaced), still-running
  - double-dispatch attempt yields one launch record
  - secret-bearing `extra_vars` value is masked in the card payload
- **Policy scenario** (`products/tool-gateway/tests/test_policy_scenarios.py`):
  - the new tool maps to `tools:mutate`; denial for every role not explicitly
    granted
- **Contract tests:** no schema change (the tool schema is gateway-owned; no
  v2 stream-contract change)
- **Integration / overlay validation:** `kustomize build` renders the
  `ansible-dev` + `mutating-dev` profiles; the mock deploys with the launch
  tool

## Rollout And Migration

- **Deployment:** the `ansible-dev` + `mutating-dev` profiles are already
  merged into dev-k8s; the mock extension ships as a ConfigMap update. No new
  infrastructure.
- **Backward compatibility:** the read-tier posture is byte-identical (the
  write tool is absent when `allow_mutating` is off). Existing read tools
  unchanged.
- **Rollback:** remove the write `AdmittedTool` entry from the binding; the
  mock's launch tool becomes unreachable (absent from the allowlist). No
  data migration.
- **Production gate:** the production `user_delegated` write path stays gated
  on SPEC-070/DI-070. This spec ships the dev/CI machinery, not the
  production-governance-correct write path.
