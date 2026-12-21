# Ansible Write-Tier Runbook Launch — Runbooks as Typed Tools (v0.68.0)

Date: 2026-12-21

The R6 write-tier machinery proof delivering **SPEC-086**: one Ansible
runbook-launch operation (`controller.job_templates_launch_create`) promoted
from *denied* to *admitted at `risk_level="write"`* as
`ansible.launch_job_template`, through the delivered SPEC-069 server-agnostic
MCP-ingestion adapter. The boundary study's key finding held: the fast-follow
inherits the **already-shipped** write-tier machinery (HITL park/resume,
`tools:mutate` deny-by-default, signed execution, isolated worker, durable
claim, kernel-side masking) — no new approval subsystem. All seven Open
Questions were ratified exactly as recommended; three implementation
amendments were ratified at grounding when the draft's "mostly binding
config" premise met delivered realities.

**Dev/CI only.** Every surface is flagged *machinery proof only — never a
production posture*: the dev launch runs against the in-cluster mock under
`acting_service` behind the `mutating-dev` gate. The production user-delegated
write path remains gated on SPEC-070/DI-070.

## What changed

- **R-1 binding promotion.** The seventh admitted Ansible tool, registered
  only when `GATEWAY_MUTATING_TOOLS_ENABLED=true`; in the read posture it is
  absent from discovery and invoke. Gateway-owned bounded schema:
  `job_template_id` + `inventory` required; `extra_vars` an object with the
  fixed declared key set `target_host`/`app_version`. Workflow launch and
  project update stay denied; no `--check` dry-run surface ships (OQ-6
  deferred).
- **R-2 launch→outcome contract.** Launch-and-return: the result is a job id
  + initial status (pending), never a verified success; the tool description
  directs the agent to poll `ansible.get_job` / `ansible.get_job_stdout` for
  the terminal outcome. The mock records launches and transitions them on
  first poll (successful, or failed for the designated failure template)
  with matching terminal stdout.
- **R-3 / A-2 curated approval card.** `_cr_ansible_launch_job_template`
  names the runbook + inventory verbatim and projects `extra_vars`
  shape-preserving with secret-named keys masked — the generic fail-closed
  fallback would have rendered `***` for every field (approval theatre).
  The raw `parameters` sibling still masks `extra_vars` wholesale; the
  projection is display-only and never mutates the signing input.
- **R-4 double-launch guard.** The single-flight key derives from the
  durable claim / approval id, never model-authored arguments; at-most-one
  dispatch is the inherited SPEC-038/063 worker property. A timed-out launch
  reconciles by job-state query — tests prove one launch record and an audit
  trail showing the query, not a second dispatch.
- **A-1 adapter nested-key projection.** `validate_parameters` /
  `map_arguments` gain server-agnostic recursive validation +
  declared-keys-only projection for object-typed properties with declared
  nested `properties` (dotted error paths). An LLM-invented key inside
  `extra_vars` is dropped; read-tier behavior is byte-identical.
- **R-5 / A-3 dev machinery + livecheck.** `ansible.env` carries the
  machinery-proof-only note; `ansible-mcp-check.sh` is posture-aware — with
  mutating enabled it asserts six reads plus the launch at `risk_level=write`
  and proves registration via an `INVALID_PARAMETERS` negative that never
  dispatches a launch; the denied-verb negative rides the still-denied
  workflow launch. The disabled branch is byte-identical.
- **R-6 audit / policy.** Launch audit rides the existing families (five
  fields, `risk_level=write`, `target_identity_mode=acting_service`); no
  secret-bearing `extra_vars` value reaches audit or logs. Policy scenarios
  prove `tools:mutate` deny-by-default: only the explicitly granted trio
  allows; developer, read-only-observer, auditor, and operator×diagnostician
  deny.

## What did NOT change

- No contract, policy-rule, audit-vocabulary, wire-protocol, portal, or ADR
  change; no new audit event type.
- The kernel, HITL machinery, signed-execution, worker, and claim subsystems
  are untouched (the A-2 formatter is a display projection in the
  confirmation service).
- Read-tier posture (mutating flag off) is byte-identical to v0.67.2; the
  mock's read surface (two templates, job 1) is unchanged.
- No configuration enables a production-target write under `acting_service`.

## Files touched

| File | Change |
|------|--------|
| `products/tool-gateway/src/tool_gateway/ingestion/ansible_binding.py` | R-1 write AdmittedTool + deny-list reduction |
| `products/tool-gateway/src/tool_gateway/ingestion/mcp_adapter.py` | A-1 nested validation + projection |
| `products/tool-gateway/tests/test_ansible_mcp_ingestion.py` | Updated posture assertions + launch/reconciliation/audit-policy tests |
| `products/tool-gateway/tests/test_policy_scenarios.py` | SPEC-086 `tools:mutate` scenarios |
| `products/agent-platform/src/agent_service/services/hitl_confirmations.py` | A-2 curated formatter |
| `products/agent-platform/tests/test_hitl_confirmations.py` | Seven approval-card proofs |
| `shared/platform-ops/gitops/runtime-profiles/ansible-dev/mock_ansible_mcp_server.py` | Launch-recording tool + poll transition + stdout |
| `shared/platform-ops/gitops/runtime-profiles/ansible-dev/ansible.env` | Machinery-proof-only note |
| `shared/platform-ops/e2e/ansible-mcp-check.sh` | A-3 posture-aware write-tier assertions |
| `docs/specs/SPEC-086-*/spec.md`, `plan.md`, `tasks.md` | A-1..A-3 records; status → delivered |
| `docs/specs/README.md`, `docs/agentic-aiops-platform/delivery-roadmap.md` | Delivered flips (R6) |
| `docs/guides/configuration-reference.md`, `docs/guides/tool-configuration.md` | Write-tier tool + mutating gate + livecheck behavior |

## Verification

- Root `make verify` exit 0 with the shipped diff: tool-gateway **1105
  passed** (76 subtests), agent-platform **2558 passed** (32 subtests), all
  other product legs green, 7 overlays rendered, docs/policy/version/secret
  checks passed, custody/delegated proofs passed, SPEC-063 crash campaign
  **797 passed** (43:41).
- `kustomize build --load-restrictor LoadRestrictionsNone
  shared/platform-ops/gitops/dev-k8s` renders the mock launch tool with both
  `GATEWAY_ANSIBLE_MCP_ENABLED` and `GATEWAY_MUTATING_TOOLS_ENABLED` true.
- Mock smoke: launch → pending → poll → successful; failure template →
  failed with fatal stdout; job 1 read surface unchanged.
- Implementation commit `88855d80`; VERSION bumped in lockstep (`make
  validate-version`).

## Operator action

None required. The dev launch is opt-in machinery already merged by
`mutating-dev` + `ansible-dev` in dev-k8s; a real-AAP validation run keeps
`GATEWAY_MUTATING_TOOLS_ENABLED=false` (see the tool-configuration runbook).
A production write path awaits SPEC-070/DI-070; push and deployment remain
separate gates.
