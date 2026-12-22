# SPEC-086: Ansible Write-Tier Runbook Launch — Runbooks as Typed Tools (Layer-2 Fast-Follow)

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-18
- approved: 2026-12-21
- delivered: 2026-12-21 as v0.68.0
- release slice: R6 external-system integration via MCP ingestion; target
  **v0.68.0**, pinned on approval
- related ADRs: ADR-0007 (one gate per mutating flow), ADR-0010 (signed
  execution envelopes), ADR-0011 (composition carries no authority), ADR-0013
  (durable single-use execution claims), ADR-0016 (JIT outbound OAuth —
  production identity path via SPEC-070/DI-070)
- promoted from: [Ansible write-tier fast-follow boundary
  study](../../workspace/ansible-write-tier-fastfollow-spike.md) (2026-10-19)
- lineage: [SPEC-069](../SPEC-069-ansible-read-tier-mcp-ingestion-pilot/spec.md)
  OQ-2 (the deliberate two-layer model) and its Non-Goal "Layer-2 runbook
  execution (runbooks as typed tools)";
  [mcp-ingestion-spike.md](../../workspace/mcp-ingestion-spike.md) §6.2
  (bundled-mutation blast radius / uncertain outcome / idempotency) and §5
  (connector invariants)

> **Approved 2026-12-21:** the operator ratified all seven Open Questions
> exactly as recommended (`draft → approved`); target **v0.68.0** is pinned
> and the binding [plan](plan.md) / [tasks](tasks.md) authorize implementation
> to *begin*. Commit/push, version bump, release, and deployment remain
> separate gates.

---

## Summary

Promote **one** Ansible runbook-launch operation
(`controller.job_templates_launch_create`) from *denied* to *admitted at
`risk_level="write"`* through the delivered SPEC-069 server-agnostic
MCP-ingestion adapter, so a runbook becomes a single typed tool behind the
**already-shipped** write-tier machinery (HITL park/resume, `tools:mutate`
policy, signed execution, isolated worker, durable claim, kernel-side
masking). The net-new work is the four write-tier contracts the boundary
study isolated — launch→outcome, confirmation-card payload, idempotency /
double-launch guard, and blast-radius scoping — plus a dev/CI machinery proof
against the existing `ansible-dev` in-cluster mock.

## Motivation

- **The read tier is delivered and live-validated** (SPEC-069, v0.48.0): six
  read tools projected from AAP's `controller.*` operationIds, deny-by-default,
  proven against the self-provisioned `ansible-dev` mock. Its Non-Goals
  explicitly name this Layer-2 write-tier fast-follow.
- **The diagnose→act loop is now proven end-to-end on the real cluster**
  (SPEC-084 Drive A/B, SPEC-085 seam, v0.66.0–v0.67.2): multi-step gated
  plans, step-scoped postcheck attribution, masking-robust grading, and
  recovery settling all ship. The machinery a write-tier external tool needs
  is delivered and field-soaked.
- **The boundary study (2026-10-19) found the fast-follow is mostly binding
  config + four design contracts, not a new approval subsystem**: the
  park/mutate gate is risk-tier-driven and connector-agnostic
  (`RISK_LEVEL_ACTIONS` maps `"write"` → `tools:mutate`; the gateway mutate
  gate and the `GatewayPermissionMiddleware` park happen *above* the
  connector), and the registry already refuses a non-read tier unless
  mutating tools are enabled — so a write tool plugs into the existing
  `mutating-dev` runtime-profile gate.
- **This is the smallest new-code surface of the remaining R6 directions** —
  it extends a shipped connector and needs no new infrastructure, unlike the
  Windows host study (unsolved UI-verification boundary) or SPEC-067's
  PDI-entitlement-gated fast-follows.
- **Why now (R4 arc closed):** v0.67.2 closed the approval-gated bounded-action
  usability-hardening train; the next natural extension of the proven
  diagnose→act loop is real external-system *action* through the governed
  tool path — R6's stated theme.

## Requirements

Each requirement is stable once the spec is `approved` and carries testable
acceptance criteria.

### R-1: Binding promotion of one runbook-launch op (blast-radius scoping)

Promote `controller.job_templates_launch_create` from `DENIED_SERVER_TOOLS`
to an admitted entry at `risk_level="write"` in the Ansible binding, with a
**gateway-owned bounded `parameters_schema`**: declared keys only, so an
LLM-invented argument (including `extra_vars`) can never reach the server
(`map_arguments` forwards only schema-declared keys). Workflow-template
launch and project-update **stay denied** until a named need.

Acceptance criteria:

- exactly one new admitted write-tier tool exists in the Ansible binding;
  `controller.workflow_job_templates_launch_create` and
  `controller.projects_update` remain in `DENIED_SERVER_TOOLS`
- the tool's `parameters_schema` is gateway-owned, enumerates every
  forwardable key, and bounds `extra_vars` to a declared key set (OQ-3)
- the registry's mutating-mode backstop refuses the tool unless mutating
  tools are enabled — proven by a test that the read-tier posture renders
  byte-identical (the tool is absent, not merely denied)
- deny-by-default policy coverage: the new tool maps to `tools:mutate` and a
  policy scenario proves denial for every role not explicitly granted

### R-2: Launch→outcome contract (the uncertain-outcome problem)

The write tool returns a **launch fact** (job id + initial status) — never a
verified success. Terminal outcome is verified separately through the
existing `ansible.get_job` / `ansible.get_job_stdout` read tools (OQ-2
resolved: launch-and-return, not launch-and-poll). No-false-success /
anti-fabrication (SPEC-069 R-5, inherited) binds: an unconfirmed launch is
reported *pending/unknown*, never success; a failed job surfaces as a failed
outcome with its stdout, never masked.

Acceptance criteria:

- the launch tool result contains the job id and a non-terminal status; no
  code path can emit a success claim from the launch call itself
- the outcome-verification path is exercised against the `ansible-dev` mock:
  success, failure (stdout surfaced), and still-running (pending/unknown)
  terminal states each grade correctly
- a timed-out or unknown launch is reconciled by **querying job state**,
  never by re-firing (shared with R-4)

### R-3: Confirmation-card payload (what the operator approves)

The inherited HITL action card must carry enough for a meaningful approval
decision: the **job template / runbook**, the **target inventory**, and the
**bounded `extra_vars`** actually submitted. A `--check` dry-run preview is
**deferred** to a named follow-up (OQ-6 resolved): it adds `--check` mode +
non-checkable-module complexity not needed for the machinery proof. When it
ships, it will be a **plan fact only** (SPEC-069 OQ-3): never a read-tier
guarantee, never an applied change; a module that cannot check is reported
"not checkable", never silently "no change".

Acceptance criteria:

- the parked card's rendered payload names the job template, inventory, and
  every declared `extra_vars` key/value the dispatch will carry
- kernel-side secret masking applies to the card payload (inherited; proven
  by a masking test on a secret-bearing `extra_vars` value)
- dry-run preview is deferred (OQ-6); no `--check` surface ships in this slice

### R-4: Idempotency / double-launch guard

A re-park, resume retry, or post-timeout blind retry **must not launch
twice**. The launch binds to the durable claim (SPEC-063) / approval identity
as a single-flight key so exactly one job is created per approved card
(OQ-4 resolves the key source).

Acceptance criteria:

- a resumed/retried approved card creates exactly one job — proven against
  the mock by a double-dispatch attempt yielding one launch record
- the single-flight key derives from the durable claim / approval id, not
  from model-authored arguments
- a timed-out launch reconciles by job-state query (R-2), and the audit trail
  shows the reconciliation, not a second dispatch

### R-5: Dev/CI machinery proof and identity posture

Validate the full write path against the **existing `ansible-dev`
in-cluster mock** (extended to record launches), under the dev
`acting_service` posture, behind the `mutating-dev` runtime-profile gate.
The dev write is explicitly flagged **"machinery proof only — never a
production posture"** (OQ-5). The **production user-delegated** write path
remains gated on SPEC-070 / DI-070 (OQ-4 governance: a mutation must run
under the requesting user's delegated identity to the target); this spec
ships the machinery, **not** the production-governance-correct write path,
and is not a route around that gate.

Acceptance criteria:

- the `ansible-dev` overlay + mock render and deploy with no new
  infrastructure; the mock gains a launch-recording surface the proofs query
- a gated livecheck (mocked leg inside `make verify`; any billable/live leg
  separately authorized per the SPEC-084 pattern) demonstrates: park →
  distinct-human approval → one signed dispatch → launch fact → outcome
  verification via the read tools
- every dev-write surface (binding comment, overlay note, docs) carries the
  machinery-proof-only flag; no configuration exists that enables a
  production-target write under `acting_service`
- CI makes no live external call

### R-6: Audit, attribution, and living-docs reconciliation

Audit attribution rides the existing write-tier family (no new event type —
OQ-6 resolved: the launch→outcome contract lives in the binding + agent, not
the adapter or kernel): the launch, the claim, the dispatch, and the
reconciliation are all attributable to the requesting principal. Living docs
(configuration reference, tool docs, roadmap R6 section, specs index) are
swept on delivery.

Acceptance criteria:

- audit events for launch/approve/dispatch/outcome join the existing
  families; `execution_id`-keyed exactly-once counting (the SPEC-084
  dual-emitter amendment) holds for the new tool
- attribution names the human principal even under the dev `acting_service`
  posture (SPEC-069 R-4/R-5 pattern)
- on delivery: configuration reference, `docs/guides/servicenow-integration`
  -style Ansible guidance, roadmap, and specs index reconciled; CHANGELOG +
  release note per house convention

## Non-Goals

- **Workflow-template launch and project update** stay denied (named-need
  trigger, R-1).
- **The production user-delegated write path** — gated on SPEC-070 / DI-070;
  recorded as a dependency, not built around.
- **New HITL, park/resume, signed-execution, worker, or claim machinery** —
  all inherited by risk tier (§3 of the boundary study); any change to those
  subsystems is out of scope and belongs to their owning specs.
- **Autonomous resolve / auto-launch without a human gate** — ADR-0017's
  diagnose-before-act ceiling is unchanged; every launch parks.
- **ServiceNow or other-connector write tiers** — SPEC-067's own fast-follow
  territory (PDI-gated).
- **New kernel control flow** — the runbook's N steps execute inside
  Ansible/AAP; ADR-0011 ("composition carries no authority") is untouched.

## Impact

- products touched: `products/tool-gateway` (ingestion binding — one new
  `AdmittedTool` entry + `DENIED_SERVER_TOOLS` reduction; **adapter gains a
  bounded nested-key projection** — see the 2026-12-21 implementation
  amendment below), `products/agent-platform` (a **curated change-request
  card formatter** for the launch tool + tests/fixtures — no kernel change;
  see the amendment), `shared/platform-ops` (`ansible-dev` mock extension: a
  launch-recording `controller.job_templates_launch_create` tool; the
  `e2e/ansible-mcp-check.sh` livecheck reconciled to the write tier — A-3)
- contracts touched: none (the tool schema is gateway-owned; no v2
  stream-contract change; no new audit event type — OQ-6 resolved)
- identity / policy / audit / execution safety impact: one new write-tier
  admitted tool behind the existing `tools:mutate` deny-by-default policy;
  dev posture `acting_service` (machinery proof only); production identity
  unchanged and still SPEC-070-gated; audit rides existing families
- living state docs to update on delivery: `docs/specs/README.md`,
  `docs/agentic-aiops-platform/delivery-roadmap.md` (R6),
  `docs/guides/configuration-reference.md`, `docs/guides/tool-configuration.md`,
  `CHANGELOG.md`, release note; the boundary-study memo carries its
  promotion banner from drafting

## Open Questions

All seven resolved by operator direction 2026-12-21, exactly as recommended.

- **OQ-1 (first mutating op):** Resolved — `controller.job_templates_launch_create`
  only; workflow-launch and project-update stay denied until a named need.
- **OQ-2 (launch→outcome shape):** Resolved — launch-and-return-the-fact; the
  agent verifies terminal outcome through the existing `ansible.get_job` /
  `ansible.get_job_stdout` read tools. Keeps the connector thin and the kernel
  free of control flow. The adapter's `_normalize` returns the server's
  structured content (job id + status) as `status="success"` meaning "the
  launch was accepted", not "the runbook succeeded"; the binding's tool
  description makes this explicit.
- **OQ-3 (`extra_vars` bounds):** Resolved — a static gateway-owned
  `parameters_schema` in the binding (the SPEC-069 admitted-read pattern);
  declared keys only (`job_template_id`, `inventory`, bounded `extra_vars`
  object with a fixed key set); no dynamic/server-sourced schema, so the
  injection surface stays fixed at config time.
- **OQ-4 (idempotency key source):** Resolved — the single-flight key derives
  from the durable claim / approval id (SPEC-063), never from model-authored
  arguments; the worker's at-most-one-dispatch property (SPEC-038) is inherited;
  a timed-out launch reconciles by job-state query, never re-fire.
- **OQ-5 (dev-write optics):** Resolved — an `acting_service` dev write against
  the mock is acceptable as a machinery proof, gated behind `mutating-dev` +
  the machinery-proof-only flag on every surface (binding comment, overlay
  note, docs). No configuration enables a production-target write under
  `acting_service`.
- **OQ-6 (where the write-awareness lives):** Resolved — the launch→outcome
  contract lives in the **binding** (tool description + result semantics
  convention) and the **agent** (polling the read tools); the adapter stays
  generic (no write-aware code). The dry-run plan-fact preview (R-3) is
  **deferred** to a named follow-up — it adds `--check` mode +
  non-checkable-module complexity not needed for the machinery proof. No new
  audit event type.
- **OQ-7 (target version):** Resolved — **v0.68.0**, pinned on approval.

## Implementation Amendments

Ratified by the operator 2026-12-21 at implementation grounding (the
boundary study's "mostly binding config, no product change" premise met
three delivered realities the draft did not account for). They are recorded
here as corrections to the Impact claims above; the requirement substance (R-1
bounded `extra_vars`, R-3 meaningful approval card, R-5 machinery proof) is
unchanged and is what these amendments make achievable.

- **A-1 (adapter nested-key projection).** The delivered adapter
  (`mcp_adapter.py`) enforced declared keys only at the **top level**:
  `map_arguments` forwarded a nested `extra_vars` object wholesale and
  `validate_parameters` had no nested-object support, so an LLM-invented key
  *inside* `extra_vars` would reach the server — violating R-1's "declared
  keys only / invented `extra_vars` key dropped". Resolution (operator
  ratified): a small, **server-agnostic** extension to `validate_parameters`
  / `map_arguments` — an `object`-typed property that declares nested
  `properties` gets recursive scalar validation + declared-keys-only
  projection. Read-tier behavior is byte-identical (no existing binding
  declares a nested object). This supersedes the "adapter code unchanged"
  Impact claim; OQ-6's substance holds — **no launch→outcome logic** enters
  the adapter (the contract still lives in the binding + agent).
- **A-2 (curated approval-card formatter).** The delivered fail-closed
  masking (SPEC-055 R-7, `secret_params.should_mask`) masks every parameter
  of a tool absent from `KNOWN_SAFE_FIELDS`, so the generic card fallback
  would render `job_template_id: ***`, `inventory: ***`, `extra_vars: ***` —
  approval theatre that fails R-3's "meaningful approval decision".
  Resolution (operator ratified): a curated `_cr_ansible_launch_job_template`
  formatter in `hitl_confirmations.py` (mirroring `_cr_http_post`) names the
  runbook + inventory verbatim and projects `extra_vars` shape-preserving
  with secret-named keys masked. The raw `parameters` sibling still masks
  `extra_vars` wholesale (inherited fail-closed) — that is the R-3 masking
  proof. This supersedes the agent-platform "tests/fixtures only" Impact
  claim; the **kernel is unchanged** (the formatter is a display projection
  in the confirmation service, never a signing input).
- **A-3 (livecheck write-tier reconciliation).** The dev-k8s overlay merges
  **both** `mutating-dev` and `ansible-dev`, so after the R-1 promotion the
  deployed dev gateway exposes the write tool — but the delivered
  `shared/platform-ops/e2e/ansible-mcp-check.sh` asserts **exactly six**
  read-tier `ansible.*` tools and that `ansible.launch_job_template` fails
  closed with `TOOL_NOT_FOUND`. Left untouched it would fail on the next dev
  deploy. Resolution (operator ratified): update the livecheck to assert the
  six read tools **plus** `ansible.launch_job_template` at `risk_level=write`
  in the enabled posture; the denied-verb negative switches to a still-denied
  op (`ansible.launch_workflow_job_template`). The disabled-posture branch
  stays byte-identical. This adds `shared/platform-ops/e2e` to the Impact
  surfaces; no new infrastructure.

## Changelog

- 2026-12-22: post-release code & doc review remediation shipped as
  **v0.68.1** — the A-1 declared-key projection now recurses to every
  declared depth, paired with the recursive validation (depth-2 regression
  test added); the mock job-id counter is atomic under concurrent MCP
  dispatch; the plan.md/formatter/test masking claims are scoped to the
  ratified A-2 guarantee (secret-named keys masked in the projection, raw
  `parameters` fail-closed wholesale); release-note trailing newline. The
  R-5 full-drive acceptance gap the review surfaced is closed by a
  post-deploy park → distinct-human approval → signed dispatch → launch →
  outcome drive (job 2 successful), recorded in tasks.md.
- 2026-12-21: `approved → delivered` as **v0.68.0** — R-1..R-6 implemented
  with the ratified A-1/A-2/A-3 amendments; tool-gateway 1105 passed,
  agent-platform 2558 passed, kustomize render carries the launch tool +
  both posture flags, root `make verify` exit 0 (incl. the 797-case SPEC-063
  campaign); living docs, CHANGELOG, and release note updated; VERSION
  bumped in lockstep. Commit `88855d80` (implementation); push and
  deployment remain separate gates.
- 2026-12-21: implementation amendment A-3 (livecheck write-tier
  reconciliation) ratified by the operator at grounding — the dev overlay
  merges `mutating-dev`, so the read-only livecheck assertions must admit the
  promoted write tool; requirement substance unchanged.
- 2026-12-21: implementation amendments A-1 (adapter bounded nested-key
  projection) and A-2 (curated approval-card formatter) ratified by the
  operator at grounding; Impact corrected accordingly; requirement substance
  unchanged.
- 2026-12-21: `draft → approved` — all seven OQs resolved by operator direction
  exactly as recommended; target v0.68.0 pinned; binding plan/tasks authored;
  implementation authorized to begin (commit/push, version bump, release, and
  deployment remain separate gates).
- 2026-12-18: created as `draft`, promoted from the 2026-10-19 write-tier
  boundary study at operator direction; no implementation authorized.
