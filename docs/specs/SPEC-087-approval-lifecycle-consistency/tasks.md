# SPEC-087 Tasks: Approval-Lifecycle Consistency

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement IDs.

## R-3: Batch-scoped confirm-bridge action

- [x] Narrow `highest_action()` to per-call lookups over `self.tool_calls` (`products/agent-platform/src/agent_service/services/hitl_confirmations.py`)
- [x] Re-pin `test_highest_action_prefers_tools_mutate` with a map containing the batch's own tools (`products/agent-platform/tests/test_hitl_confirmations.py`)
- [x] New regression: read-only batch in a write-bearing toolkit → `tools:invoke`; write/admin batch stays `tools:mutate`; task-tool/empty batch → `None`; clarification record path unaffected (`products/agent-platform/tests/test_hitl_confirmations.py`)
- [x] Pin browser-flow (SPEC-051 R-1) and executor-staging (SPEC-076/077) batches still `tools:mutate` (existing suites green or explicit pins) — full agent-platform suite green unchanged (2580 passed + 32 subtests); live-bridge read-park pin added (`test_pending_confirmation_endpoint_read_park_bridges_tools_invoke`)

## R-1: TTL-based durable expiry reconciliation (sweep)

- [x] Add `expire_stale_pending(stale_after_seconds)` to the memory backend via claim-once `mark_resolved(..., "expired", None, None)` (`products/agent-platform/src/agent_service/services/confirmation_records.py`)
- [x] Add the Postgres claim-once UPDATE (`park_kind = 'confirmation'`, `RETURNING session_id, confirm_id`); startup sweep in `initialize` unchanged (`products/agent-platform/src/agent_service/services/confirmation_records.py`)
- [x] Shared scenario suite on both backends: past-TTL expired (no decider/decision, `decided_at` set, history-visible), within-TTL untouched, resolved never rewritten, approve/sweep race yields one outcome, clarification rows untouched, `0`-timeout closes all pending confirmations (`products/agent-platform/tests/test_confirmation_records.py` — 7 memory-semantics scenarios + 2 Postgres SQL-shape pins)

## R-2: Lazy confirm-route reconciliation (410, not opaque 404)

- [x] Inbox route: trigger `expire_stale_pending(kernel.settings.hitl_confirm_timeout)` before `load_pending_inbox()`; structured log line per reconciled record (`products/agent-platform/src/agent_service/api/v2/routes.py`)
- [x] Confirm route: past-TTL pending orphan (session miss / registry miss) → claim-once expire + 410 `confirmation expired`; unknown ids keep 404; within-TTL and resolved-record paths byte-identical (`products/agent-platform/src/agent_service/api/v2/routes.py` — `_reconcile_orphaned_confirmation`, requester verified before the session-miss reconciliation)
- [x] Route tests: 410/404 matrix, race with the inbox sweep yields one outcome, inbox load reconciles the orphan into history (`products/agent-platform/tests/test_confirmation_records.py` — 6 route scenarios)

## R-4: No-new-authority invariant proofs

- [x] Scenario: write call after an approved read-only park re-ASKs and parks its own tier_2 card (never auto-executes); only exact confirmed calls carry `ALLOWED` (`products/agent-platform/tests/test_kernel_middleware.py::test_write_after_approved_read_park_reasks`)
- [x] SPEC-074 executor→human-approver disjointness still fires on staged mutations (suite green unchanged)
- [x] Diff guard: no policy-bundle, contract, or schema file changes in the delivery (working tree carries only the 3 planned src files + 3 test files; re-asserted at the delivery commit)

## R-5: Evidence, audit posture, and living-docs reconciliation

- [x] Focused suites + root `make verify` green — focused suites green 2026-12-22: agent-platform **2580 passed + 32 subtests** (22 new SPEC-087 tests); root `make verify` green 2026-12-22 (`VERIFY_EXIT=0`; SPEC-063 campaign **797 passed, 2 deselected**, exit 0). Two earlier verify attempts failed environmentally (Docker daemon unresponsive → disposable-Postgres connection timeouts in the SPEC-063 leg only); the leaked `spec063-*` test containers were removed and the clean re-run passed every leg
- [x] Gated dev-k8s live verification: orphan → history as `expired`; stale approve → 410; read park owner-confirmable while launch park demands the distinct approver; evidence (session/confirm ids, outcomes) recorded below
- [x] Audit `event_type` enum stays closed (no new event type) — reconciliation is record-level + structured logs; no audit-contract file in the diff
- [x] Living-docs sweep: approval/HITL governance guide present-tense claims, roadmap pointer, configuration reference if touched — swept 2026-12-22: `approval-and-hitl.md` (batch-scoped bridged action; inbox-load TTL sweep; 410 orphan semantics), `troubleshooting.md` (404-vs-410 guidance; idle-eviction reconciliation), `configuration-reference.md` (`AGENT_HITL_CONFIRM_TIMEOUT` row); roadmap pointer / CHANGELOG / index ride the Delivery Gate

### R-5 live-verification evidence (2026-12-22/23, image `0.68.1-dev-k8s-9ab8728c-dirty-20261223015720`)

Operator-authorized full live verification (build + deploy + billable model-driven legs) on dev-k8s.

- **R-3a (read park owner-confirmable):** session `ses-ae74c6ae-c0a5-4cd6-9ae3-ad0e8d93fcba` — `ansible.get_job` park `79d5b8ba-4286-40a1-a6d8-fb846282adc1` bridged **`tools:invoke` / "operator confirmation"**; **luban-operator confirmed their own park** (no self-approval block), the turn resumed, execution `3d8998ed-4a4e-4809-8eb3-fec52557ca22` succeeded. Two further pre-flight read parks (`b2313f18`, `6878811a`) also bridged `tools:invoke` and were owner-approved. Durable rows: all three `approved`, decision `approve`, decider **`luban-operator`** (pre-spec this path demanded the designated approver).
- **R-3b (launch park still approver-gated):** session `ses-6f4706dd-2dcb-404d-a756-0f19577758ab` — `ansible.launch_job_template` park `a339daab-8f93-4601-bfbe-7a456a9fbef6` bridged **`tools:mutate` / "approver required"** ("This request needs a designated approver — your current role cannot approve or deny it."), durable action `tools:mutate`, card payload job_template_id=10 / inventory=demo / extra_vars target_host=mock-host-01, app_version=1.2.3.
- **Orphan setup:** a second read park `d0c58432-0860-4600-8062-0527dfa5e2f5` (session `ses-5fbf8181-4114-4305-b944-cd28f5a0cdfc`, `tools:invoke`) was left pending alongside the launch park; agent-service was rolled out **within TTL** (both durable rows stayed `pending` through the restart — the startup sweep correctly never touches within-TTL records), then both parks were left to elapse the 600 s TTL with their registry entries gone.
- **R-2 (lazy 410):** at 02:21:42Z the owner clicked Confirm on the stale read card → **HTTP 410** on `POST /api/v1/chat/confirm` (observed in the browser network tab), card flipped to **Expired** ("This confirmation expired before a decision was applied."). Durable row `expired`, `decided_at` set, decider/decision NULL. Structured log: `confirmation reconciled: … confirm=d0c58432… status=expired (past TTL, live entry gone)`.
- **R-1 (inbox sweep):** at 02:23:37Z the approver inbox loaded → Pending showed **"Pending (0)"**; the stale launch card appeared in **History as `expired`** with no decider. Durable row `a339daab` `expired`, decider/decision NULL. Structured log: `confirmation reconciled: … confirm=a339daab… status=expired (inbox TTL sweep)`.
- **Bonus reconciliation:** the original SPEC-086 drive orphan `b1118d9e-914b-465d-9624-6d61751c1b55` was closed `expired` by the SPEC-031 startup sweep at the new pod's initialize (2026-12-22 18:02:20Z) — the two sweeps compose without overlap.
- **Drive observations:** the OrbStack docker engine hard-hung twice under load (killed the first two verify attempts and interrupted the first drive); recovery was orphaned-test-container cleanup and an operator-gated `orb restart docker`. Browser screenshots were unavailable this drive (`NATIVE_BROWSER_VIEWPORT_UNAVAILABLE`, hidden viewport across all three subagent runs); evidence is durable-row + structured-log + network-tab based. The `ansible-dev` mock's job registry reset with the deploy, so the read poll reported job 2 `not_found` — a truthful read fact, not a defect.

## Delivery Gate

- [x] all acceptance criteria in `spec.md` verified (R-1..R-4 offline suites + R-5 live evidence above)
- [x] living state docs updated (see spec `Impact` section) — guides swept 2026-12-22; roadmap pointer + spec index updated at delivery
- [x] `CHANGELOG.md` entry added referencing the spec ID (0.69.0 — 2026-12-22)
- [x] spec index in `docs/specs/README.md` updated (`delivered`)
- [x] spec status set to `delivered` (2026-12-22 as v0.69.0; release note `2026-12-22-spec-087-approval-lifecycle-consistency.md`)

## Post-release review remediation (v0.69.1, 2026-12-23)

Code & doc review of the delivery train `70ba535c..aa905d97` (47 files).
Verdict: **no critical or major defect** — authorization ordering, SQL
cutoff/claim-once guards, legacy `park_kind` backfill, tier-derivation edge
cases, and the R-4 no-new-authority proof all verified clean. Two findings
remediated as a patch:

- **M-1 (minor, race truthfulness).** `_reconcile_orphaned_confirmation`
  answered `410 expired` unconditionally after the claim-once write; a
  racing within-TTL approve winning the durable write in the
  claim→persist window (cross-replica clock skew) would leave the loser
  with a false "expired" over an `approved` record and an untruthful
  reconciliation log line. Fixed: post-write re-read — `approved`/`denied`
  answers the truthful structured `409 already_resolved` (same detail shape
  as the SPEC-031 R-4 path), a lost/unreadable write keeps the caller's
  404, and only an `expired` outcome logs + 410. Mirrors the memory sweep's
  existing post-write guard. Regression test:
  `test_confirm_orphan_reconciliation_answers_409_when_racing_approve_wins`
  (racing approve injected between the helper's load and its write).
- **N-1 (nit, wording).** The R-1 acceptance parenthetical and plan.md
  Test Strategy claimed a "shared scenario suite against both backends";
  the shipped evidence (already recorded honestly above and in the R-1
  task) is 7 memory behavioral scenarios + 2 Postgres SQL-shape pins
  against a fake driver — the test file's house convention. Both claims
  scoped to the shipped shape; correction recorded in the spec changelog.

Verification: `tests/test_confirmation_records.py` **59 passed** (+1);
agent-platform full suite **2581 passed + 32 subtests**; root `make verify`
and the release surfaces recorded at the v0.69.1 delivery gate below.

- [x] M-1 fix + regression test green (agent-platform 2581 passed + 32 subtests)
- [x] N-1 wording scoped in spec.md/plan.md + spec changelog entry
- [x] root `make verify` green at 0.69.1 (VERIFY_EXIT=0; SPEC-063 campaign 797 passed / 2 deselected in 37:17, `.s0691-verify.log`)
- [x] 27-surface bump + CHANGELOG + release note + index/roadmap reconciled (validate-version OK at 0.69.1; docs-check PASS; release note `2026-12-23-spec-087-review-remediation.md`)
- [x] split commits + annotated tag `v0.69.1`; L3 deep review and push gated separately

### v0.69.1 deployment (2026-12-24)

Operator-gated rebuild + redeploy of the clean coordinated tag
`0.69.1-dev-k8s-7f01c663` to dev-k8s: `make build` exit 0 (Docker Hub was
unreachable from this network — DNS pollution + registry 502; the two
portal base images `node:22-alpine` / `nginxinc/nginx-unprivileged:1.27-alpine`
were pulled at `linux/amd64` from the DaoCloud mirror and retagged locally,
an environment workaround with no repo change), `make deploy` exit 0 on
the first attempt. Smoke: 16/16 pods Running/Ready; agent-service,
tool-gateway, and web-ui all on `0.69.1-dev-k8s-7f01c663`; portal HTTPS 200.
The cluster now runs the M-1 fix (previously the pre-delivery dirty-tag
image).