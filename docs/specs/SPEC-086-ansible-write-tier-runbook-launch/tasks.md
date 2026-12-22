# SPEC-086 Tasks: Ansible Write-Tier Runbook Launch

> **Binding** — approved 2026-12-21; implementation authorized to *begin*.
> Commit/push, version bump, release, and deployment remain separate gates.

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement IDs.

## R-1: Binding promotion (blast-radius scoping)

- [x] Add `AdmittedTool(server_name="controller.job_templates_launch_create",
      name="ansible.launch_job_template", risk_level="write", ...)` to
      `ANSIBLE_ADMITTED_TOOLS` in `ansible_binding.py`
      (`products/tool-gateway/src/tool_gateway/ingestion/ansible_binding.py`)
- [x] Define the gateway-owned `parameters_schema`: `job_template_id` (string,
      required), `inventory` (string, required), `extra_vars` (object, optional,
      fixed declared key set `target_host`/`app_version`, nested `properties`)
- [x] A-1: extend `validate_parameters`/`map_arguments` in `mcp_adapter.py` for
      nested-object declared-key validation + projection (server-agnostic;
      read-tier byte-identical)
      (`products/tool-gateway/src/tool_gateway/ingestion/mcp_adapter.py`)
- [x] Write the tool description: "Launches a runbook job template. Returns a
      job id and initial status (pending) — not a verified success. Poll
      `ansible.get_job` to confirm the terminal outcome."
- [x] Remove `controller.job_templates_launch_create` from `DENIED_SERVER_TOOLS`;
      keep `workflow_job_templates_launch_create` and `projects_update`
- [x] Add the machinery-proof-only comment on the write entry
- [x] Update the module docstring: the binding now admits one write-tier tool
      (was read-only)
- [x] Test: exactly one new write-tier tool admitted; the other two mutating ops
      stay denied (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [x] Test: read-tier posture (no `allow_mutating`) renders byte-identical —
      the write tool is absent
- [x] Test: `map_arguments` forwards only schema-declared keys; an LLM-invented
      `extra_vars` key is dropped
- [x] Test: update the existing "no launch/cancel/update/run/playbook/runbook/
      check/dry" name-filter assertion to allow `ansible.launch_job_template`
      while still denying the other mutating ops

## R-2: Launch→outcome contract

- [x] Extend `mock_ansible_mcp_server.py` with a
      `controller.job_templates_launch_create` tool that records a new job
      (`status="pending"`) and returns `{"job_id": N, "status": "pending"}`
      (`shared/platform-ops/gitops/runtime-profiles/ansible-dev/mock_ansible_mcp_server.py`)
- [x] Mock: on the next `get_job` poll, transition the job to `successful`
      (or `failed` for a designated failure template)
- [x] Mock: `get_job_stdout` returns canned stdout matching the terminal state
- [x] Test: launch result contains `job_id` + `status="pending"`, never
      `status="successful"`
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [x] Test: outcome verification — success, failure (stdout surfaced),
      still-running (pending/unknown) each grade correctly
- [x] Test: a timed-out/unknown launch reconciles by job-state query, never
      re-fires

## R-3: Confirmation-card payload

- [x] A-2: add curated `_cr_ansible_launch_job_template` formatter + register it
      in `_CHANGE_REQUEST_FORMATTERS` (summary names runbook + inventory;
      `extra_vars` shape-preserving with secret-named keys masked)
      (`products/agent-platform/src/agent_service/services/hitl_confirmations.py`)
- [x] Test: `build_change_request("ansible.launch_job_template", ...)` names the
      job template, inventory, and every declared `extra_vars` key/value
      (agent-platform confirmation/card test)
- [x] Test: kernel-side secret masking — the raw `parameters` sibling masks
      `extra_vars` wholesale (fail-closed), so a secret-bearing value never
      reaches the frame/durable record; the formatter masks a secret-named
      `extra_vars` key
- [x] Confirm: no `--check` dry-run surface ships (OQ-6 deferred)

## R-4: Idempotency / double-launch guard

- [x] Test: a double-dispatch attempt against the mock yields one launch record
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [x] Test: the single-flight key derives from the durable claim / approval id,
      not from model-authored arguments
- [x] Test: a timed-out launch reconciles by job-state query; the audit trail
      shows the reconciliation, not a second dispatch

## R-5: Dev/CI machinery proof and identity posture

- [x] Add the machinery-proof-only comment to `ansible.env`
      (`shared/platform-ops/gitops/runtime-profiles/ansible-dev/ansible.env`)
- [x] A-3: reconcile `ansible-mcp-check.sh` to the write tier — enabled
      posture asserts six read tools + `ansible.launch_job_template` at
      `risk_level=write`; denied-verb negative switches to
      `ansible.launch_workflow_job_template`; disabled branch byte-identical
      (`shared/platform-ops/e2e/ansible-mcp-check.sh`)
- [x] Verify: `kustomize build` renders the `ansible-dev` + `mutating-dev`
      profiles with the mock launch tool
- [x] Verify: the mock deploys with the launch-recording surface; CI makes no
      live external call
- [x] Confirm: no configuration enables a production-target write under
      `acting_service`

## R-6: Audit, attribution, and living-docs reconciliation

- [x] Test: audit events for launch/approve/dispatch/outcome join the existing
      families; `execution_id`-keyed exactly-once counting holds
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [x] Test: attribution names the human principal under the dev `acting_service`
      posture
- [x] Policy scenario: the new tool maps to `tools:mutate`; denial for every
      role not explicitly granted
      (`products/tool-gateway/tests/test_policy_scenarios.py`)
- [x] On delivery: update `docs/guides/configuration-reference.md` (the new
      write-tier tool + the `mutating-dev` gate)
- [x] On delivery: update `docs/guides/tool-configuration.md` (the Ansible
      write-tier tool)
- [x] On delivery: update `docs/agentic-aiops-platform/delivery-roadmap.md` (R6
      section)
- [x] On delivery: update `docs/specs/README.md` (flip to `delivered`)
- [x] On delivery: `CHANGELOG.md` entry + release note

## Delivery Gate

- [x] All acceptance criteria in `spec.md` verified
- [x] Living state docs updated (see spec `Impact` section)
- [x] `CHANGELOG.md` entry added referencing SPEC-086
- [x] Spec index in `docs/specs/README.md` updated to `delivered`
- [x] Spec status set to `delivered` (target v0.68.0)
- [x] Root `make verify` green with the shipped diff
- [x] VERSION bump to 0.68.0 across the lockstep surfaces
- [x] Commit/push (after the offered L3 deep review)
- [x] Deployment (separate gate)

## Delivery closure evidence (2026-12-21)

- Release train pushed to `origin/main`: `88855d80` (implementation),
  `5be61e2a` (docs delivery), `6b4e2dd6` (VERSION 0.68.0 lockstep); the
  offered L3 deep review returned no findings before the push.
- `make build` green at the coordinated tag `0.68.0-dev-k8s-6b4e2dd6`
  (clean tree); `make deploy` applied dev-k8s and every platform service +
  both ingestion mocks rolled out on that tag (verified from pod specs,
  zero non-Running pods).
- Post-deploy live check: `STRICT_LIVE=true ansible-mcp-check.sh` PASSED —
  401 on unauthenticated callers; six read tools at `risk_level=read` plus
  `ansible.launch_job_template` at `risk_level=write` under the mutating
  gate; the still-denied workflow launch fails `TOOL_NOT_FOUND`; the launch
  with no parameters fails `INVALID_PARAMETERS` (no launch dispatched);
  all five live reads projected; the mock bearer never appears in any
  tool-result body (`.s86-livecheck.log`).
- Annotated tag `v0.68.0` on the release train's final commit `6b4e2dd6`;
  this closure record is an untagged docs follow-up with its own pre-push
  scan gate.

## Post-release review remediation (2026-12-22, v0.68.1)

Code & doc review of the delivery train `8092195b..4200fec7` (verdict: no
critical security or correctness defect; all hard constraints verified).
Five findings, operator-approved remediation:

- [x] **R-5 full-drive acceptance gap (major).** The A-3 livecheck proves
  registration only; the R-5 criterion (park → distinct-human approval →
  one signed dispatch → launch fact → outcome verification) had no
  demonstrating artifact. Operator chose the full-drive livecheck over an
  inheritance amendment; evidence recorded below after the v0.68.1
  redeploy.
- [x] **Overstated masking claim (minor).** plan.md + the formatter/test
  docstrings claimed a secret under *any* `extra_vars` key never reaches
  the record in plaintext; scoped to the ratified A-2 guarantee
  (secret-named keys masked in the projection; generically-named values
  render verbatim by design; raw `parameters` masks wholesale).
- [x] **Mock job-id race (minor, dev/CI).** `_NEXT_JOB_ID += 1` replaced
  with `itertools.count(2)` — atomic under the GIL; smoke proves 20
  concurrent launches draw 20 distinct ids.
- [x] **Depth-1 projection vs recursive validation (nit).** Extracted
  recursive `_project_object` mirroring `_validate_object`; depth-2
  regression test pins the pairing (no shipped binding declares depth-2
  objects — read-tier behavior unchanged).
- [x] **Release-note trailing newline (nit).**

Verification: tool-gateway **1106 passed** (76 subtests; +1 depth-2 test),
`test_hitl_confirmations.py` **130 passed**, mock smoke PASSED (launch →
pending → poll → successful; failure template → failed + fatal stdout;
canned job 1 unchanged; concurrency proof), `make docs-check` +
`validate-version` PASS.

### R-5 full-drive evidence (2026-12-22, v0.68.1 `0.68.1-dev-k8s-75e6e273`)

Browser-driven portal drive against dev-k8s, one continuous run (portal
`aiops.luban.metasync.cc`):

- Session `ses-2c698026-e554-423b-9e93-6bdc6b476b6e`, owner
  **luban-operator**; request: launch job template 10 against inventory
  demo with `extra_vars` `target_host=mock-host-01`,
  `app_version=1.2.3`, then poll `ansible.get_job`.
- **Park**: confirmation `25c2f8b4-d165-4f31-87fd-dc048ac8c0c6`, tier_2
  (`require-approval-tools-mutate`), curated A-2 card verified verbatim:
  `job_template_id` 10, `inventory` demo, `extra_vars.target_host`
  mock-host-01, `extra_vars.app_version` 1.2.3 — mutating / approver
  required.
- **Distinct-human approval**: `confirmation_records` decider
  **luban-approver** ≠ owner, decision approve, decided
  2026-12-22T02:28:17Z; gateway `confirmation_decided` outcome allow.
- **Exactly one signed dispatch**: one `execution_id`
  `d8535dc0-2f1d-4f88-91d9-a8e8bbad7700` — agent-service
  `execution_requested` (args_digest `921cc310…`) → execution-runtime
  `dispatch_claimed` → `result_recorded` succeeded → agent-service
  `execution_completed` succeeded; tool-gateway `tool_invoked`
  `ansible.launch_job_template` **risk_level=write**,
  **target_identity_mode=acting_service**, same execution_id, one row.
- **Launch fact + outcome**: mock returned job **2** (pending); the
  follow-up `ansible.get_job` poll (confirmation
  `919f7d57-03d2-4032-8cef-09f23bf8d69c`, also approved by
  luban-approver) returned terminal **successful**; the final assistant
  reply reports job 2 successful with the poll payload.
- Screenshots: `.qoder/s861-fulldrive-08-launch-card.png` (decided card,
  approved-by line), `-09-approver-approved.png` (approver inbox
  history), `-10-final-outcome.png` (final transcript with job id +
  terminal status).

Drive observations (pre-existing behavior, not SPEC-086 regressions;
no code change in this train — both scoped for ratification in the
[approval-lifecycle consistency spike](../../workspace/approval-lifecycle-consistency-spike.md),
2026-12-22):

- In the mutating-dev posture **any** parked batch bridges to tier_2,
  even a read-only call: `kernel_confirmations.py` passes the whole
  toolkit risk map and `HitlConfirmationBatch.highest_action()` takes
  the strictest action over it, so read pre-checks/polls also need the
  designated approver. Conservative fail-closed; kernel untouched by
  SPEC-086.
- A first drive attempt (session `ses-a81aedc1-…`) was lost to a
  host-sleep gap: the 10-minute confirmation TTL expired the first
  park, and the ~8.5 h idle exceeded the session store's 1-hour TTL
  (`session_store.py`), evicting the live session (GET 404) while the
  durable `sessions` row remained and the second confirmation stayed
  orphaned as `pending` in `confirmation_records`. Expected dev-store
  behavior; the successful drive above ran continuously within TTLs.
