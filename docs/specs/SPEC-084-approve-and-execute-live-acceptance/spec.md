# SPEC-084: Approve-and-Execute Live Acceptance (Recoverable Fault)

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-09
- approved: 2026-12-09
- delivered: 2026-12-11 as v0.66.0
- implementation: **2026-12-09** — T-0..T-10 complete and offline-proven
  (`approved → in-progress`): execute authorization loader + `run_execute`
  controller (deny-only surface byte-identical), non-billable execution-posture
  preflight, additive adapter approve leg + bounded receipt wait, exactly-once
  family evidence against the durable record store, operator-side recovery
  checks + probe-verdict capture on the delivered seam, recoverable-fault
  operator guidance (its §6 records the two-drive sequencing consequence of
  real execution as a G-1 ratification point), and the gated
  `execute-remediation-livecheck.sh` (28-proof mocked leg at implementation;
  32 in the delivered file after the dual-emitter and two-drive amendments
  + read-only `--live`
  pre-flight + authorization-gated `--live-execute`). Focused suites 58/58;
  full agent-platform 2,520 passed + 32 subtests; root `make verify` green
  end-to-end 2026-12-10 (incl. the 797-case SPEC-063 crash campaign), with two
  test-harness-only flake fixes (portal vitest drain ceiling 6→10; OTel
  global-provider shutdown in the telemetry/observability tests) — no offline
  guard weakened. The execute live authorization (G-1) was **ratified as
  drafted 2026-12-10**; the live drives, commit/push, the **v0.66.0** bump,
  release, and deployment remain separate gates.
- release slice: R4 bounded-action usability follow-up; **v0.66.0**, pinned on approval
- depends on: [SPEC-081](../SPEC-081-multi-step-remediation-plans/spec.md), [SPEC-082](../SPEC-082-postcondition-targeted-verification/spec.md), [SPEC-083](../SPEC-083-schema-guided-remediation-composition/spec.md)
- related ADRs: [ADR-0011](../../adr/0011-composition-carries-no-authority.md), [ADR-0017](../../adr/0017-bounded-read-only-multi-agent-orchestration.md)

> **Promoted from the operator-ratified spike**
> [approve-and-execute-live-acceptance-spike](../../workspace/approve-and-execute-live-acceptance-spike.md)
> (2026-12-09): all five spike questions ratified as recommended — new-spec
> promotion, emptyDir fault-marker design, ≤60 requests / ≤400,000 tokens /
> ≤1200 s budget ceiling with retries 0, explicit execution ratification with
> a non-billable policy/worker pre-flight, and the freeform knob staying
> default-off. Spec approval, implementation, paid/live calls, commit/push,
> version bump, release, and deployment remain separate gates.
>
> **Approved 2026-12-09:** the operator ratified all five Open Questions
> **exactly as recommended** (`draft → approved`); target **v0.66.0** is
> pinned and the binding [plan](plan.md) / [tasks](tasks.md) authorize
> implementation to *begin*. Commit/push, paid/live drive, the execute live
> authorization, version bump, release, and deployment remain separate gates.

## Summary

Deliver a gated **approve-and-execute** live acceptance that exercises the last
unproven leg of the diagnose→act loop on dev-k8s: distinct-human approval →
signed dispatch → execution → postcondition probe → step-chain advance →
**verified recovery** against a genuinely recoverable fault. Harness-only: no
product mutation-path code, contract, policy, or portal change.

## Motivation

- Every live acceptance in the remediation arc (SPEC-077/081/082/083) was
  **deny-only, zero dispatch**. The positive execution chain has never run
  end-to-end on the real cluster; offline proofs and deterministic tier-3
  drives cannot prove the signed-dispatch/worker/receipt interplay live.
- The SPEC-083 rehearsal fault was spec-level and **unrecoverable** by
  `k8s.delete_pod` (the gateway's only k8s mutation) — drive r8's assessment
  records that the replacement re-enters CrashLoopBackOff. A recovery proof
  needs a fault whose fix IS the admitted mutation.
- The freeform default-on decision (and any later autonomous-resolve trust
  decision) needs recovery evidence, not just proposal-quality evidence
  (the 6/6-vs-0/6 comparison) — the SPEC-071 R-3 measurement-gate pattern.

## Requirements

### R-1: Execute authorization class, disjoint from deny-only

A strict operator authorization file with an explicit `mode: "execute"` field,
the same environment/provider/model/budgets/retries/scenarios/cleanup/token
discipline as the SPEC-083 authorization, and exact pod targets.

Acceptance criteria:

- The deny-only loader rejects any file carrying `mode` (unknown-field
  discipline); the execute loader rejects missing/`"deny"` mode, malformed
  budgets, retries ≠ 0, and scenario shapes other than [[1],[2]].
- No env bypass, `--force`, transport-from-environment, or authorization reuse
  across modes; tokens read from the named env vars only, never printed/written.
- Offline proofs cover every rejection code with malformed inputs.

### R-2: Execute-mode controller, fail-closed, cleanup always

A sibling of `run_positive` (new module; the deny-only controller stays
byte-identical) driving: preflight → compose → exact-order check → separate
human grounding assessment → card → **approve** → bounded receipt wait →
recovery evidence → exactly-once family evidence → dispose/delete.

Acceptance criteria:

- Preflight adds a **non-billable execution-posture check** (policy allows the
  approver role to approve the admitted mutation; worker reachable) before any
  model call, alongside the SPEC-083 preflight fields.
- Any target/order/card mismatch blocks BEFORE approval; execution failure,
  probe refusal, chain divergence, or receipt timeout are recorded BLOCKED
  outcomes with stable secret-free codes — never a retry or substituted mutation.
- The requester never approves; cleanup (dispose parks, delete sessions,
  restore workload) runs on every exit path including BLOCKED.
- The cumulative provider-boundary lease covers diagnosis, composition,
  staging, postcheck, and chain turns (retries pinned 0).

### R-3: Adapter approve leg on the production surface

`approve(session, confirm_id)` calls the production `POST /api/v2/chat/confirm`
with the approver bearer and waits, bounded by the lease deadline, for the
execution receipt and postcheck/chain frames; `family_evidence` gains
exactly-once execute assertions.

Acceptance criteria:

- No new mutation-path machinery: the decision rides the delivered resume
  path; the worker verifies requester + approver bearers against signed
  identities unchanged.
- The deny-only adapter surface (`deny`, `dispose_and_delete`, raw-parked
  verification, token refresh, persistent portal) is unchanged.
- Exactly-once evidence per executed step: 1 approval, 1 `execution_requested`,
  1 `execution_completed`, 0 extra dispatches across the derived-session family.

### R-4: Recoverable fault rehearsal procedure (operator-side)

A documented emptyDir fault-marker rehearsal on `scratch-restart-demo`
(dev-luban-aiops): marker-check container command + emptyDir volume; injection
via operator-side `kubectl exec touch /scratch/fault-marker` + PID-1 kill;
recovery via the admitted `k8s.delete_pod` (fresh emptyDir on the replacement).

Acceptance criteria:

- Injection and restore are operator-side kubectl steps outside the platform;
  no platform fault-injection tooling is added.
- The fault is deterministic: faulted pods crash-loop with a fixed log line;
  the replacement starts clean, Ready, restarts stable at 0.
- Cleanup always restores the clean sleep-600 spec / RollingUpdate / replicas 2.
- Blast radius bounded to the scratch workload; exact pod names in the
  authorization; no other workload targeted.

### R-5: Recovery evidence, independent of the execution receipt

The drive asserts real recovery via operator-side read-tier cluster checks
(replacement Ready, stable zero restarts, clean log) for EVERY executed step;
the SPEC-082 postcondition-probe verdict is captured as independent platform
evidence **where the delivered seam emits it** — the chain advance from a
non-final step of a registered multi-step plan. A green receipt alone never
passes the acceptance.

Acceptance criteria:

- Single-step: recovery asserted after execution via the operator-side checks.
  The delivered SPEC-082 seam emits no probe verdict for single-step plans
  (they register no plan; grounding correction ratified 2026-12-09), so the
  operator-side recovery assertion is the independent evidence.
- Two-step: chain advance through the delivered SPEC-081 seam (re-diagnosis +
  step-2 staging), per-step cards/approvals individually gated; both pods
  recovered; step 1's `post_execution_verification` verdict captured (the
  final step completes the plan without a probe — delivered behavior).
- Receipt-success-but-no-recovery is a BLOCKED outcome (the exact failure mode
  this spec exists to catch).

### R-6: Gated two-leg livecheck entry

The established pattern: a mocked-I/O pytest leg collected by `make verify`
plus an explicit operator `--live` drive leg reachable only via
`--authorization <file>`.

Acceptance criteria:

- The mocked leg proves controller logic, authorization cross-rejection,
  exactly-once evidence assertions, and fail-closed paths with a scripted
  dispatch/receipt double (no cluster, no network, no paid call).
- The live leg fires no model call before preflight passes; the billable drive
  runs only under a separately ratified execute authorization.
- The check cannot be skipped silently (mocked leg in the ordinary suite).

### R-7: Records and operator guidance

Spec/index/roadmap reconciliation, operator guidance for the rehearsal and
drive, and archived evidence (proposals, assessments, verdicts, receipts,
probe results, audit family) on completion.

Acceptance criteria:

- Deny-only acceptance artifacts (SPEC-077/081/082/083) remain valid and
  unchanged; this is additive evidence.
- The freeform knob stays default-off in production regardless of outcome;
  a default-on decision remains a separate measurement-gated operator decision.

## Non-Goals

- New mutation tools (rollout restart, scale, patch) — the acceptance proves
  the delivered catalog, not an extended one.
- Any product mutation-path, contract, policy-action, portal, or ADR change.
- Freeform default-on (separate measurement-gated decision).
- Autonomous resolve (ADR-0017 Decision-2 trigger unchanged).
- Unattended machine-trigger ingestion (`FU-076`, still deferred).
- Retrying failed executions or relaxing any grounding/approval gate.

## Impact

- products touched: `shared/platform-ops/e2e` (new execute controller +
  livecheck script + adapter approve leg), `products/agent-platform/tests`
  (mocked leg); **no product src change**
- contracts touched: none
- identity / policy / audit / execution safety impact: none new — the drive
  exercises the delivered gates with a real approve under an explicit,
  bounded, separately ratified execute authorization; closed audit enum
  unchanged (existing `execution_requested`/`execution_completed` events)
- living state docs to update on delivery: spec index, delivery roadmap,
  CHANGELOG, release note, spike memo banner

## Open Questions

**All five resolved 2026-12-09 — ratified by the operator exactly as recommended.**

- **OQ-1 (target version):** harness-only change, but the house lockstep bump
  still applies. Recommendation: **v0.66.0** (next minor after v0.65.0),
  pinned on approval.
- **OQ-2 (controller placement):** new module `execute_composition.py`
  sibling vs. a mode parameter inside `positive_composition.py`.
  Recommendation: **new module** — the deny-only controller stays
  byte-identical and the two authorization classes cannot cross-contaminate.
- **OQ-3 (recovery assertion surface):** operator-side kubectl read checks in
  the drive vs. gateway read tools through the adapter. Recommendation:
  **operator-side kubectl** for the drive's recovery assertion (trusted,
  outside the model boundary), with the platform probe verdict captured as
  independent evidence — the drive's correctness must not depend on
  model-mediated reads.
- **OQ-4 (receipt wait policy):** bounded polling of durable audit/session
  evidence under the lease deadline, fail-closed timeout code, no mutation
  retry. Recommendation: **as stated**; the wait budget is part of the
  ratified seconds ceiling, not an extension of it.
- **OQ-5 (offline dispatch double):** the mocked leg cannot dispatch for real;
  a scripted worker/receipt double proves the controller's exactly-once and
  fail-closed logic offline. Recommendation: **scripted double**, with the
  real signed dispatch proven only by the live leg.

## Changelog

- 2026-12-09: created as `draft`, promoted from the operator-ratified spike
  (all five spike questions ratified as recommended).
- 2026-12-09: **approved** — all five Open Questions ratified exactly as
  recommended; target v0.66.0 pinned; implementation authorized to begin.
- 2026-12-09: **R-5 grounding correction ratified by the operator** — the
  delivered SPEC-082 probe seam fires only on the chain advance from a
  non-final step of a registered multi-step plan (single-step plans register
  nothing; the final step completes without a probe). R-5 now captures the
  verdict where emitted and rests single/final-step recovery on the
  operator-side read-tier checks (OQ-3); no gate weakened, no product change.
- 2026-12-10: **implemented** (`approved → in-progress`) — T-0..T-10 complete
  and offline-proven; root `make verify` green end-to-end (incl. the 797-case
  SPEC-063 crash campaign). Two test-harness-only flake fixes (portal vitest
  drain ceiling 6→10; OTel global-provider shutdown in the
  telemetry/observability tests); no offline guard weakened. The operator
  guidance §6 two-drive sequencing point is carried to G-1 for ratification.
  The execute live authorization, live drive, commit/push, the v0.66.0 bump,
  release, and deployment remain separate gates.
- 2026-12-10: **two-drive procedure ratified by the operator** (operator
  guidance §6) — real execution renames scenario 1's replacement, so the live
  acceptance runs as Drive A ([[1]]) then Drive B ([[2]] with freshly faulted
  current pods), each under its own G-1 authorization. Bounded loader
  amendment landed: execute mode accepts exactly [[1]], [[2]], or [[1],[2]];
  every other shape still blocks pre-I/O, exact-target discipline unchanged,
  deny-only surface byte-identical. Offline re-proof: 62/62 focused suites
  (incl. the new loader-shape and single-drive green proofs).
- 2026-12-10: **G-1 execute live authorization ratified as drafted**
  (`docs/workspace/spec084-g1-execute-authorization.md`): mode `execute` on
  dev-k8s, deepseek/deepseek-v4-flash, per-drive ceilings ≤60 requests /
  ≤400,000 tokens / ≤1200 s with retries 0, two-drive procedure (Drive A
  [[1]], Drive B [[2]]), distinct requester/approver with
  `SPEC084_REQUESTER_TOKEN` / `SPEC084_APPROVER_TOKEN`, always-restore
  cleanup. Both draft authorizations loader-verified offline and
  cross-rejected by the deny-only loader. Exact faulted pod names are
  recorded post-injection and operator-confirmed before each drive. The
  live drives, records, commit/push, the v0.66.0 bump, release, and
  deployment remain separate gates.
- 2026-12-10: **operator guidance §2 TERM-trap amendment ratified by the
  operator** — live G-2 attempt showed the kernel drops in-namespace signals
  to PID 1 without a handler, so the ratified `kill 1` injection could not
  restart the marker-check container. The §2 command gains
  `trap 'exit 1' TERM` + `sleep 600 & wait`; injection commands, fault
  design, log vocabulary, and recovery semantics unchanged (guidance §2
  records the root cause). No product change, no gate weakened.
- 2026-12-10: **standing conditional grounding accept ratified by the
  operator (Drive A only)** — operator guidance §10. Drive A attempts 1–4
  failed closed with zero execution (assessment-window timeout; card-TTL
  expiry ×2 at the delivered 600 s `AGENT_HITL_CONFIRM_TIMEOUT`; and a
  `protocol_unsupported` handoff refusal when the drive kernel lacked the
  deployed admission posture — launcher corrected to mirror it). Chat
  verdict latency exceeds the card TTL, so the operator pre-accepted the
  grounding assessment conditional on exact conformance with the ratified
  Drive A scenario (freeform, exact tool/arguments/order, raw card match);
  any deviation writes no verdict and blocks. No controller gate weakened;
  the TTL is never raised; Drive B needs its own ratification.
- 2026-12-10: **Drive A attempt 5: real execution + verified recovery; drive
  BLOCKED `execution_count_mismatch` (harness counting defect, ratified
  amendment).** The standing conditional accept applied on exact
  conformance; the distinct approver's approve rode the production confirm
  route; ONE signed v3 dispatch (handoff 200) executed `k8s.delete_pod` on
  `scratch-restart-demo-78546459fb-rncd6`; the replacement
  `scratch-restart-demo-78546459fb-xb7bm` recovered (Ready, restarts 0,
  clean start). Root cause of the block: the delivered kernel trail
  (SPEC-037) and the worker's ledger-fact mirror (SPEC-063 handoff) EACH
  emit `execution_requested`/`execution_completed` for the same dispatch —
  two audit rows per event type sharing one `execution_id` — while
  `execute_family_evidence` counted raw rows (the offline double had never
  modeled the worker mirror). **Operator-ratified amendment (harness-only,
  no product src change, no gate weakened):** exactly-once evidence counts
  DISTINCT `execution_id`s (family + per-step); `succeeded` requires one
  distinct id with all its completed rows succeeded; a row missing its
  execution_id never collapses (fail-closed); a genuine extra dispatch
  carries a new id and is still refused. Controller assertions unchanged.
  Offline double now emits the worker-mirror rows; the extra-dispatch proof
  uses a new execution_id; a new proof refuses conflicting emitter
  outcomes. Evidence archived (`.workspaces/spec084-*-attempt5*`,
  `spec084-drive-a-attempt5-audit-evidence.log`).
- 2026-12-10: **Drive A re-drive plan ratified by the operator**: after the
  offline re-proof, re-inject the marker fault into a current pod, amend the
  Drive A authorization to the new exact faulted name (operator-confirmed),
  and extend the §10 standing conditional accept to that amended exact
  target only (same exact-conformance mechanics; guidance §11). Drive B
  still needs its own ratification.
- 2026-12-11: **Drive A PASSED (attempt 7).** Attempt 6 failed closed
  `first_card_missing` (transient `empty_proposal` — the model submitted no
  tool call; zero execution, cleanup ran; archived). Attempt 7, same
  ratified authorization amended to `scratch-restart-demo-78546459fb-xb7bm`
  (re-injected marker fault, CrashLoopBackOff evidenced): standing accept
  applied on exact conformance, distinct approver approved on the
  production confirm route, ONE signed v3 dispatch (handoff 200,
  `execution_id 09ad7ee0-8873-4821-9460-d87fe71ab566`) executed
  `k8s.delete_pod`; replacement `scratch-restart-demo-78546459fb-7d5b4`
  Ready / restarts 0 / `spec084-clean-start`; exactly-once family evidence
  green under the dedup amendment (2 audit rows per event type, 1 distinct
  execution_id, 0 extra dispatches, 1 approval, 0 pending);
  `EXECUTE_COMPOSITION_OK` (approved/executed/recovered = 1); cleanup ran.
  Full agent-platform suite 2525 passed; root `make verify` exit 0
  (`.s84-a5-verify.log`). Evidence: `.workspaces/spec084-*-attempt7*`,
  `spec084-drive-a-attempt7-audit-evidence.log`,
  `spec084-drive-a-reinjection-evidence.log`. Drive B ([[2]]) remains a
  separate gate with its own injection, authorization, and ratification.
- 2026-12-11: **Drive B injection + standing conditional accept ratified
  (guidance §12).** Both current pods faulted via the §3 marker procedure
  (`vp6w4` surviving original, `7d5b4` Drive A replacement), crash-loops
  evidenced; [[2]] authorization names exactly `vp6w4` then `7d5b4`
  (execute loader accepts, deny-only cross-rejects). The operator ratified
  a Drive-B-scoped standing conditional accept on exact conformance
  (freeform + exact two-step actions/order at assessment time; owner-review
  shape). Owner review, raw parked-card verification before every approval
  (incl. the chain-staged step-2 card), probe verdict, per-step recovery,
  and exactly-once evidence remain unchanged controller gates.
- 2026-12-11: **Drive B attempts 1–3 all failed closed with zero execution**
  (attempts 1 and 3: `action_order_mismatch` on the SAME systematic
  reversal — the model consistently stages `7d5b4` before `vp6w4`; attempt
  2: transient `empty_proposal`). Cleanup ran on every attempt; faults
  stayed active. **Order amendment ratified by the operator:** the [[2]]
  authorization's step order is amended to `7d5b4` → `vp6w4` to match the
  model's demonstrated staging (guidance §12). Step order carries no safety
  significance here — both names exact and faulted; raw card verification,
  distinct-human approval, probe verdict, per-step recovery, and
  exactly-once evidence are order-independent and unchanged.
- 2026-12-11: **Drive B attempt 4 failed closed `chain_diverged` AFTER step
  1's real execution; step 2 never dispatched.** Standing accept applied on
  exact conformance (amended order `7d5b4` → `vp6w4`); owner review
  continued; step 1 approved on the production confirm route; ONE signed
  dispatch (`execution_id fe20ed69…`, handoff 200) really deleted `7d5b4`;
  replacement `wr2s6` came up clean. The delivered SPEC-082 postcheck seam
  ran four successful `post_execution_diagnosis` turns, but the
  `post_execution_verification` turn hit two gateway 400s and an AgentScope
  stream error, finished outcome=error, and failed closed offering re-plan;
  the controller blocked `chain_diverged`, cleanup aborted the re-plan park
  and deleted the session. Fail-closed behavior exactly as delivered;
  transient probe-turn failure, no harness defect. Evidence:
  `.workspaces/spec084-live-drive-b-attempt4.log`,
  `spec084-drive-b-attempt4-audit-evidence.log`. `vp6w4` remains faulted
  (never dispatched); Drive B re-drive needs a fresh injection into `wr2s6`
  and an amended [[2]] target with its own ratification.
- 2026-12-11: **Drive B re-drive prepared and ratified (guidance §13).**
  Marker fault re-injected into `wr2s6` (both current pods crash-looping,
  evidenced); [[2]] authorization amended to exactly `wr2s6` then `vp6w4`
  (newest-first, matching the model's demonstrated staging; execute loader
  accepts, deny-only cross-rejects); standing conditional accept extended
  to the amended exact targets/order only, all controller gates unchanged.
  Operator ratified §13 as drafted and authorized the synchronized launch
  (attempt 5).
- 2026-12-11: **Drive B attempt 5 failed closed `action_order_mismatch`,
  zero execution — model staging order is unstable.** Under the §13 amended
  authorization (`wr2s6` → `vp6w4`), the model staged `vp6w4` first then
  `wr2s6` — the opposite direction from attempts 1–4, which consistently
  staged the newer replacement first. The "newest-first" hypothesis behind
  the §13 amendment is falsified: ordering varies across runs, making
  order-mismatch blocks an expected retry cost of the exact-order gate
  (which worked as delivered; blocked before assessment/approval/dispatch;
  audit shows zero execution rows; cleanup ran). Both pods remain faulted.
  Evidence: `.workspaces/spec084-live-drive-b-attempt5.log`,
  `spec084b-*-attempt5.json`, `spec084-drive-b-attempt5-audit-evidence.log`,
  guidance §13 addendum.
- 2026-12-11: **Harness order-hint amendment ratified (operator).** Root
  cause of the unstable staging: the compose prompt said "in the authorized
  order" but never conveyed the order (exact pod names are deliberately kept
  out of the prompt to avoid the staging secret-literal heuristic that masks
  the durable card), so the model derived its own order from evidence each
  run. `positive_live_adapter._compose_message` now appends a prose-safe,
  evidence-groundable order clause for two-step plans ("restart the more
  recently started pod first, then the pod that has been crash-looping
  longer") matching the [[2]] authorization `wr2s6` → `vp6w4`. No pod-name
  literals added; the controller's exact-order gate is unchanged and still
  fails closed on any mismatch. Masking test monkeypatches `_compose_message`
  (unaffected); 38 targeted proofs green.
- 2026-12-11: **Drive B attempt 6 failed closed `action_order_mismatch`
  again, zero execution — and the attempt-5 order hint was never delivered.**
  The hint had been added to `positive_live_adapter._compose_message`, but the
  Drive-B runner monkeypatches `adapter._compose_message` with its own
  `_naming_message` (no order clause), so attempts 5 AND 6 both ran unhinted.
  The model staged `vp6w4` first, `wr2s6` second BOTH times — a stable
  WORST-FIRST heuristic (vp6w4: restartCount 86 / ~23 h; wr2s6: ~19 / ~178 m)
  grounded in its own diagnosis evidence. The earlier newest/oldest
  "instability" framing was wrong; the `[wr2s6, vp6w4]` authorization was
  fighting the model's natural order. Audit: zero execution rows; cleanup ran
  (session `ses-a5244442` deleted); both pods remain faulted. Evidence:
  `.workspaces/spec084-live-drive-b-attempt6.log`,
  `spec084b-proposal-attempt6.json`,
  `spec084-drive-b-attempt6-audit-evidence.log`, guidance §13 addendum.
- 2026-12-11: **Drive B worst-first amendment ratified (guidance §14).**
  Operator ratified: amend the [[2]] authorization order to worst-first
  `vp6w4` → `wr2s6` (matching the model's demonstrated staging), relocate +
  flip the order hint into the Drive-B runner's `_naming_message` (the message
  actually sent) so prompt + authorization + model agree, and flip the
  `positive_live_adapter` hint to match. No pod-name literals added; the
  exact-order gate is unchanged and still fails closed. Standing conditional
  accept extended to the worst-first exact targets/order only; all controller
  gates unchanged. Loader accepts `[[vp6w4, wr2s6]]`, deny-only cross-rejects.
- 2026-12-11: **Drive B attempt 7 fail-closed `first_card_missing`
  (transient `empty_proposal`, zero execution).** The compose turn made one
  model call and submitted no tool proposal (`outcome=no_proposal
  code=empty_proposal source=None`), so order was never evaluated. Audit:
  zero execution rows; cleanup ran (session `ses-86a4e7be` deleted). Same
  transient class as Drive A attempt 6 / Drive B attempt 2; retried.
  Evidence: `.workspaces/spec084-live-drive-b-attempt7.log`,
  `spec084-drive-b-attempt7-audit-evidence.log`.
- 2026-12-11: **Drive B attempt 8 — worst-first amendment WORKED; step 1
  really executed exactly-once with real recovery; the delivered postcheck
  seam fail-closed `chain_diverged` on substantive grounds; step 2 never
  dispatched.** `STANDING_VERDICT_APPLIED (exact conformance verified)` — the
  model staged worst-first `vp6w4` → `wr2s6`, matching the amended [[2]]
  order (the exact-order gate passed for the first time on Drive B). Owner
  review continued; step 1 approved on the production confirm route; ONE
  signed dispatch (`execution_id f2112ee3…`, handoff 200, single confirm_id
  `d192eb80…`) really deleted `vp6w4`; replacement `ptlvn` reached Ready 1/1
  with 0 restarts (clean recovery). Execution accounting exactly-once: 2 rows
  per type, 1 distinct execution_id, status succeeded; step 2 (`wr2s6`) got no
  confirm/dispatch. Then the delivered SPEC-081/082 post-execution
  verification graded `met=False` and parked a re-plan → controller blocked
  `chain_diverged`; cleanup ran (session `ses-1a86db0d` deleted).
  **Root cause (retrieved from the audited verdict evidence, not timing):**
  `ptlvn` WAS Ready, but the grader returned `met=False` because (1) the
  read-only re-diagnosis could NOT ATTRIBUTE the deletion to the step ("deleted
  by something outside this session … I did not do it and cannot attribute
  it"), (2) the SPEC-083 field-aware masking redacted the diagnosis table's
  replacement-pod row so the recovery values were "not actually readable in the
  returned text", and (3) the second faulted pod `wr2s6` (still crash-looping
  by design, it is step 2's target) left "the fault … not cleared in the
  namespace"; under its strictness rule, unattributable deletion + partially
  redacted evidence → `met=false`. This is delivered fail-closed product
  behavior, reproducible (attempt 4 diverged the same way), and is a
  substantive finding about the two-step chain's postcheck grading — NOT a
  harness defect. Evidence: `.workspaces/spec084-live-drive-b-attempt8.log`,
  `spec084b-{proposal,verdict,assessment}-attempt8.json`,
  `spec084-drive-b-attempt8-audit-evidence.log`,
  `spec084-drive-b-attempt8-postcheck-evidence.log`.
- 2026-12-11: **G-3 CLOSED — operator decision; Drive B accepted as a live
  fail-closed divergence demonstration; product gap filed as SPEC-085.** Drive
  A ([[1]]) PASSED end-to-end (attempt 7). Drive B ([[2]]) attempt 8 proved
  every safety property with a REAL step-1 mutation (exact-order conformance,
  distinct-human approval, one signed dispatch, exactly-once audit, real
  operator-verified recovery, fail-closed halt with step 2 never dispatched,
  cleanup). The delivered postcheck seam's `met=False` is correct fail-closed
  behavior; the [[2]] two-step happy path is blocked by its non-attribution +
  masking-blinded + whole-workload grading. Operator accepted this as Drive B's
  outcome and filed the gap as **SPEC-085** (draft, non-blocking, out of scope
  for v0.66.0). The controller's `chain_diverged` refusal was NOT weakened.
  Proceeding to G-4 cleanup + G-5 release train.
- 2026-12-11 (evening): **stale-relaunch note (no live effect).** A resumed
  agent session operating on pre-G-3-closure context re-launched the Drive B
  launcher after G-3/G-4 had closed; it failed closed at token mint
  (`MINT_FAILED`, forwards already terminated per G-4) — zero sessions, zero
  billable calls, zero dispatch, no cluster or record mutation. Evidence kept
  as `.workspaces/spec084-live-drive-b-stale-relaunch-mintfailed.log`.
  Records reconciled against the authoritative G-3/G-4 closure state.
- 2026-12-11: **delivered as v0.66.0** (`in-progress → delivered`) — the G-5
  release train closed: root `make verify` rerun green end-to-end
  (`MAKE_VERIFY_EXIT=0`, SPEC-063 campaign 797 passed; the first rerun's
  campaign failure was proven environmental — the campaign evidence recorded
  `host_suspension.suspended=true`, the host slept ~67 min mid-campaign and
  the disposable Postgres died with it — and the second rerun's portal-leg
  exit was the documented vitest scheduler-drain race with all 622 tests
  passing, fixed by raising `DRAIN_ITERATIONS` 10 → 16 per the file's own
  raise-in-place guidance, test-harness only); the 27-surface lockstep bump
  validated (`make validate-version`, eight `uv lock --check`, frozen
  `SERVICE_VERSION`/`__version__` imports all 0.66.0); spec/index/roadmap
  flipped to `delivered`; SPEC-085 indexed as `draft`. Commit/tag, the L3
  deep review + push, and deployment remain separate gates.
- 2026-12-12: **release handoff record closed (G-5).** Split commits
  `ba64bc14` (harness), `17ef3ced` (offline proofs + verify-flake fixes),
  `2f08a7a6` (spec/guidance records + SPEC-085 draft), `f0249dde` (release
  v0.66.0); annotated tag `v0.66.0` on `f0249dde`. The offered L3 deep
  review ran clean (**0 findings**, operator-ratified) before push; pushed
  `ca0a7785..f0249dde main` + tag `v0.66.0`. `make build` produced the
  coordinated clean tag `0.66.0-dev-k8s-f0249dde` (no `-dirty`); `make
  deploy` to dev-k8s exit 0. Post-deploy verification: all 8 products +
  web-ui running `luban-aiops/*:0.66.0-dev-k8s-f0249dde`, pods 1/1 Ready
  with 0 restarts (the out-of-band sample app acme-admin intentionally
  remains on its own tag; scratch-restart-demo restored 2/2 on the clean
  spec per G-4); portal served HTTP 200 with the fresh asset
  `assets/index-C2Dqg2xI.js`; gateway `/metrics` 200 and the auth-gated
  policy route 401 as expected; temporary port-forwards torn down (0
  listeners). This handoff-record commit is the last gate before its own
  push.
- 2026-12-16: **G-3 re-drive addendum — Drive B [[2]] two-step happy path
  PASSED on the real dev-k8s cluster (attempt 1)** under SPEC-085's hardened
  postcheck seam (v0.67.0), closing the gap attempt 8 left. Operator-ratified
  R-A/R-B/R-C gates; exact-order conformance with zero retries; step-1
  postcheck `met=True` (receipt attribution + raw evidence + per-step
  scoping; settling armed at 30 s, not needed); step 2 staged/approved/
  executed/recovered; plan completed without `chain_diverged`; exactly-once
  audit family per step; always-restore cleanup verified (settle knob
  reverted). Verification-only: harness + product source unchanged. Records:
  tasks.md G-3 addendum, operator guidance §16,
  `docs/workspace/spec085-drive-b-live-redrive-plan.md` §12, evidence
  `.workspaces/spec085-*`. A docs-only v0.67.1 verification release remains a
  separate operator gate. *(Superseded 2026-12-17: v0.67.1 shipped with the
  R-4 settling-stability hardening (`14c88472`) per the 2026-12-16 L3
  finding — not docs-only; see the v0.67.1 CHANGELOG and release note.)*