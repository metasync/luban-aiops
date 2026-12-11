# SPEC-084 G-1: Execute Live Authorization (Ratified 2026-12-10)

Status: **RATIFIED by the operator 2026-12-10, exactly as drafted** (§4
wording). This ratification covers the execute authorization parameters and
the two-drive procedure; it does not by itself run anything: fault injection
proceeds under it as G-2, and each billable drive still requires the
operator-confirmed exact pod names (§3) plus the separate G-3 drive gate.
Commit/push, the v0.66.0 bump, release, and deployment remain separate gates.
Binding references:
[spec](../specs/SPEC-084-approve-and-execute-live-acceptance/spec.md),
[plan](../specs/SPEC-084-approve-and-execute-live-acceptance/plan.md),
[tasks](../specs/SPEC-084-approve-and-execute-live-acceptance/tasks.md) (G-1),
[operator guidance](spec084-recoverable-fault-operator-guidance.md) (§6
two-drive procedure, ratified 2026-12-10).

Draft authorization files (scratch, tokens never written):

- Drive A: `.workspaces/spec084-execute-authorization-drive-a.draft.json`
- Drive B: `.workspaces/spec084-execute-authorization-drive-b.draft.json`

## 1. What G-1 ratifies

Per the ratified two-drive procedure (guidance §6), the live acceptance runs
as **Drive A** (single-step, scenario `[[1]]`) then **Drive B** (two-step
chain, scenario `[[2]]` with freshly faulted current pods), each under its own
authorization file. G-1 ratifies the shared parameters below and the
per-drive scenario shapes; the exact faulted pod names are recorded after
each injection (§4 of the guidance) and confirmed by the operator before the
corresponding drive (§3 below).

| Field | Drive A | Drive B |
| --- | --- | --- |
| `mode` | `execute` (explicit EXECUTION ratification) | `execute` |
| `environment` | `dev-k8s` | `dev-k8s` |
| `provider` / `model` | `deepseek` / `deepseek-v4-flash` (same as ratified drive r8) | same |
| `max_requests` | 60 | 60 |
| `max_tokens` | 400,000 | 400,000 |
| `seconds` | 1200 | 1200 |
| `retries` | 0 | 0 |
| `scenarios` | `[[1]]` — one `k8s.delete_pod` | `[[2]]` — two `k8s.delete_pod`, authorized order |
| target namespace | `dev-luban-aiops` (`scratch-restart-demo` only) | same |
| `requester_user` | `luban-positive-requester` | same |
| `approver_user` | `luban-positive-approver` (distinct; requester never approves) | same |
| `requester_token_env` | `SPEC084_REQUESTER_TOKEN` | same |
| `approver_token_env` | `SPEC084_APPROVER_TOKEN` | same |

Budgets are the spike-ratified ceiling (≤60 requests / ≤400,000 tokens /
≤1200 s, retries 0) applied **per drive**, enforced at the provider boundary
by the cumulative lease; the receipt wait is inside the seconds ceiling, not
an extension of it (OQ-4).

Cleanup (both drives, every exit path including BLOCKED): dispose
(deny/Abort/Stop — never approve) every remaining park and delete derived
sessions; operator restores `scratch-restart-demo` to the clean sleep-600
spec / RollingUpdate / replicas 2; kill port-forwards. An already-executed
step's effect remains in place (no cross-step rollback); the restore
normalizes it.

## 2. Offline verification of the drafts (no I/O, no live call)

Run 2026-12-10 against the delivered loaders (parse-only; no adapter import,
no cluster, no provider):

- Drive A draft: execute loader accepts; shape `[1]`; budgets 60/400000/1200;
  retries 0.
- Drive B draft: execute loader accepts; shape `[2]`; budgets 60/400000/1200;
  retries 0.
- Cross-rejection: the deny-only loader rejects BOTH drafts
  (`authorization_invalid` — unknown `mode` field), so neither file can ever
  drive the deny-only surface, and no deny-only authorization can drive
  execute mode.

## 3. Exact-target discipline (placeholder names are NOT drive-ready)

Both drafts currently carry placeholder pod names
(`RECORD-AFTER-INJECTION-DRIVE-A`, `RECORD-AFTER-INJECTION-DRIVE-B-STEP-1/2`).
They parse, but they are **not** drive authorizations yet:

1. G-1 ratification fixes the parameters and shapes above.
2. G-2 injection (operator-side kubectl, guidance §3) faults the target
   pod(s); §4 verification records the EXACT faulted pod names and the
   deterministic crash-loop evidence.
3. The operator fills the recorded names into that drive's file and confirms
   them; only then is the file passed to
   `execute-remediation-livecheck.sh --live-execute --authorization <file>`.
   No silent name substitution at drive time — the drive blocks on any
   target/order/card mismatch BEFORE approval, and the recovery checker
   excludes the authorized faulted names from replacement candidates.
4. Drive B's targets are the CURRENT pods after Drive A (its replacement plus
   the surviving original), freshly faulted and re-recorded — never Drive A's
   stale names.

## 4. Explicit ratification wording (ratified by the operator 2026-12-10)

> I ratify the SPEC-084 G-1 execute live authorization as drafted: mode
> `execute` on dev-k8s, provider/model deepseek/deepseek-v4-flash, per-drive
> ceilings ≤60 requests / ≤400,000 tokens / ≤1200 s with retries 0, the
> two-drive procedure (Drive A `[[1]]`, Drive B `[[2]]`), distinct
> requester/approver identities with tokens read only from
> `SPEC084_REQUESTER_TOKEN` / `SPEC084_APPROVER_TOKEN`, and always-restore
> cleanup. I understand this authorizes REAL `k8s.delete_pod` execution on
> the named scratch pods after approval, that exact pod names will be
> recorded post-injection and confirmed by me before each drive, and that
> G-2 injection, each live drive, records, commit/push, the v0.66.0 bump,
> release, and deployment remain separate gates.

## 5. What stays gated after G-1

- G-2: operator-side fault injection under the ratified G-1 (two
  crash-looping pods for Drive B, deterministic marker log); preflight
  posture check green before any model call.
- G-3: each live drive (approve → signed dispatch → execute → postcheck →
  verified recovery; exactly-once audit family; evidence archived).
- G-4: cleanup verified (clean sleep-600 spec / RollingUpdate / replicas 2,
  parks disposed, sessions deleted, forwards terminated).
- G-5: release train (27-surface bump to v0.66.0, CHANGELOG/release note,
  delivered flips, split commits, annotated tag, offered L3 deep review
  before push, deploy dev-k8s, post-deploy verification).
- Commit/push of the SPEC-084 harness changes remains a separate gate; the
  freeform knob stays default-off regardless of outcome.