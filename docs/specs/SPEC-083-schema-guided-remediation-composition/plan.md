# SPEC-083 Implementation Plan

Binding after operator approval, 2026-12-09. Target v0.65.0; no release/version,
commit/push, deployment, model maintenance, or paid/live drive authorization.

## Catalog and validation (R-1/R-2)

- Add `services/remediation_composition.py` in agent-platform for pure bounded JSON
  traversal, schema sanitization, fresh catalog/name enum, artifact/argument
  validation, and typed composition outcomes. Reuse `Draft202012Validator`.
- Add a separate strict streaming discovery helper in `tools/gateway_tools.py`.
  Leave legacy discovery and template/toolkit callers unchanged. Bound response
  bytes before JSON parsing; enforce 10-second discovery and propagate cancellation.
- Implement the exact spec limits/subset; sanitize annotations but never weaken
  assertions, repair/default/coerce arguments, discard invalid steps, resolve refs,
  or cache catalogs across tokens. Validate before synthesis/stage splitting.

## Composition and kernel result handling (R-3/R-4/R-6)

- In `services/orchestration.py`, replace the tier-2 empty-list ambiguity with typed
  valid/no-proposal/ineligible/invalid/unavailable outcomes. Only valid reaches
  synthesis; all other attempted-tier-2 outcomes terminate without staging/fallback.
- Keep tier-1 and flag-off tier-3 behavior, existing model precedence/read-only
  executor toolkit, parent cancellation, and a 120-second total composition deadline.
- Strengthen schema-bearing prompt with grounded namespace/target/order and honest
  controller-chain/Ready/health postconditions; do not claim semantic enforcement.
- Add a private failure marker to `BlockingReply` and populate it in blocking
  `TurnStreamer.reply_text` error/unconfigured paths. Preserve positional fields,
  exactly two-value iteration, normal reply behavior, and external contracts.
- Safe outcome logs/audit use fixed codes, count/bytes/latency and existing
  correlation only. No raw output, schema, arguments, diagnosis, or exceptions.
- Retain the historical experiment prompt/schema/normalization functions so its
  baseline remains reproducible offline; raw reports and retired runner unchanged.

## Existing review and staging boundaries (R-5)

- Validate before review; rediscover with the current owner token after review and
  validate all unexecuted free-form steps plus remainder. Preserve claim-once cleanup.
- Validate single free-form step before immediate staging without adding a registry
  entry. Rediscover after provider awaits, human waits, and intervening execution.
- Before later staging, revalidate selected step and recheck plan identity after
  awaits so disposal cannot race into a new park. Fail/clean consumed state on
  unavailable discovery, schema/name/flag drift, incomplete diagnosis, cancellation.
- Keep template checks separate, all policy/role checks, per-mutation human approval,
  signed dispatch, denial, divergence, and stage re-planning unchanged. No new
  approval/signature binding, persistent schema snapshot, or authority.

## Tests and positive acceptance (R-7)

- First capture behavioral red failures for wrong argument keys, malformed/empty
  output fallback and unavailable provider behavior, using production entry doubles
  with forbidden-I/O counters asserted outside caught exceptions.
- Extend composition, gateway, kernel, conversational and livecheck suites. Cover
  every schema category, bounded structures, cancellation/deadlines, token isolation,
  stale catalogs/remainders, stage splitting, terminal outcomes and compatibility.
- Add a separate positive mode to the existing safety livecheck without weakening
  its branch-tolerant defaults. Keep runner I/O injectable and test one/two-step
  source/action/order/review/card/denial/zero-execution/cleanup assertions offline.
- Live mode must block before generation unless separately authorized and all
  provider-boundary cumulative request/token/no-retry enforcement prerequisites are
  established. An operator flag or post-hoc usage is not enforcement. Missing
  enforcement, catalog compatibility, ownership/health evidence, or provider
  compatibility is BLOCKED, never a positive pass. No live drive during development.

## Verification and documentation

- Run focused tests, full agent-platform suite, mocked platform-ops checks, then
  canonical root `make verify` including the full disposable-Postgres crash campaign.
- Update product/operator/configuration/testing guides and changelog; reconcile
  spec index, roadmap, memo banner, and tasks without rewriting historical evidence.
- Record offline results separately from historical paid fixtures and pending live
  acceptance. Remain in-progress until all acceptance gates are met; no delivery flip.
