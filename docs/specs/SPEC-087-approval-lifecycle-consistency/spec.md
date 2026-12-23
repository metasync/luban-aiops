# SPEC-087: Approval-Lifecycle Consistency — Orphaned Pending Reconciliation and Batch-Scoped Park Tier

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-22
- approved: 2026-12-22
- delivered: 2026-12-22 as v0.69.0
- release slice: R4 approval-gated bounded action hardening (the
  SPEC-020/030/031/036 confirmation family); surfaced by the SPEC-086 R-5
  full-drive under R6; target **v0.69.0**, pinned on approval
- related ADRs: ADR-0007 (one gate per mutating flow), ADR-0010 (signed
  execution envelopes), ADR-0013 (durable single-use execution claims) —
  all unchanged; **no new ADR**
- promoted from: [approval-lifecycle consistency
  spike](../../workspace/approval-lifecycle-consistency-spike.md)
  (2026-12-22), operator-ratified the same day
- lineage: [SPEC-086 R-5 full-drive
  evidence](../SPEC-086-ansible-write-tier-runbook-launch/tasks.md#r-5-full-drive-evidence-2026-12-22-v0681-0681-dev-k8s-75e6e273)
  (the two drive observations); SPEC-020 (park/resume), SPEC-030 R-3
  (confirm-bridge action), SPEC-031 R-1/R-4 (expiry as an outcome;
  resolved-record answers), SPEC-036 R-2 (the always-complete pending inbox)

> **Approved 2026-12-22:** the operator ratified the spike memo's Q-1..Q-5
> exactly as recommended and approved this spec (`draft → approved`); target
> **v0.69.0** is pinned and the binding [plan](plan.md) / [tasks](tasks.md)
> authorize implementation to *begin*. Commit/push, version bump, release,
> and deployment remain separate gates.

---

## Summary

Close the two approval-lifecycle defects the SPEC-086 full-drive evidenced on
dev-k8s: **F-1** — a durable pending confirmation whose live session was
TTL-evicted (or whose registry entry died with a restart) stays `pending`
forever and shows in the approver inbox as an item that 404s on approve;
**F-2** — `highest_action()` derives the confirm-bridge action from the
**whole toolkit's** risk map, so a parked **read-only** call bridges to
`tools:mutate` and demands a designated approver, contradicting its own
documented SPEC-030 R-3 contract ("the strictest policy action **in the parked
batch**"). Both fixes reuse existing vocabulary (`expired` status,
`tools:invoke` action); no contract, schema, policy-bundle, audit-enum, or ADR
change, and no new authority (§Security).

## Motivation

- **Live evidence, not speculation.** The v0.68.1 R-5 drive lost its first
  session to a host-sleep gap: confirmation `b1118d9e` stayed `pending` in
  `confirmation_records` 8.5 h after its live session was evicted
  (`session_store.py` 1-hour idle TTL), the approver inbox listed it, and
  approving returned 404. The successful re-drive then needed the designated
  approver for a pure `ansible.get_job` **read** poll, whose durable record
  and inbox badge said `tools:mutate` / "mutating / approver required".
- **F-1 is a consistency defect, not a policy choice.** Durable status leaves
  `pending` only via live paths; expiry is request-driven only
  (`_reject_if_parked`, the confirm route's `is_expired` branch). Once the
  live counterpart is gone, nothing can ever transition the record — while
  SPEC-036 R-2's always-complete inbox invariant forces the dead item to stay
  visible. A past-TTL record is *definitionally unconfirmable*; expiring it is
  truthful reconciliation, not hiding parked work.
- **F-2 is an implementation broader than its contract.** The docstring says
  batch-scoped; the code iterates the whole toolkit map
  (`kernel_confirmations.py:216` passes `_toolkit_risk_map(toolkit)`;
  `hitl_confirmations.py:222-238` takes the strictest over every value). The
  existing test pins the broader behavior *incidentally* (its risk map does
  not even contain the batch's own tool), so the correction is a deliberate,
  ratified re-pin — not a silent fix.
- **Smallest possible surface.** `products/agent-platform` only; the gateway
  tier enforcement, the policy bundle, the portal rendering, and the signed
  dispatch path are all unchanged consumers of the corrected values.

## Requirements

Each requirement is stable once the spec is `approved` and carries testable
acceptance criteria.

### R-1: TTL-based durable expiry reconciliation (sweep)

When the approver inbox loads, pending **confirmation** records with
`parked_at < now - hitl_confirm_timeout` are marked `expired` through the
existing claim-once `mark_resolved` path (decider `None`, decision `None` —
the same shape the live expiry writes), in **both** the memory and Postgres
backends. No registry or session consultation: TTL alone is the authority, so
the sweep is multi-replica-safe. Within-TTL pending records are never touched
(SPEC-036 R-2: live parked work cannot be hidden); resolved records are never
rewritten (SPEC-031 R-4 claim-once).

Acceptance criteria:

- a past-TTL pending confirmation is `expired` after an inbox load, with
  `decided_at` set and no decider/decision; it appears in inbox **history**
  as expired, never in the pending queue
- a within-TTL pending confirmation is untouched by the sweep, even when its
  live session/registry entry is already gone (that bounded window is the
  documented restart boundary, Non-Goals)
- a resolved record is never rewritten by the sweep; a racing approve and
  sweep yield exactly one outcome (claim-once)
- both backends behave identically (memory behavioral scenario suite +
  Postgres SQL-shape pins against the store seam, the test file's house
  convention); no background task is introduced

### R-2: Lazy confirm-route reconciliation (410, not opaque 404)

A confirm targeting a **past-TTL pending** record whose live entry is gone
answers **410 `confirmation expired`** (SPEC-031 R-4 posture: an outcome, not
a disappearance) and marks the record `expired` — instead of today's 404
`session not found` / anti-enumeration 404. Genuinely unknown ids keep the
existing 404 anti-enumeration posture; within-TTL behavior is byte-identical.

Acceptance criteria:

- approve/deny on a past-TTL orphan returns 410 with the expired detail and
  the durable record becomes `expired` (single outcome under a race with R-1)
- a genuinely unknown confirm id still 404s; a within-TTL park with a missing
  live entry keeps its existing behavior (the bounded restart window)
- the already-resolved-record answer path (SPEC-031 R-4) is unchanged

### R-3: Batch-scoped confirm-bridge action

`HitlConfirmationBatch.highest_action()` derives the strictest action from
the **parked batch's own calls** (per-call `risk_levels` lookup — the same
lookup `pending_calls_payload()` already performs), matching its documented
SPEC-030 R-3 contract. The whole-toolkit map stays the per-call lookup source
(the `kernel_confirmations.py:216` seam is unchanged); only the aggregation
scope narrows. Both consumers — the durable record's `action`
(`kernel_confirmations.py:285`) and the live bridge's `action`
(`api/v2/routes.py:1373`) — correct together.

Acceptance criteria:

- a read-only batch parked in a write-bearing toolkit bridges to
  `tools:invoke`: the durable record, the inbox badge, and the live bridge
  all say `tools:invoke`, and the **owner** can confirm their own read park
  (the canonical bundle's `tools:invoke` allow; no policy change)
- a batch containing any write/admin call stays `tools:mutate` — tier_2,
  distinct approver, self-approval block unchanged
- a task-tool batch (no gateway risk tier) stays `None` (implicit no-rule
  path)
- `test_highest_action_prefers_tools_mutate` is re-pinned with a fixture
  whose map contains the batch's tools; a new regression test pins the
  read-only-batch-in-mutating-toolkit case; browser-flow batches
  (SPEC-051 R-1) and executor staging (SPEC-076/077) stay `tools:mutate`

### R-4: No-new-authority invariant proofs

The tier bridge is defense-in-depth over the per-call gate, not the only
gate. Scenario proofs pin that a read-tier confirmation admits **no**
mutation: only the exact confirmed calls carry `ToolCallState.ALLOWED`; any
subsequent mutating call re-traverses the permission middleware, ASKs, and
parks its own card; the tool-gateway still evaluates `tools:mutate` on the
confirmer's delegated token at dispatch; the signed at-most-one-dispatch
worker path is untouched.

Acceptance criteria:

- a scenario test proves a write call following an approved read-only park
  parks its own tier_2 card (never auto-executes)
- the SPEC-074 executor→human-approver disjointness rule still fires on
  every staged mutation (its batch carries a write)
- no policy-bundle, contract, or schema diff ships with this spec
  (`agent-stream-event` / `execution-request` byte-unchanged; the
  `action`/`status` values are existing vocabulary)

### R-5: Evidence, audit posture, and living-docs reconciliation

Offline proofs in the agent-platform suite (store seam, routes, batch) plus
a gated live verification on dev-k8s at delivery: an orphaned past-TTL park
disappears from the pending queue into history as `expired` (R-1), approving
a stale orphan answers 410 (R-2), and a read-only park in `mutating-dev` is
owner-confirmable while the launch park still demands the distinct approver
(R-3). Any billable model-driven leg is separately authorized per the house
pattern; CI makes no live external call. No new audit `event_type` — the
reconciliation is record-level (the existing `expired` outcome vocabulary);
the sweep emits a structured log line per reconciled record.

Acceptance criteria:

- the focused suites and root `make verify` are green; the live verification
  evidence is recorded in tasks.md (session/confirm ids, outcomes)
- the audit `event_type` enum stays closed; no new event type
- on delivery: the approval/HITL governance guide and any present-tense
  claim about the confirm-bridge action or inbox expiry are swept;
  `docs/specs/README.md` index, roadmap pointer, CHANGELOG + release note per
  house convention; the spike memo carries its promotion banner from drafting

## Non-Goals

- **Within-TTL restart recovery** — a young durable record whose registry
  entry died with a pod restart stays the documented "a parked confirmation
  never survives a restart" design (SPEC-006/SPEC-063 durability/recovery
  family); the R-1 sweep closes it once its TTL elapses.
- **Clarification-park orphan reconciliation** — the same pattern applies to
  the SPEC-080 park kind, but the ratified scope is the confirmation inbox;
  recorded as a noted analog, not built here.
- **Dev auto-allow posture for Ansible reads** (memo O-2a) — a separate
  operator posture decision; with R-3 the read park is owner-confirmable,
  which keeps the visible confirmation demo without the approver bottleneck.
- **A background sweeper task** — the ratified trigger is inbox-load plus the
  lazy route reconciliation; bounded staleness with an idle inbox was
  considered and not chosen.
- **Policy-bundle, contract, schema, portal, or gateway change** — all
  consumers are unchanged; the corrected values flow through existing seams.
- **New HITL machinery or autonomy change** — ADR-0011/ADR-0017 ceilings
  unchanged; every mutation still parks for a distinct human.

## Impact

- products touched: `products/agent-platform` only —
  `services/confirmation_records.py` (expiry sweep on both backends),
  `api/v2/routes.py` (inbox-load trigger + lazy 410 reconciliation),
  `services/hitl_confirmations.py` (`highest_action()` aggregation scope),
  tests/fixtures. `kernel_confirmations.py` is **unchanged** (the risk-map
  seam and the park/resolve/expire paths stay as delivered).
- contracts touched: none (`agent-stream-event` / `execution-request`
  byte-unchanged; no new audit event type; no new policy action)
- identity / policy / audit / execution safety impact: none new — the
  gateway tier check, the canonical bundle, the signed dispatch, and the
  self-approval block are unchanged; a read-only park becomes
  owner-confirmable exactly as auto-allowed reads already are (tier-0)
- living state docs to update on delivery: `docs/specs/README.md`,
  roadmap pointer, the approval/HITL governance guide's present-tense
  claims, `CHANGELOG.md`, release note; the spike memo carries its
  promotion banner from drafting

## Open Questions

OQ-1..OQ-5 resolved by operator ratification of the spike memo 2026-12-22,
exactly as recommended. OQ-6 resolved at the approval gate the same day.

- **OQ-1 (F-1 mechanism):** Resolved — inbox-load-triggered sweep + lazy
  confirm-route 410 reconciliation; no background task.
- **OQ-2 (F-2 derivation):** Resolved — batch-scoped `highest_action()`
  (behavior change with a deliberate test re-pin), not a doc-only correction.
- **OQ-3 (dev read auto-allow):** Resolved — out of scope; a separate future
  posture decision.
- **OQ-4 (packaging):** Resolved — one spec covering both findings (shared
  lifecycle and test surfaces).
- **OQ-5 (restart boundary):** Resolved — within-TTL restart recovery stays
  out of scope (documented design; SPEC-006/063 family).
- **OQ-6 (target version):** Resolved — **v0.69.0** pinned at the approval
  gate 2026-12-22 (next MINOR after v0.68.1).

## Security

The SPEC-018 four-point gate: no new orchestration edge, no new
identity/token edge, no autonomy change, no contract change. **No ADR
needed.** The full no-new-authority analysis is in the
[spike memo §4](../../workspace/approval-lifecycle-consistency-spike.md);
R-4 pins it with scenario proofs.

## Changelog

- 2026-12-22: created as `draft`, promoted from the operator-ratified
  [approval-lifecycle consistency
  spike](../../workspace/approval-lifecycle-consistency-spike.md)
  (Q-1..Q-5 ratified exactly as recommended); OQ-6 (target version) awaits
  the approval gate. No implementation authorized.
- 2026-12-22: approved (`draft → approved`); OQ-6 resolved — target
  **v0.69.0** pinned; binding [plan](plan.md) / [tasks](tasks.md) authored;
  implementation authorized to begin.
- 2026-12-22: delivered as **v0.69.0** (`in-progress → delivered`). R-1..R-4
  implemented in `products/agent-platform` only (+22 tests; suite 2580 passed
  + 32 subtests); root `make verify` green; R-5 live verification on dev-k8s
  passed all three proofs (read park owner-approved `79d5b8ba`, launch park
  approver-gated `a339daab`, stale confirm 410 `d0c58432`, inbox sweep into
  History as `expired`) — evidence in [tasks](tasks.md). Living docs, spec
  index, CHANGELOG, and release note reconciled.
- 2026-12-23: post-release review remediation shipped as **v0.69.1**.
  M-1 (minor): `_reconcile_orphaned_confirmation` now re-reads the record
  after the claim-once write — a racing within-TTL approve that won the
  durable outcome answers the truthful structured `409 already_resolved`
  instead of a false `410 expired` (mirrors the memory sweep's post-write
  guard; regression test added). N-1 (wording): the R-1 acceptance and
  plan.md Test Strategy evidence claims are scoped to what shipped —
  memory behavioral scenario suite + Postgres SQL-shape pins (the test
  file's house convention), matching the tasks.md record. No requirement,
  contract, or authority change.