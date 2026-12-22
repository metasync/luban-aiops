# SPEC-087 Tasks: Approval-Lifecycle Consistency

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement IDs.

## R-3: Batch-scoped confirm-bridge action

- [ ] Narrow `highest_action()` to per-call lookups over `self.tool_calls` (`products/agent-platform/src/agent_service/services/hitl_confirmations.py`)
- [ ] Re-pin `test_highest_action_prefers_tools_mutate` with a map containing the batch's own tools (`products/agent-platform/tests/test_hitl_confirmations.py`)
- [ ] New regression: read-only batch in a write-bearing toolkit → `tools:invoke`; write/admin batch stays `tools:mutate`; task-tool/empty batch → `None`; clarification record path unaffected (`products/agent-platform/tests/test_hitl_confirmations.py`)
- [ ] Pin browser-flow (SPEC-051 R-1) and executor-staging (SPEC-076/077) batches still `tools:mutate` (existing suites green or explicit pins)

## R-1: TTL-based durable expiry reconciliation (sweep)

- [ ] Add `expire_stale_pending(stale_after_seconds)` to the memory backend via claim-once `mark_resolved(..., "expired", None, None)` (`products/agent-platform/src/agent_service/services/confirmation_records.py`)
- [ ] Add the Postgres claim-once UPDATE (`park_kind = 'confirmation'`, `RETURNING session_id, confirm_id`); startup sweep in `initialize` unchanged (`products/agent-platform/src/agent_service/services/confirmation_records.py`)
- [ ] Shared scenario suite on both backends: past-TTL expired (no decider/decision, `decided_at` set, history-visible), within-TTL untouched, resolved never rewritten, approve/sweep race yields one outcome, clarification rows untouched, `0`-timeout closes all pending confirmations (`products/agent-platform/tests/test_confirmation_records.py`)

## R-2: Lazy confirm-route reconciliation (410, not opaque 404)

- [ ] Inbox route: trigger `expire_stale_pending(kernel.settings.hitl_confirm_timeout)` before `load_pending_inbox()`; structured log line per reconciled record (`products/agent-platform/src/agent_service/api/v2/routes.py`)
- [ ] Confirm route: past-TTL pending orphan (session miss / registry miss) → claim-once expire + 410 `confirmation expired`; unknown ids keep 404; within-TTL and resolved-record paths byte-identical (`products/agent-platform/src/agent_service/api/v2/routes.py`)
- [ ] Route tests: 410/404 matrix, race with the inbox sweep yields one outcome, inbox load reconciles the orphan into history (`products/agent-platform/tests/test_hitl_confirmations.py`)

## R-4: No-new-authority invariant proofs

- [ ] Scenario: write call after an approved read-only park re-ASKs and parks its own tier_2 card (never auto-executes); only exact confirmed calls carry `ALLOWED` (agent-platform scenario/middleware tests)
- [ ] SPEC-074 executor→human-approver disjointness still fires on staged mutations (suite green)
- [ ] Diff guard: no policy-bundle, contract, or schema file changes in the delivery

## R-5: Evidence, audit posture, and living-docs reconciliation

- [ ] Focused suites + root `make verify` green
- [ ] Gated dev-k8s live verification: orphan → history as `expired`; stale approve → 410; read park owner-confirmable while launch park demands the distinct approver; evidence (session/confirm ids, outcomes) recorded below
- [ ] Audit `event_type` enum stays closed (no new event type)
- [ ] Living-docs sweep: approval/HITL governance guide present-tense claims, roadmap pointer, configuration reference if touched

## Delivery Gate

- [ ] all acceptance criteria in `spec.md` verified
- [ ] living state docs updated (see spec `Impact` section)
- [ ] `CHANGELOG.md` entry added referencing the spec ID
- [ ] spec index in `docs/specs/README.md` updated
- [ ] spec status set to `delivered`