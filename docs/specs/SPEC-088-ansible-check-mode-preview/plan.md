# SPEC-088 Implementation Plan — Ansible Check-Mode Preview

Binding plan approved 2026-12-24 with the spec (OQ-1..OQ-6 ratified exactly
as recommended; target **v0.70.0**). Authorizes implementation to *begin*;
commit/push, version bump, release, and deployment remain separate gates.

## Stages

### Stage 1 — generic `const` validation (R-1 groundwork)

- affected files: `products/tool-gateway/src/tool_gateway/ingestion/mcp_adapter.py`
  (`validate_parameters` + `_validate_object`),
  `products/tool-gateway/tests/test_mcp_adapter.py`
- chosen approach: extend the existing validation subset with `const`
  enforcement at both levels (same dotted-path discipline as SPEC-086 A-1):
  a declared `const` whose value differs from the supplied value returns a
  structured error message → `INVALID_PARAMETERS`, never raises. Schemas
  without `const` validate exactly as before (the whole existing adapter
  suite must pass unchanged — R-4).
- tests: const match/mismatch/missing at top level and nested; type
  mismatch still wins first where both apply; no-const schemas unchanged.

### Stage 2 — binding entry + mock check path (R-1/R-2)

- affected files: `products/tool-gateway/src/tool_gateway/ingestion/ansible_binding.py`
  (second `AdmittedTool`), `shared/platform-ops/gitops/runtime-profiles/ansible-dev/mock_ansible_mcp_server.py`
  (check-mode launch path), binding/registry tests, mock tests
- chosen approach:
  - `ansible.check_job_template` → the same `controller.job_templates_launch_create`
    server operation; schema = the launch's declared keys **plus** required
    `check_mode` `{"type": "boolean", "const": true}`; `risk_level="write"`;
    description carries the plan-facts-only contract (would_change ≠ applied;
    not_checkable reported, never silent no-change; poll the existing reads).
    The real launch entry is untouched (byte-identical pin).
  - registry grounding: confirm two `AdmittedTool` entries may share one
    `server_name` (registry keys by tool name; dispatch uses `server_name`).
    If the seam refuses, surface as an implementation amendment before
    working around it — no silent adapter change.
  - mock: a launch carrying `check_mode=true` records a check job; the first
    `jobs_read` poll flips it terminal with canned **plan facts** — per-task
    verdicts including at least one `not_checkable` task, summary counts,
    `check_mode: true` marker; stdout carries CHECK MODE markers. Non-check
    launches keep the delivered pending→poll→terminal behavior byte-identical.
    The mock never applies anything in either path (machinery proof only).
- tests: admission/tier/allowlist posture (read posture renders the check
  tool absent); const-violation negatives (`false`, `"true"`, missing) →
  `INVALID_PARAMETERS` with zero server contact; check-job plan-fact shape;
  not-checkable honesty; launch regression pin (schema + description + tier).

### Stage 3 — check-mode card (R-3)

- affected files: the SPEC-086 A-2 curated formatter in
  `products/agent-platform` (locate at grounding: the launch-card formatter
  seam), its tests
- chosen approach: recognize `ansible.check_job_template`; headline names
  **CHECK MODE preview (no changes applied)**; template/inventory/extra_vars
  rendering, shape preservation, secret-named-key masking, and the raw
  `parameters` fail-closed wholesale posture inherited unchanged. Real-launch
  card rendering byte-identical (regression pin).
- tests: check card headline + payload; masking on a secret-bearing
  `extra_vars` value; launch-card regression.

### Stage 4 — livecheck leg + evidence (R-5)

- affected files: `shared/platform-ops/e2e/ansible-mcp-check.sh`
- chosen approach: add the check leg — posture-aware discovery names the
  check tool at write tier; preview park → distinct-human approval → check
  job terminal plan facts incl. `not_checkable`; const-violation negative;
  existing launch legs unchanged. Root `make verify` green; gated dev-k8s
  live drive recorded in tasks.md (billable model-driven leg only under the
  established live-verification gate).

### Stage 5 — delivery boundary

- living docs at delivery: tool-configuration guide (check tool row +
  contract), product READMEs, configuration-reference only if a knob changes
  (none planned); CHANGELOG + release note + spec index + roadmap; spec
  status flips; 27-surface bump to 0.70.0; split commits + annotated tag;
  L3 review and push separate gates; deployment a separate gate.

## Test Strategy

- unit: adapter const subset (Stage 1); binding admission/tier/negatives +
  launch regression pin (Stage 2); formatter check card + masking + launch
  regression (Stage 3).
- contract: existing suites pass byte-unchanged — no contract, schema,
  policy-bundle, audit-enum, or portal change (diff guard).
- integration: `ansible-mcp-check.sh` check leg in the mocked livecheck;
  root `make verify` green; dev-k8s live drive evidence in tasks.md.

## Diff Guard

Only the files named above may change: tool-gateway adapter/binding/tests,
ansible-dev mock, agent-platform formatter/tests, the livecheck script,
living docs, and the version-bump surfaces at delivery. Any additional
production surface requires a ratified implementation amendment recorded in
the spec (SPEC-086 A-1/A-2/A-3 precedent).