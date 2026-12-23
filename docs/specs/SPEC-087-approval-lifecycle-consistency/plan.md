# SPEC-087 Plan: Approval-Lifecycle Consistency

Binding plan for the [approved spec](spec.md) (2026-12-22, target
**v0.69.0**). All design decisions below were ratified in the
[spike memo](../../workspace/approval-lifecycle-consistency-spike.md)
(Q-1..Q-5) or pinned at the approval gate (OQ-6).

## Approach

Three narrow corrections inside `products/agent-platform`, each reusing an
existing seam and vocabulary:

1. **R-3** (batch-scoped `highest_action()`) is independent and lands first
   — one method body plus a deliberate test re-pin.
2. **R-1** (store-level TTL expiry sweep) extends the SPEC-031 startup-sweep
   pattern (`_CLOSE_STALE_PENDING`) into a runtime, inbox-load-triggered
   sweep on **both** backends.
3. **R-2** (lazy 410 reconciliation) and the inbox-load trigger wire the
   store sweep into `api/v2/routes.py`.
4. **R-4/R-5** add the no-new-authority scenario proofs, run the gates, and
   reconcile living docs.

`kernel_confirmations.py` is unchanged: the risk-map seam (line 216), the
park/resolve/expire paths, and the durable-record write (line 285) stay as
delivered — only the values flowing through them correct.

## Design Per Requirement

### R-1: TTL-based durable expiry reconciliation (sweep)

- affected files: `services/confirmation_records.py` (both backends +
  shared scenario tests in `tests/test_confirmation_records.py`)
- chosen approach: a new store method
  `expire_stale_pending(stale_after_seconds) -> list[dict]` on both
  backends, returning the reconciled `(session_id, confirm_id)` pairs for
  structured logging:
  - **Postgres**: one claim-once statement modeled on the existing
    `_CLOSE_STALE_PENDING` (SPEC-031 startup sweep) but scoped
    `AND park_kind = 'confirmation'`, with
    `RETURNING session_id, confirm_id`. `status = 'pending'` in the WHERE
    clause is the claim-once guard (same shape as `_MARK_RESOLVED`), so a
    racing approve/sweep yields exactly one outcome; `decided_at = now()`,
    decider/decision stay NULL — the same shape the live expiry writes.
  - **Memory**: iterate pending confirmation records, compare parsed
    `parked_at` against the TTL, and close each stale one through the
    existing claim-once `mark_resolved(session_id, confirm_id, "expired",
    None, None)` so both backends share the resolution semantics.
  - TTL semantics mirror `initialize(stale_after_seconds=...)`: the caller
    passes `max(hitl_confirm_timeout, 0)`; `0` (bridging disabled) closes
    every pending confirmation row, exactly as the startup sweep already
    does — no live park can exist anywhere in that posture.
  - The startup sweep in `initialize` stays **unchanged** (it closes all
    park kinds at startup; the runtime sweep is confirmation-scoped per
    the ratified Non-Goal on clarification parks).
- alternatives considered: background sweeper task (rejected — O-1c,
  ratified); TTL filter inside `load_pending_inbox` (rejected — hides
  rows without resolving them, violates SPEC-031 R-4 outcome semantics).

### R-2: Lazy confirm-route reconciliation (410, not opaque 404)

- affected files: `api/v2/routes.py` (confirm route not-found branches +
  inbox route), route tests in `tests/test_hitl_confirmations.py`
- chosen approach:
  - **Inbox trigger (R-1 wiring)**: the approver-inbox route calls
    `CONFIRMATION_RECORD_STORE.expire_stale_pending(...)` with
    `kernel.settings.hitl_confirm_timeout` **before**
    `load_pending_inbox()`; one structured `LOGGER.info` line per
    reconciled record (session_id, confirm_id, "expired"). No new audit
    event type.
  - **Confirm route**: in the branches that today answer 404 because the
    live counterpart is gone (session lookup miss; registry
    `ConfirmationNotFound` with no resolved record), consult the durable
    record for `(session_id, confirm_id)`. If it is `pending` and past
    TTL (`parked_at` older than `hitl_confirm_timeout`), close it via the
    claim-once `mark_resolved(..., "expired", None, None)` and answer
    **410** with the same `confirmation expired` detail the
    `ConfirmationExpired` branch already uses. Genuinely unknown ids keep
    the anti-enumeration 404; within-TTL misses keep today's behavior
    (the documented restart boundary); the resolved-record answer path
    (SPEC-031 R-4) is untouched.
- alternatives considered: consulting the registry/session to decide
  expiry (rejected — TTL alone is the authority, multi-replica-safe).

### R-3: Batch-scoped confirm-bridge action

- affected files: `services/hitl_confirmations.py` (`highest_action()`
  only), `tests/test_hitl_confirmations.py`
- chosen approach: iterate `self.tool_calls` and look up
  `self.risk_levels.get(sanitized_name)` per call — the exact lookup
  `pending_calls_payload()` already performs (line 206) — then apply the
  unchanged strictness order (`tools:mutate` > `tools:invoke` > `None`).
  The whole-toolkit map remains the lookup source; only the aggregation
  scope narrows. Consequences, all pinned by tests:
  - read-only batch in a write-bearing toolkit → `tools:invoke`
    (owner-confirmable under the canonical bundle's allow rule);
  - any write/admin call in the batch → `tools:mutate` (tier_2,
    distinct approver, self-approval block unchanged);
  - task-tool batch / empty `tool_calls` (clarification parks) → `None`;
    the clarification record path is verified unaffected.
  - `test_highest_action_prefers_tools_mutate` is **re-pinned** with a
    fixture whose map contains the batch's own tools (today's map
    incidentally pins the broader behavior); a new regression test pins
    the read-only-batch-in-mutating-toolkit case; browser-flow
    (SPEC-051 R-1) and executor-staging (SPEC-076/077) batches carry
    their write calls and stay `tools:mutate`.
- alternatives considered: dev auto-allow for Ansible reads (O-2a —
  deferred as a separate posture decision); doc-only correction (O-2c —
  rejected, the code would keep contradicting the contract).

### R-4: No-new-authority invariant proofs

- affected files: scenario/middleware tests (existing suite homes in
  `tests/test_hitl_confirmations.py` / the permission-middleware tests)
- chosen approach: scenario proofs, no production change — a write call
  following an approved read-only park re-traverses
  `GatewayPermissionMiddleware.on_check_permission`, ASKs, and parks its
  own tier_2 card; only the exact confirmed calls carry
  `ToolCallState.ALLOWED`; the SPEC-074 executor→human-approver
  disjointness rule still fires on staged mutations. A diff guard asserts
  no policy-bundle/contract/schema file changes in the delivery.

### R-5: Evidence, audit posture, living docs

- focused suites + root `make verify`; gated dev-k8s live verification at
  delivery (orphan → history as `expired`; stale approve → 410; read park
  owner-confirmable while launch still demands the distinct approver).
  Any billable model-driven leg is separately authorized per the house
  pattern. Living-docs sweep per the spec Impact section.

## Sequencing And Dependencies

1. R-3 batch-scoped derivation + test re-pin — depends on nothing.
2. R-1 store sweep (both backends) + shared scenario suite — depends on
   nothing (parallel-safe with stage 1).
3. R-2 route wiring (inbox trigger + lazy 410) — depends on stage 2.
4. R-4 scenario proofs — depends on stages 1–3.
5. R-5 gates, live verification, living docs, delivery — depends on all.

## Test Strategy

- unit tests: `tests/test_confirmation_records.py` (sweep scenario suite —
  memory behavioral semantics + Postgres SQL-shape pins, the file's house
  convention: past-TTL expired with no decider, within-TTL
  untouched, resolved never rewritten, race claim-once, clarification
  rows untouched, `0`-timeout posture); `tests/test_hitl_confirmations.py`
  (re-pinned + new `highest_action` tests, confirm-route 410/404 matrix,
  inbox-trigger integration).
- contract tests: existing suites must pass byte-unchanged — no contract
  or schema edit ships (R-4 diff guard).
- integration / overlay validation: no overlay change; root `make verify`
  green; dev-k8s live verification recorded in `tasks.md` with
  session/confirm ids.

## Rollout And Migration

- no deployment/configuration change: the sweep reads the existing
  `AGENT_HITL_CONFIRM_TIMEOUT` knob; no new env var, no schema migration
  (the `expired` status and NULL decider columns already exist).
- backward compatibility: within-TTL behavior byte-identical; the only
  behavior deltas are the two ratified corrections. Existing durable
  orphans reconcile on the first inbox load after rollout.
- rollback: revert the release; reconciled records stay `expired` (a
  truthful terminal outcome — nothing to undo).