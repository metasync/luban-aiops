# SPEC-086 Tasks: Ansible Write-Tier Runbook Launch

> **Binding** — approved 2026-12-21; implementation authorized to *begin*.
> Commit/push, version bump, release, and deployment remain separate gates.

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement IDs.

## R-1: Binding promotion (blast-radius scoping)

- [ ] Add `AdmittedTool(server_name="controller.job_templates_launch_create",
      name="ansible.launch_job_template", risk_level="write", ...)` to
      `ANSIBLE_ADMITTED_TOOLS` in `ansible_binding.py`
      (`products/tool-gateway/src/tool_gateway/ingestion/ansible_binding.py`)
- [ ] Define the gateway-owned `parameters_schema`: `job_template_id` (string,
      required), `inventory` (string, required), `extra_vars` (object, optional,
      fixed declared key set)
- [ ] Write the tool description: "Launches a runbook job template. Returns a
      job id and initial status (pending) — not a verified success. Poll
      `ansible.get_job` to confirm the terminal outcome."
- [ ] Remove `controller.job_templates_launch_create` from `DENIED_SERVER_TOOLS`;
      keep `workflow_job_templates_launch_create` and `projects_update`
- [ ] Add the machinery-proof-only comment on the write entry
- [ ] Update the module docstring: the binding now admits one write-tier tool
      (was read-only)
- [ ] Test: exactly one new write-tier tool admitted; the other two mutating ops
      stay denied (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [ ] Test: read-tier posture (no `allow_mutating`) renders byte-identical —
      the write tool is absent
- [ ] Test: `map_arguments` forwards only schema-declared keys; an LLM-invented
      `extra_vars` key is dropped
- [ ] Test: update the existing "no launch/cancel/update/run/playbook/runbook/
      check/dry" name-filter assertion to allow `ansible.launch_job_template`
      while still denying the other mutating ops

## R-2: Launch→outcome contract

- [ ] Extend `mock_ansible_mcp_server.py` with a
      `controller.job_templates_launch_create` tool that records a new job
      (`status="pending"`) and returns `{"job_id": N, "status": "pending"}`
      (`shared/platform-ops/gitops/runtime-profiles/ansible-dev/mock_ansible_mcp_server.py`)
- [ ] Mock: on the next `get_job` poll, transition the job to `successful`
      (or `failed` for a designated failure template)
- [ ] Mock: `get_job_stdout` returns canned stdout matching the terminal state
- [ ] Test: launch result contains `job_id` + `status="pending"`, never
      `status="successful"`
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [ ] Test: outcome verification — success, failure (stdout surfaced),
      still-running (pending/unknown) each grade correctly
- [ ] Test: a timed-out/unknown launch reconciles by job-state query, never
      re-fires

## R-3: Confirmation-card payload

- [ ] Test: the parked card's rendered payload names the job template,
      inventory, and every declared `extra_vars` key/value
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [ ] Test: kernel-side secret masking applies to a secret-bearing `extra_vars`
      value in the card payload
- [ ] Confirm: no `--check` dry-run surface ships (OQ-6 deferred)

## R-4: Idempotency / double-launch guard

- [ ] Test: a double-dispatch attempt against the mock yields one launch record
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [ ] Test: the single-flight key derives from the durable claim / approval id,
      not from model-authored arguments
- [ ] Test: a timed-out launch reconciles by job-state query; the audit trail
      shows the reconciliation, not a second dispatch

## R-5: Dev/CI machinery proof and identity posture

- [ ] Add the machinery-proof-only comment to `ansible.env`
      (`shared/platform-ops/gitops/runtime-profiles/ansible-dev/ansible.env`)
- [ ] Verify: `kustomize build` renders the `ansible-dev` + `mutating-dev`
      profiles with the mock launch tool
- [ ] Verify: the mock deploys with the launch-recording surface; CI makes no
      live external call
- [ ] Confirm: no configuration enables a production-target write under
      `acting_service`

## R-6: Audit, attribution, and living-docs reconciliation

- [ ] Test: audit events for launch/approve/dispatch/outcome join the existing
      families; `execution_id`-keyed exactly-once counting holds
      (`products/tool-gateway/tests/test_ansible_mcp_ingestion.py`)
- [ ] Test: attribution names the human principal under the dev `acting_service`
      posture
- [ ] Policy scenario: the new tool maps to `tools:mutate`; denial for every
      role not explicitly granted
      (`products/tool-gateway/tests/test_policy_scenarios.py`)
- [ ] On delivery: update `docs/guides/configuration-reference.md` (the new
      write-tier tool + the `mutating-dev` gate)
- [ ] On delivery: update `docs/guides/tool-configuration.md` (the Ansible
      write-tier tool)
- [ ] On delivery: update `docs/agentic-aiops-platform/delivery-roadmap.md` (R6
      section)
- [ ] On delivery: update `docs/specs/README.md` (flip to `delivered`)
- [ ] On delivery: `CHANGELOG.md` entry + release note

## Delivery Gate

- [ ] All acceptance criteria in `spec.md` verified
- [ ] Living state docs updated (see spec `Impact` section)
- [ ] `CHANGELOG.md` entry added referencing SPEC-086
- [ ] Spec index in `docs/specs/README.md` updated to `delivered`
- [ ] Spec status set to `delivered` (target v0.68.0)
- [ ] Root `make verify` green with the shipped diff
- [ ] VERSION bump to 0.68.0 across the lockstep surfaces
- [ ] Commit/push (after the offered L3 deep review)
- [ ] Deployment (separate gate)
