# SPEC-087 Approval-Lifecycle Consistency (v0.69.0)

Date: 2026-12-22

The SPEC-086 R-5 full-drive surfaced two approval-lifecycle defects on
dev-k8s; the ratified spike memo
(`docs/workspace/approval-lifecycle-consistency-spike.md`) was promoted to
SPEC-087 and delivered as v0.69.0. `products/agent-platform` only — no
contract, policy-bundle, schema, audit-enum, portal, gateway, or ADR change,
and no new authority: every mutation still parks for a distinct human.

## What changed

- **Orphaned pending confirmations reconcile truthfully (R-1/R-2).** A
  durable pending confirmation whose live session was TTL-evicted (or whose
  registry entry died with a restart) previously stayed `pending` forever
  and 404'd on approve. Now loading the approver inbox sweeps past-TTL
  pending confirmations to `expired` through the existing claim-once path
  (memory and Postgres backends; within-TTL and resolved records never
  touched; no background task), and confirming a stale orphan answers
  **410 `confirmation expired`** — an outcome, not a disappearance. The
  SPEC-036 R-2 always-complete inbox invariant holds: reconciled items move
  to History as `expired`.
- **Confirm-bridge action is batch-scoped (R-3).** `highest_action()` now
  aggregates over the parked batch's own calls, matching its documented
  SPEC-030 R-3 contract (it previously took the strictest tier over the
  whole toolkit map). A read-only park in a write-bearing toolkit bridges
  `tools:invoke` and is owner-confirmable; any write/admin call in the batch
  still bridges `tools:mutate` — tier_2, distinct approver, self-approval
  block unchanged. Browser-flow and executor-staging batches stay
  `tools:mutate`.
- **No-new-authority proofs (R-4).** A write call following an approved
  read-only park re-traverses the permission middleware and parks its own
  tier_2 card; only the exact confirmed calls carry `ALLOWED`; the gateway
  still evaluates `tools:mutate` on the confirmer's delegated token at
  dispatch.

## Verification

- agent-platform suite **2580 passed + 32 subtests** (+22 SPEC-087 tests:
  store-seam scenarios on both backends, route 410/404 matrix, batch-tier
  regressions, middleware no-new-authority scenario).
- Root `make verify` PASS (`VERIFY_EXIT=0`; SPEC-063 campaign 797 passed).
- Gated dev-k8s live verification (operator-authorized billable legs):
  read park `79d5b8ba` bridged `tools:invoke` and was **owner-approved by
  luban-operator**; launch park `a339daab` bridged `tools:mutate` /
  "approver required"; a within-TTL rollout left both durable rows pending;
  after TTL, the stale owner confirm answered **HTTP 410** (record
  `d0c58432` → `expired`) and the approver inbox load swept the launch park
  into History as `expired` — each with its structured reconciliation log
  line. Evidence: SPEC-087 tasks R-5 live-verification record.
- `make docs-check` and `make validate-version` PASS at VERSION 0.69.0
  (27-surface lockstep).

## Operator action

None required. Approver inboxes self-reconcile on load; stale cards answer
410 with the expired outcome. Read-only parks in `mutating-dev` are now
confirmable by their owner — the designated approver remains mandatory for
every mutation.