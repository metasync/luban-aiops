# SPEC-083 Implementation Tasks

Derived from the binding [plan](plan.md) after approval on 2026-12-09.

## Implementation

- [x] Record approval and binding plan; target v0.65.0, VERSION unchanged.
- [x] T-1 Capture failure-first production-path regressions with offline doubles.
- [x] T-2 Implement strict bounded discovery and request-local catalog (R-1).
- [x] T-3 Implement bounded schema/output/argument validation (R-2).
- [x] T-4 Wire typed terminal outcomes, deadlines and kernel failure marker (R-3).
- [x] T-5 Strengthen grounding/postcondition prompts without semantic claims (R-4).
- [x] T-6 Revalidate at review, single-step and chained staging boundaries (R-5).
- [x] T-7 Emit safe outcome evidence; preserve external contracts and defaults (R-6).
- [x] T-8 Add fail-closed positive-mode scaffold and offline controller proofs (R-7).
  The scaffold's transport gap is now closed by the installed adapter below;
  completed positive acceptance is still outstanding.
- [x] T-9 Complete focused and full agent-platform regression gates.
- [x] T-10 Reconcile living docs, spec index, roadmap and memo banner.
- [x] T-11 Run canonical root verification including crash-safety campaign.

## Remaining Engineering, Acceptance, and Release Gates

- [x] Implement and verify a production-entry live adapter with provider-boundary
  cumulative request/token/deadline/no-retry enforcement. This engineering gap
  cannot be removed by setting an operator flag or granting drive authorization.
  Delivered as `shared/platform-ops/e2e/provider_budget.py` (atomic lease +
  chat-model wrapper pinning SDK retries to 0),
  `shared/platform-ops/e2e/positive_live_adapter.py` (real in-process app drive,
  durable audit-family evidence, deny/dispose-only decisions) and the explicit
  `--authorization <file>` CLI gate; offline proofs in
  `products/agent-platform/tests/test_positive_live_adapter.py` (31 passed).
  This is transport engineering, not live acceptance: no paid/provider turn ran.
- [ ] Live prerequisites: approved environment/model/targets/budget/cleanup,
  provider-boundary enforcement, full-catalog compatibility and sufficient evidence.
- [ ] Positive one-step free-form production park/deny; exact action, zero execution.
- [ ] Positive two-step free-form review/park/deny; no second card, zero execution.
- [ ] Operator review of grounding/postconditions and sanitized evidence.
- [ ] Commit/push, version bump, release/deployment and delivered status gate.

Paid/live execution and release operations are not authorized by the implementation
request. Historical paid comparison results do not satisfy production acceptance;
the paid runner is retired. SPEC-083 remains in-progress, not delivered.

## Evidence

### Requirement-to-test mapping

Paths below are relative to the repository root; test names identify the maintained
proofs rather than claiming that mocks establish deployed behavior.

| Requirement | Offline evidence |
| --- | --- |
| R-1 catalog/identity | `products/agent-platform/tests/test_schema_guided_composition.py`: `test_catalog_rejects_ambiguous_or_oversized_metadata`, `test_read_schemas_are_not_mutation_subset_and_catalog_is_copied`, `test_concurrent_token_catalogs_and_prompts_are_isolated`, strict discovery/no-retry tests. Missing identity and empty catalog stop before elicitation. |
| R-2 complete validation | Same suite: real delete-pod `name` versus wrong keys; supported constraints and rejected schema categories; annotations/additional-properties semantics; whole-artifact rejection; exact UTF-8 bytes, depth/nodes/cycles, catalog/schema/prompt/output limits, five-step ceiling. No repair or valid-subset retention. |
| R-3 terminal outcomes | Same suite: `test_attempted_tier2_never_falls_back_or_stages_invalid_output` captured red before implementation; typed outcomes, unavailable provider at production entry, parent deadline/cancellation, and kernel failure-marker/two-value-unpacking tests. `test_remediation_plan.py` and `test_conversational_remediation.py` retain template preference and flag-off behavior. |
| R-4 grounding boundary | Prompt assertions in the concurrent-token test; synthetic target/namespace/controller/health evidence and distinct action/postcondition fields in route fixtures. These are prompt/fixture checks, not deterministic semantic verification or live human sign-off. Missing UID/owner/health evidence still blocks live acceptance. |
| R-5 staging boundaries | `test_current_catalog_drift_blocks_each_staging_boundary` covers single/review/chain schema/name/flag/failure/disposal drift; remainder validation and consumed-review retry rejection; cancellation cleanup. `test_staging_role_axis.py` preserves per-step role checks. Real-route continuation tests use distinct requester/approver tokens and stop before diagnosis if requester identity is lost. |
| R-6 safe evidence/compatibility | `test_outcome_evidence_excludes_raw_content` checks actual request correlation, executor attribution, stable outcome fields and exclusion of raw content. `test_orchestration.py` pins the local role scope. Existing full-suite contract/approval/signing regressions remain enabled; no shared schema/policy/model/VERSION edits. |
| R-7 positive/negative proofs | `products/agent-platform/tests/test_conversational_remediation_livecheck.py`: real-route one/two-step freeform park/deny cases assert exact visible and raw calls, advisory review only for two steps, zero execution and no second card; injectable controller tests reject wrong source/order/card, incomplete evidence, dispatch/approval and failed prerequisites. CLI test proves it blocks before I/O despite a paid-turn flag. `products/agent-platform/tests/test_positive_live_adapter.py`: lease cap/deadline/poison/thread proofs, wrapper blocking/streaming/structured accounting with SDK retries pinned to 0, and the live adapter driven through `run_positive` against the real app (scripted model boundary, captured audit trail) for one-/two-step deny-only acceptance plus the strict authorization-file gate. |

### Verification record (2026-12-09)

- Focused schema/livecheck/orchestration/role-axis suite: **247 passed** in 3.31s
  (`.workspaces/spec083-focused.log`).
- Full agent-platform suite: **2,445 passed, 32 subtests passed** in 54.86s
  (`.workspaces/spec083-agent-tests.log`). SDK remains enabled; exporter settings
  are `none`. Existing tests can explicitly configure localhost exporters, so this
  is not a claim that every test invocation makes zero network attempts.
- Default local livecheck: **60 passed** in 2.14s and
  `CONVERSATIONAL_REMEDIATION_LIVECHECK_LOCAL_OK`
  (`.workspaces/spec083-local-livecheck.log`). This includes test-only receipt
  fixtures, not live worker proof.
- Docs/version/secret-vocabulary checks: passed
  (`.workspaces/spec083-docs-check.log`); only eight historical frozen-spec link
  warnings and nine existing version-literal warnings. VERSION remains 0.64.0.
- First root `make verify` passed all eight Python suites and the overlay,
  dashboard, docs, policy, version, vocabulary, and secret-delivery gates, then
  failed in portal tests with worker timeouts and cascading render failures
  (`.workspaces/spec083-verify.log`). Unchanged `make portal-test` passed on rerun:
  **622 tests**, typecheck and production build (`.workspaces/spec083-portal-recheck.log`).
  No portal code, concurrency setting, or test assertion was changed.
- A second root attempt was terminated by the terminal runner at 180 seconds
  (`.workspaces/spec083-verify-rerun.log`); it is not a pass. The next background
  attempt passed through all five Postgres/delegated-auth integration gates, then
  was deliberately interrupted with pytest cleanup after 183 campaign cases to
  update a stale worker-plan discovery fixture (`.workspaces/spec083-verify-final.log`).
  Neither interrupted run is counted as a campaign pass.
- The existing real-worker plan probe now supplies the synthetic increment schema
  through both discovery seams. No worker/signing/receipt/policy logic changed.
  Its two focused development scenarios passed in 22.54s
  (`.workspaces/spec083-worker-plan.log`; 797 cases deselected, not a delivery gate).
- Fresh canonical root `make verify`: **passed**, including all eight Python suites,
  portal tests/build, cross-cutting checks, all five Postgres/delegated-auth
  integration gates, and the full crash-safety campaign
  (`.workspaces/spec083-verify-complete.log`). Campaign: **797 passed, 2 deselected,
  exit 0** in 2,307.85s (38m27s), with no subset/skip override. The two deselections
  are the campaign's intentional baseline-red exclusions, not skipped required cases.
  Evidence: `.workspaces/spec063-evidence/20261209T020307Z-0aae5b6dc6de/evidence.json`;
  stage `campaign`, exit code `0`, no host suspension, and Postgres `fsync`,
  `full_page_writes`, and `synchronous_commit` all enabled. The manifest's
  `delivery_complete: false` is intentional: local verification does not establish
  positive live acceptance or release delivery.
- `git diff --check`: passed. No provider generation/live-cluster drive, model
  change, commit/push, version bump, release, or deployment during implementation.
- Historical paid fixtures remain **19 requests / 31,452 tokens**; not rerun and
  not production-loop acceptance. Positive CLI remains **BLOCKED before I/O**.

### Adapter transport verification record (2026-12-09)

- `products/agent-platform/tests/test_positive_live_adapter.py`: **31 passed**
  in 1.54s. Lease proofs: request/token reservation caps and deadline refuse
  before I/O; missing/undersized usage and cumulative-actual overshoot poison
  the lease fail-closed; concurrent reservations never overshoot the request
  cap. Wrapper proofs: SDK `max_retries` pinned to 0; blocking, streaming
  (exhaustion, early close, mid-stream deadline) and structured-output
  accounting; failed calls release the reservation without free retries.
- Adapter end-to-end: `run_positive` driven against the real in-process app
  (real routes/parks/signing seams/durable record store, scripted model
  boundary, captured audit events served through the injected audit-client
  factory) for one-step, two-step, and the combined [1, 2] deny-only
  acceptance: freeform source, exact actions/order, advisory review only for
  two steps, one mutation card, zero approvals/execution/pending, disposal and
  deletion. Fail-closed proofs: nonzero agent retry policy, missing assessor,
  unconfigured audit service, and model-build wrap/restore with lease closure.
- CLI gate: default and `--force` remain blocked before I/O; malformed/unknown-
  key/zero-budget/nonzero-retry/wrong-shape authorization files block pre-I/O;
  missing or identical token sources block before the adapter import.
- Neighboring suites unchanged and green: livecheck + schema-guided composition
  **188 passed** in 1.63s. Full agent-platform suite after the adapter additions:
  **2,476 passed, 32 subtests passed**, exit 0 in 55.25s
  (`.workspaces/spec083-adapter-agent-tests.log`). No provider generation, live-cluster drive, model
  change, commit/push, version bump, release, or deployment. Single-step plans
  register no `PLAN_REGISTRY` entry (SPEC-081); the adapter reads their freeform
  source from the durable composition audit event and their concrete call from
  the parked card. The compose goal is prose-only so exact target literals are
  not repeated into the staging prompt's secret-literal heuristic (the display
  limitation below is respected, never bypassed).

### Display limitation found during offline acceptance

Two route fixtures initially failed after repeating `fixture-pod-1` as a bare
intent token. A direct offline check of `_staging_prompt` plus `credential_literals`
confirmed that the existing prompt's "Never echo a secret value" warning activates
user-text credential harvesting on this internal prompt. The bare mixed-alphanumeric
pod name is then an exact redaction literal, masking the visible name even though
`k8s.delete_pod.name` is a curated safe field. Raw parked signing inputs are unchanged.

The fixture now states "Replace the evidenced unhealthy pod"; exact names stay in
arguments and diagnosis, and exact card assertions remain intact. Production
redaction was not changed. This is a pre-existing display limitation, not proof that
arbitrary planner prose always yields a fully inspectable card. Deny a card whose
target cannot be verified; separately scoped masking work is needed before claiming
that limitation resolved. Positive live acceptance must not bypass it.

### Positive live acceptance record (2026-12-09, drive r8 — PASSED)

- Authorization: `.workspaces/spec083-live-authorization.json` — dev-k8s,
  deepseek / deepseek-v4-flash, ≤40 requests / ≤300,000 tokens / ≤900 s,
  retries 0, distinct requester (`luban-positive-requester`, platform-admin)
  and approver (`luban-positive-approver`, approver), subject tokens via env
  only, deny/dispose/delete-only, cleanup always. Operator-ratified before
  any paid call; the lease enforced the budget at the provider boundary.
- Prerequisites: read-only preflight passed (whole-catalog compatibility,
  target/owner/health evidence, freeform flag, distinct approver, no winning
  template, provider compatibility). Bounded fault injection (separately
  authorized): `scratch-restart-demo` command patched to a deterministic
  exit-1 rehearsal fault, scaled to 2 crash-looping replicas
  (`...7qkq9`, `...zhz86`) so the two-step scenario targets two distinct
  evidenced pods.
- Live-found defect 1 (fixed, ratified): the gateway `web.type` description
  exceeded the 512-character catalog contract, failing the whole catalog
  closed. Bounded at the connector; gateway redeployed; permanent regression
  added. No catalog/validation weakening.
- Live-found defect 2 (fixed, ratified): the blocking reply boundary applied
  blanket prose-literal redaction to the composition STRUCTURED OUTPUT, so a
  secret-hinting diagnosis (standard k8s triage names Secret/ConfigMap)
  harvested the bare pod names and masked the plan's execution arguments
  (`action_order_mismatch` on the two-step drive; live evidence archived in
  `.workspaces/spec083-r6-evidence/`). First ratified attempt (R-7 on
  arguments) was empirically rejected: it breaks non-string parameter
  validation and would substitute `***` into string execution inputs for
  off-allowlist tools. Final ratified design: `redact_composition_artifact`
  passed through a new `structured_redactor` seam on
  `runtime_kernel.reply_text` / `kernel_streaming.reply_text` (default
  posture unchanged for every other caller). The structured artifact is
  internal execution input — the same class as the raw parked payload
  signing re-reads — so dict `arguments` stay raw; prose fields keep
  `redact_assistant_text` literal masking; malformed shapes fall back to the
  blanket layer. Every display/durable surface masks independently,
  unchanged (parked card, plan review card, plan export, agent-state
  snapshot). Regression proofs: raw-under-harvest, non-string executability,
  exposure-projection fail-closed, prose credential restatement, malformed
  fallback, reply-boundary seam, and the live-shaped masking boundary
  (display masks, payload exact, full deny-only drive passes).
- Harness fixes (drive-only, no product change): one persistent anyio portal
  for the in-process TestClient (a throwaway per-request portal stranded
  cached async resources — "Event loop is closed" on denial resume); the
  adapter verifies the AUTHORITATIVE raw parked payload, never the masked
  display copy; a drive-only naming goal grounds the exact authorized
  targets when two equally-degraded replicas make a workload-only goal
  ambiguous; the verdict-file assessor treats a mid-write partial read as
  transient (r7 blocked on that race; archived in
  `.workspaces/spec083-r7-evidence/`).
- Result (r8): `POSITIVE_COMPOSITION_OK` — one-step and two-step `freeform`
  plans, exact authorized actions/arguments/order, human-assessed grounded
  postconditions (honest action-effect vs recovery separation), two-step
  owner advisory review traversed, first mutation card with the expected
  raw call, DENIED; zero approvals, zero execution_requested/completed
  across the derived-session family, complete audit/card evidence, all
  parks disposed and sessions deleted. Evidence:
  `.workspaces/spec083-r8-evidence/` (drive log, proposals, assessments,
  verdicts).
- Cleanup verified: rehearsal workload restored (`sleep 600`,
  RollingUpdate, replicas 2; both pods Running 1/1), port-forwards closed.
- Offline gate after the fixes: full agent-platform suite **2,493 passed,
  32 subtests passed** (`.s83-maskfix-full2.log`), including the restored
  SPEC-081 livecheck two-step proofs and the AST role-axis vocabulary proof
  admitting the process-local `structured_redactor` seam.
- SPEC-083 delivery gate: see the v0.65.0 release-train record below.

### Delivery gate record (2026-12-09, v0.65.0 release train)

- Root `make verify` **PASSED end-to-end, exit 0** (`.s83-verify.log`):
  agent-platform **2493** (32 subtests), tool-gateway **1087**,
  platform-gateway **564**, skills-hub **296**, audit-service **150**,
  incident-service **138**, identity-broker **63**, execution-runtime **94**,
  portal **622** (44 files) + clean `tsc && vite build`, policy **169 api /
  42 tools**, version/secret/password-policy validation, audit-contract and
  delegated custody/runtime/multi-process/edge proofs, and the SPEC-063
  execution-failure campaign **797 passed, 2 deselected, exit 0**.
- Gate blocker found and fixed: under load, the portal vitest suite exited
  non-zero with an uncaught `window is not defined` (react-dom scheduler task
  outliving jsdom teardown, attributed to `IncidentsView.test.tsx`) while all
  622 tests passed — the exact failure mode the shared drain comment in
  `src/test/setup.ts` prescribes raising the ceiling for. `DRAIN_ITERATIONS`
  3 → 6 (test-harness only; committed separately). Two consecutive full-suite
  failures reproduced it; the raised ceiling passed `make portal-test` and the
  full verify.
- 27-surface lockstep bump 0.64.0 → 0.65.0: VERSION, 8 pyproject, 8 metadata
  SERVICE_VERSION, 2 `__version__`, 8 uv.lock via plain per-product `uv lock`
  (no whole-file substitution). Verified: `make validate-version` OK; each
  uv.lock diff exactly one self-version line (editable anchor); zero leftover
  old-semver self-packages; all eight frozen `SERVICE_VERSION` imports report
  0.65.0.
- Split commits (local): `8a3f5004` composition feature (agent-platform +
  crash-campaign probe), `a704d7ab` gateway `web.type` catalog-contract fix,
  `7570327a` gated positive-acceptance machinery (platform-ops + adapter
  tests), `a1092730` portal drain ceiling, `43e7aaff` spec/guidance records;
  the release commit carries the bump, CHANGELOG close into
  `## 0.65.0 — 2026-12-09`, the dated release note + index, and the
  spec/index/roadmap `delivered` flips. Annotated tag `v0.65.0`.
- Release handoff closed (2026-12-09): the offered L3 deep security review
  ran on the committed changes and returned **no findings**; `main` pushed to
  origin (`b47879f9..eff906d0`) with the annotated tag `v0.65.0`. `make build`
  exit 0 (all images `0.65.0-dev-k8s-eff906d0`); `make deploy` (dev-k8s)
  exit 0 with every rollout successful.
- Post-deploy verification PASSED: all pods Running/Ready (the transient
  old-replicaset tool-gateway pod terminated; every old RS scaled to 0); all
  eight product deployments on `0.65.0-dev-k8s-eff906d0` and all eight installed
  distributions report **0.65.0** (no 0.64.0 residue); agent `/api/v2/health`
  `ready` (agentscope, postgres session/agent state ready); portal
  `https://aiops.luban.metasync.cc/` HTTP **200**; the rehearsal workload stays
  restored (`sleep 600`, 2/2 Running, RollingUpdate). SPEC-083 status:
  `delivered` as of the release commit; the release train is fully closed.
