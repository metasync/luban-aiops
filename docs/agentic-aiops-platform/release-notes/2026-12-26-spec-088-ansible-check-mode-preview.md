# SPEC-088 — Ansible Check-Mode Preview: Dry-Run Plan Facts Behind the Write-Tier Gate

**Release:** v0.70.0 (minor) — delivered 2026-12-26
**Spec:** [SPEC-088](../../specs/SPEC-088-ansible-check-mode-preview/spec.md)
(approved 2026-12-24, OQ-1..OQ-6 ratified exactly as recommended)

## What shipped

The `--check` dry-run that SPEC-069 OQ-3 reclassified out of the read tier and
SPEC-086 OQ-6 deferred as a **named follow-up** is now a second typed tool:
`ansible.check_job_template`, bound to the same
`controller.job_templates_launch_create` server operation as the SPEC-086
launch, admitted at `risk_level="write"` behind the same mutating gate
(`GATEWAY_MUTATING_TOOLS_ENABLED=true` + `tools:mutate` + HITL), and riding the
delivered write-tier machinery unchanged — park/resume, distinct-approver,
signed execution, durable claim, fail-closed masking. No new approval
subsystem, no tier relaxation, no auto-apply from a preview.

### The pinned-const surface (R-1)

The check tool's parameters schema is the launch's declared keys **plus**
`check_mode`, required and pinned `{"type": "boolean", "const": true}`. The
pin is enforced gateway-side by a **new generic `const` enforcement in the
MCP adapter's validation subset** (both levels, dotted paths, bool/int-safe —
`1` never satisfies `const: true`, structured `INVALID_PARAMETERS`, never
raises). `check_mode=false`, `check_mode="true"`, or a missing `check_mode`
fail closed **before any MCP session opens** — zero server contact. Schemas
without `const` validate exactly as before, and the real launch entry stays
byte-identical (regression-pinned via the extracted `_LAUNCH_PARAMETERS_SCHEMA`).

### Plan facts only, honestly (R-2)

A check launch returns a job id + **pending** status — a launch fact, never a
verified success. The terminal record (via the existing `ansible.get_job`
read-poll) carries per-task verdicts `would_change` / `ok` / `skipped` /
`not_checkable` plus summary counts and a `check_mode: true` marker. The
contract is explicit in the tool description: `would_change` means *would
change*, never *applied*; a module that cannot check is reported
**not_checkable**, never silently "no change"; stdout carries CHECK MODE
markers and `changed=0`. Running the runbook for real remains a fresh
`ansible.launch_job_template` call with its own approval.

### The CHECK MODE card (R-3)

The A-2 curated formatter recognizes the check tool and rewrites the headline
to `CHECK MODE preview (no changes applied) of runbook job template "…"
against inventory "…" — extra_vars: …`. Secret-named-key masking, shape
preservation, and the fail-closed raw-`parameters` wholesale posture are
inherited unchanged; the launch card renders byte-identically.

### Dev machinery proof (R-5)

The `ansible-dev` in-cluster mock gained a check path (check job pending →
first poll terminal with canned plan facts including an explicit
`not_checkable` task; CHECK MODE stdout). `ansible-mcp-check.sh` gained the
const-violation negatives and a **mock-only** check leg — dispatch one
preview, assert the terminal plan facts and stdout — that **never** runs
under `LIVE_TARGET=true` (a check launch still contacts managed hosts, so the
script never dispatches one at a real server).

## Verification

- Offline: tool-gateway **1127 passed** (+87 subtests), agent-platform
  **2587 passed** (+32 subtests), root `make verify` **exit 0** (incl. the
  797-case SPEC-063 campaign).
- dev-k8s livecheck (deployed build `0.69.1-dev-k8s-31995f33-dirty-…`): all
  six legs green — discovery of both write tools under the mutating gate,
  three const negatives, one mock check preview → terminal plan facts →
  CHECK MODE stdout (`changed=0`), redaction clean.
- R-5 park drive (browser-driven, one continuous run): CHECK MODE card
  parked verbatim; self-approval blocked; **luban-approver** approved both
  the preview and the tier-2-bridged poll follow-up; tool evidence shows
  exactly two signed dispatches; `confirmation_records` shows
  `decider_user_id` ≠ owner on both rows; the final durable reply reports
  job 3 successful with per-task verdicts (incl. `not_checkable` explicit)
  and changed=0.

## Boundaries

Production posture is unchanged: this is dev/CI machinery proof only against
the mock; the production user-delegated write path stays SPEC-070/DI-070-gated.
No new audit event type, policy action, contract/schema, portal, or ADR
change. Evidence and the full task record live in the spec's
[tasks.md](../../specs/SPEC-088-ansible-check-mode-preview/tasks.md).
