# SPEC-088: Ansible Check-Mode Preview — Dry-Run Plan Facts Behind the Write-Tier Gate

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-24
- approved: 2026-12-24
- delivered: 2026-12-26 (v0.70.0)
- release slice: R6 write-tier fast-follow (the SPEC-086 named follow-up);
  target **v0.70.0**, pinned on approval
- related ADRs: ADR-0007 (one gate per mutating flow), ADR-0010 (signed
  execution envelopes), ADR-0013 (durable single-use execution claims) —
  all unchanged; **no new ADR**
- lineage: [SPEC-086 OQ-6](../SPEC-086-ansible-write-tier-runbook-launch/spec.md)
  (the `--check` dry-run preview **deferred to a named follow-up** — this
  spec is that follow-up); [SPEC-069 OQ-3](../SPEC-069-ansible-read-tier-mcp-ingestion-pilot/spec.md)
  (`--check` reclassified **not read-tier**; a preview is a **plan fact
  only**, never a read-tier guarantee, never an applied change);
  SPEC-086 R-2/R-3/A-1/A-2 (launch-and-return, card payload, gateway-owned
  schema discipline, curated formatter)

> **Approved 2026-12-24:** the operator ratified OQ-1..OQ-6 **exactly as
> recommended** (`draft → approved`); target **v0.70.0** is pinned and the
> binding [plan](plan.md) / [tasks](tasks.md) authorize implementation to
> *begin*. Commit/push, version bump, release, and deployment remain
> separate gates.

---

## Summary

Ship the deferred `--check` dry-run preview for the admitted runbook launch:
a second typed tool, `ansible.check_job_template`, that launches the same
controller operation in **check mode** and returns **plan facts** — what the
runbook *would* change — never an applied change and never a verified
success. The preview rides the **already-shipped** write-tier machinery
unchanged: `risk_level="write"`, `tools:mutate` deny-by-default, HITL
park/resume with a distinct approver, signed execution, kernel-side masking,
durable claim. A module that cannot check is reported **"not checkable"**,
never silently "no change" (the SPEC-069 OQ-3 honesty rule). The real launch
tool (`ansible.launch_job_template`) stays **byte-identical** — schema,
description, dispatch, and card.

Dev/CI machinery proof only, as for SPEC-086: the preview runs against the
`ansible-dev` in-cluster mock under `acting_service` behind the
`mutating-dev` gate; the production user-delegated write path (check mode
included) stays SPEC-070/DI-070-gated.

## Context

SPEC-086 delivered the launch→outcome machinery and explicitly deferred the
preview (OQ-6): it adds `--check` mode plus non-checkable-module complexity
not needed for the machinery proof. The deferral wording pre-ratifies the
core semantics this spec builds on:

- a preview is a **plan fact only** — never a read-tier guarantee, never an
  applied change (SPEC-069 OQ-3);
- a module that cannot check is reported **"not checkable"**, never silently
  "no change";
- the launch→outcome contract lives in the **binding + agent**; the adapter
  stays generic (SPEC-086 OQ-6);
- **no new audit event type** (SPEC-086 OQ-6).

Grounding facts verified at drafting (repository at v0.69.1, `7f01c663`):

- the binding (`products/tool-gateway/src/tool_gateway/ingestion/ansible_binding.py`)
  carries one write entry, `ansible.launch_job_template` →
  `controller.job_templates_launch_create`, with a gateway-owned fixed
  schema (`job_template_id`, `inventory`, bounded `extra_vars`);
- the generic adapter validates untrusted parameters gateway-side
  (`validate_parameters`: `required` presence + scalar `type` + integer
  bounds + recursive declared-object validation, SPEC-086 A-1) and fails
  closed with structured `INVALID_PARAMETERS`; the subset does **not** yet
  enforce `const` — pinning check mode needs a small **generic** extension
  (OQ-1);
- the `ansible-dev` mock records a launch as `pending`; the first
  `jobs_read` poll flips it terminal (launch-and-return, SPEC-086 R-2);
  it has no check-mode path today;
- AAP's launch endpoint accepts a check-mode flag on the same operation —
  no second server operation is needed or admitted.

## Requirements

### R-1: Check-preview admission (one new typed tool, pinned check mode)

A second `AdmittedTool` entry: `ansible.check_job_template`, bound to the
**same** server operation `controller.job_templates_launch_create`, with a
gateway-owned schema identical to the launch's plus a **required**
`check_mode` property pinned to `true` (`const`). The generic validation
subset gains `const` enforcement (top level and nested, same dotted-path
discipline as A-1) — a generic JSON-Schema discipline, not Ansible-aware
code. Any other value (including `false` or omission) fails closed
gateway-side with `INVALID_PARAMETERS` before the server is contacted.

Acceptance criteria:

- the check tool is admitted only through the existing allowlist +
  `allow_mutating` gate; the read-tier posture renders it absent, exactly
  as for the launch
- `risk_level="write"` — the preview bridges `tools:mutate` and demands the
  distinct approver (OQ-2); no tier relaxation ships
- `check_mode=false`, `check_mode="true"`, or a missing `check_mode` on the
  check tool each yield structured `INVALID_PARAMETERS` with zero server
  contact (offline proof)
- the real launch entry is byte-identical (R-4)
- every dev surface carries the *machinery proof only — never a production
  posture* flag (binding comment, overlay note, docs), as for SPEC-086

### R-2: Plan-facts-only result contract (no false applied, no silent no-change)

The check launch inherits launch-and-return: it returns a job id + initial
status, never a verified outcome; the agent polls the existing
`ansible.get_job` / `ansible.get_job_stdout` reads. A check job's terminal
record carries **plan facts**: per-task verdicts (`would_change`, `ok`,
`skipped`, `not_checkable`) and summary counts, plus the explicit
`check_mode: true` marker; stdout lines carry CHECK MODE markers. The
binding description states the contract: *would_change means "would
change", never "applied"; a not-checkable module is reported, never
silently no change; the preview applies nothing*.

Acceptance criteria:

- the mock's check-mode terminal record names at least one `not_checkable`
  task (the honesty rule is machinery-proven, not just documented)
- no result field, description, or card ever claims an applied change or a
  verified success for a check job (no-false-applied, inheriting
  no-false-success)
- the contract lives in the binding description + mock semantics + agent
  polling; the adapter carries no write-aware or check-aware code beyond
  the generic `const` discipline; **no new audit event type**
- a preview never auto-applies: running the runbook for real is a fresh
  `ansible.launch_job_template` call with its own park/approval (ADR-0007
  one gate per mutating flow, unchanged)

### R-3: Check-mode approval card

The parked confirmation card for the check tool names **CHECK MODE preview
(no changes applied)** plus the job template, inventory, and every declared
`extra_vars` key/value the dispatch will carry — the A-2 curated formatter
extended to the check tool, shape-preserving, secret-named keys masked, raw
`parameters` fail-closed wholesale (the ratified A-2 guarantee, unchanged).

Acceptance criteria:

- the check card is visibly distinct from a real-launch card (the mode is
  named in the headline, not buried)
- kernel-side secret masking applies to the check card payload (inherited;
  proven by a masking test on a secret-bearing `extra_vars` value)
- the real-launch card rendering is byte-identical (R-4)

### R-4: Real launch byte-identical (regression pin)

The shipped `ansible.launch_job_template` surface does not drift: schema,
description, tier, dispatch arguments, card rendering, and the mock's
non-check launch path are pinned byte-identical by regression tests.

Acceptance criteria:

- a regression pin asserts the launch entry's schema + description + tier
  unchanged against the delivered SPEC-086 shape
- the existing launch livecheck legs pass unchanged; the mock's non-check
  launch→poll→terminal behavior is untouched
- the `const` validation extension changes no existing validation outcome
  for schemas without `const` (the whole existing adapter suite passes
  unchanged)

### R-5: Evidence and living docs

Offline proofs for R-1..R-4; the `ansible-mcp-check.sh` livecheck gains a
check leg (preview park → distinct-human approval → check job terminal plan
facts incl. `not_checkable`; const-violation negative; real-launch legs
unchanged); root `make verify` green; a gated dev-k8s live drive recorded in
tasks.md; living docs (tool-configuration, configuration-reference if any
knob changes, product READMEs) reconciled at delivery.

## Non-Goals

- **No tier relaxation** — check mode stays `risk_level="write"` /
  `tools:mutate`; it still connects to managed hosts and non-checkable
  modules can act (SPEC-069 OQ-3). Any future read-tier reclassification is
  a separate evidence-gated decision.
- **No production-target write** — dev mock machinery proof only; the
  production user-delegated path (check included) stays SPEC-070/DI-070-gated.
- **No workflow-launch or project-update check** — still denied (SPEC-086 OQ-1).
- **No auto-apply from a preview** — a real launch is a fresh gated call.
- **No new audit event type, policy action, contract/schema change, or
  portal change** — the card rides the existing confirmation frame.
- **No adapter write-awareness** — `const` is generic validation discipline.
- **No real-AAP verification** — the mock is the machinery proof; AAP
  compatibility remains unverified (DI-070).

## Open Questions

**Resolved 2026-12-24 at the approval gate: OQ-1..OQ-6 ratified exactly as
recommended.** The recommendations below are the binding dispositions.

- **OQ-1 (surface shape):** one tool with a `check` flag vs a second pinned
  tool. **Recommended: a second tool `ansible.check_job_template`** bound to
  the same server operation with required `check_mode` const `true`, plus a
  generic `const` extension to the validation subset. Keeps the shipped
  launch schema byte-identical (no regression surface), gives the preview
  its own description/contract, and the pin is enforced gateway-side
  fail-closed — the model cannot turn a preview into a real launch.
- **OQ-2 (risk tier):** **Recommended: `risk_level="write"`** — same
  distinct-approver gate as the real launch. Check mode still touches hosts;
  SPEC-069 OQ-3 already ruled it not read-tier. Fail-closed; relaxation is a
  later, separate decision.
- **OQ-3 (plan-fact shape):** **Recommended: per-task verdicts
  (`would_change`/`ok`/`skipped`/`not_checkable`) + summary counts +
  `check_mode: true` marker on the terminal job record**, CHECK MODE stdout
  markers, delivered through the existing `jobs_read`/`jobs_stdout_retrieve`
  reads (launch-and-return inherited; no new read tool, no new audit event).
- **OQ-4 (card):** **Recommended: extend the A-2 curated formatter** to name
  CHECK MODE in the headline for the check tool; masking and the
  raw-parameters fail-closed posture unchanged.
- **OQ-5 (mock + livecheck):** **Recommended: extend the `ansible-dev` mock**
  with a check-mode launch path whose canned terminal plan facts include at
  least one `not_checkable` task; extend `ansible-mcp-check.sh` with the
  check leg + const-violation negative; existing legs unchanged.
- **OQ-6 (target version):** **Recommended: v0.70.0**, pinned on approval.

## Impact

- `products/tool-gateway`: binding entry (R-1), generic `const` validation
  (R-1), tests (R-1/R-4); no connector/transport change.
- `shared/platform-ops/gitops/runtime-profiles/ansible-dev`: mock check-mode
  path (R-2/R-5); `shared/platform-ops/e2e/ansible-mcp-check.sh` check leg.
- `products/agent-platform`: A-2 formatter check-mode recognition (R-3) +
  masking/regression tests.
- Living docs at delivery: tool-configuration guide, product READMEs,
  configuration-reference only if a knob changes (none planned — the check
  tool rides `GATEWAY_ANSIBLE_MCP_ENABLED` + the existing mutating gate).
- **No** shared-contracts schema, policy-bundle, audit-enum, portal, or ADR
  change.

## Security

The SPEC-018 four-point gate: no new orchestration edge (the same HITL
park/resume and signed-execution path), no new identity/token edge (dev
`acting_service` unchanged; production stays SPEC-070/DI-070-gated), no
autonomy change (distinct-approver gate; a preview never auto-applies), no
contract change. The const pin is fail-closed gateway-side: a malformed or
false check flag never reaches the server. **No ADR needed.**

## Changelog

- 2026-12-24: created as `draft` — the SPEC-086 OQ-6 named follow-up,
  grounded at v0.69.1 (`7f01c663`). Six Open Questions carry
  recommendations; approval pins the target version and authorizes
  implementation to begin. No implementation authorized by this draft.
- 2026-12-24: approved (`draft → approved`); OQ-1..OQ-6 ratified exactly as
  recommended — second pinned tool + generic `const` validation; write tier
  (no relaxation); per-task plan-fact verdicts on the terminal job record;
  A-2 formatter names CHECK MODE; mock check path + livecheck leg; target
  **v0.70.0** pinned. Binding [plan](plan.md) / [tasks](tasks.md) authored;
  implementation authorized to begin.