# SPEC-084 Implementation Tasks

Derived from the binding [plan](plan.md); **operator-approved 2026-12-09**
([spec](spec.md), all five Open Questions ratified exactly as recommended).
Implementation is authorized to begin; commit/push, version bump, paid/live
drive, release, and deployment remain separate gates.

## Implementation

- [x] T-0 Record spec approval and binding plan; pin target version (OQ-1);
  VERSION unchanged until the release gate. *(2026-12-09: spec `approved`,
  v0.66.0 pinned; plan/tasks binding; index + roadmap reconciled.)*
- [x] T-1 Execute authorization loader + cross-rejection proofs (R-1):
  `mode: "execute"` required, deny-only loader rejects `mode`, malformed
  inputs block pre-I/O with stable codes. *(2026-12-09:
  `execute_composition._load_execute_authorization`; cross-rejection + field
  discipline + CLI gates proven in `tests/test_execute_composition.py`.)*
- [x] T-2 Execute controller `run_execute` with fail-closed BLOCKED codes and
  always-runs cleanup (R-2); deny-only controller byte-identical. *(2026-12-09:
  `execute_composition.run_execute`; every fail-closed path proven offline.)*
- [x] T-3 Non-billable execution-posture preflight (policy + worker) before
  any model call (R-2). *(2026-12-09: `execution_posture` — settings, worker
  readiness, deployed-bundle fingerprint, delivered tier-2 engine approver
  grants against the REAL dev-k8s bundle; posture-before-model-call proven.)*
- [x] T-4 Adapter `approve` leg on `POST /api/v2/chat/confirm` + bounded
  receipt wait under the lease deadline (R-3, OQ-4); deny-only adapter surface
  byte-identical. *(2026-12-09: additive `approve` / `_wait_execution_receipt`;
  receipt timeout proven under a shrunken lease deadline.)*
- [x] T-5 Exactly-once family evidence assertions (approvals /
  execution_requested / execution_completed per step, zero extra dispatches)
  (R-3). *(2026-12-09: `execute_family_evidence` verifies approvals against the
  durable record store (agent-service emits no confirmation_decided); extra
  dispatch proven BLOCKED.)*
- [x] T-6 Recovery assertion (operator-side read-tier checks, every executed
  step) + SPEC-082 probe verdict capture where the delivered seam emits it
  (two-step step 1; R-5 grounding correction ratified 2026-12-09) + SPEC-081
  chain-advance capture; receipt-without-recovery BLOCKED (R-5, OQ-3).
  *(2026-12-09: `recovery_evidence` / `postcheck_verdict`; green drive asserts
  3 recovery checks + verdict only on the two-step chain advance;
  receipt-without-recovery and checker-exception paths proven BLOCKED.)*
- [x] T-7 Recoverable-fault operator guidance: emptyDir marker-check spec,
  injection, deterministic crash-loop verification, always-restore cleanup
  (R-4). *(2026-12-09:
  `docs/workspace/spec084-recoverable-fault-operator-guidance.md`; §6 records
  the drive-sequencing consequence of real execution (replacement rename) as a
  G-1 ratification point — recommended two-drive procedure, no gate weakened.
  Ratified by the operator 2026-12-10: bounded loader amendment landed
  ([[1]] / [[2]] / [[1],[2]] only), spec changelog recorded, 62/62 focused
  re-proof incl. single-drive green drives.)*
- [x] T-8 Two-leg livecheck entry: mocked-I/O pytest leg with scripted
  dispatch/receipt double collected by the ordinary suite; gated `--live`
  drive reachable only via `--authorization <file>` (R-6, OQ-5).
  *(2026-12-09: `execute-remediation-livecheck.sh` — `--local` (28 proofs at
  implementation; 32 in the delivered file after the dual-emitter and
  two-drive amendments),
  `--live` read-only pre-flight, `--live-execute --authorization <file>`;
  default-blocked and usage legs verified.)*
- [x] T-9 Focused + full agent-platform regression gates; root `make verify`
  including the crash-safety campaign. *(2026-12-10: focused suites 58/58;
  agent-platform 2,520 passed + 32 subtests; root `make verify` exit 0
  end-to-end — portal 622/622 (44 files), docs 0 errors, policy 169+42
  scenarios, version 0.65.0 match, audit-contract + all four delegated proofs,
  SPEC-063 campaign 797 passed. Two test-harness-only flake fixes: portal
  vitest `DRAIN_ITERATIONS` 6→10 (documented SPEC-083 ceiling policy) and
  `shutdown_otel_globals` in test_telemetry/test_observability (leaked global
  OTel export threads tripped the tier-2 offline guard under load); no offline
  guard weakened. One verify pass failed on host load (OrbStack VM, load
  average 29) with portal hook timeouts — environmental, rerun green.)*
- [x] T-10 Reconcile living docs: spec index, roadmap, spike memo banner,
  operator guidance (R-7). *(2026-12-10: spec `approved → in-progress` with
  implementation record; specs index + delivery roadmap implementation-status
  appends; spike memo banner carries the G-1 §6 ratification point; operator
  guidance delivered at T-7.)*

## Acceptance and Release Gates (separate ratifications)

- [x] G-1 Ratify the execute live authorization: environment dev-k8s,
  provider/model, ≤60 requests / ≤400,000 tokens / ≤1200 s, retries 0, exact
  faulted pod targets for both scenarios, distinct requester/approver, token
  env names, explicit EXECUTION ratification, always-restore cleanup.
  *(2026-12-10: **ratified as drafted** —
  `docs/workspace/spec084-g1-execute-authorization.md`; two-drive procedure
  (Drive A [[1]], Drive B [[2]]), per-drive ceilings, deepseek/deepseek-v4-flash,
  distinct requester/approver, `SPEC084_*_TOKEN` env names, always-restore
  cleanup. Both draft files loader-verified offline and cross-rejected by the
  deny-only loader. Exact faulted pod names are recorded post-injection (§4)
  and operator-confirmed before each drive; placeholders are not drive-ready.
  G-2 injection authorized to proceed under this ratification.)*
- [x] G-2 Operator-side fault injection under G-1 (ratified two-drive
  sequencing: Drive A faults ONE pod; Drive B faults BOTH current pods;
  deterministic marker log); preflight posture check green.
  *(Closed 2026-12-11: Drive A injection evidenced (guidance §3–§4,
  `.workspaces/spec084-drive-a-*-evidence.log`); Drive B both-pod injection
  evidenced (guidance §12, `.workspaces/spec084-drive-b-injection-evidence.log`);
  re-injection for the dedup-amendment re-drive evidenced
  (`.workspaces/spec084-drive-a-reinjection-evidence.log`). Preflight posture
  green on every drive attempt. G-2 is an operator-side cluster action whose
  evidence lives in the guidance trail and `.workspaces/` logs.)*
- [x] G-3 Live drive: single-step approve → signed dispatch → execute →
  postcheck → verified recovery; two-step chain likewise; exactly-once audit
  family; evidence archived (proposals, assessments, verdicts, receipts, probe
  results).
  *(Drive A attempts 1–4 failed closed with zero execution: assessment-window
  timeout; card-TTL expiry ×2; admission-posture `protocol_unsupported` +
  receipt timeout. Attempt 5: standing accept applied, ONE real signed
  dispatch executed `k8s.delete_pod` on rncd6, replacement xb7bm recovered
  (Ready / restarts 0 / clean start); drive BLOCKED `execution_count_mismatch`
  — harness counted raw audit rows while the delivered kernel trail + worker
  ledger mirror emit two rows per dispatch. Operator-ratified amendment:
  exactly-once counts distinct execution_ids (adapter + offline double;
  controller unchanged; guidance §11). Re-drive plan ratified: re-fault a
  current pod, amend the authorization target, standing accept extended to
  the amended exact target only. Evidence: `.workspaces/spec084-*-attempt5*`.)*
  *(2026-12-11: attempt 6 fail-closed `first_card_missing` (transient
  empty_proposal, zero execution). **Drive A PASSED — attempt 7** on the
  amended target xb7bm: standing accept on exact conformance, distinct-human
  approve, one signed v3 dispatch (execution_id 09ad7ee0…), replacement 7d5b4
  Ready / restarts 0 / clean start, exactly-once family evidence green under
  the dedup amendment, EXECUTE_COMPOSITION_OK, cleanup ran. Full suite 2525
  passed; root make verify exit 0. Evidence: `.workspaces/spec084-*-attempt7*`,
  `spec084-drive-a-attempt7-audit-evidence.log`. Drive B remains.)*
  *(2026-12-11 Drive B: injection of both pods evidenced; §12 standing
  accept ratified; attempts 1–3 fail-closed zero-execution (systematic
  order reversal → operator-ratified order amendment to `7d5b4`→`vp6w4`;
  one transient empty_proposal). Attempt 4: step 1 REALLY executed
  (execution_id fe20ed69…, `7d5b4` deleted, replacement `wr2s6` clean);
  post_execution_verification turn errored (gateway 400s + AgentScope
  stream error) → delivered seam failed closed offering re-plan →
  `chain_diverged`; step 2 never dispatched; cleanup ran. Evidence:
  `.workspaces/spec084-live-drive-b-attempt{1..4}.log`,
  `spec084-drive-b-attempt4-audit-evidence.log`. Re-drive pending: fresh
  injection into `wr2s6` + amended [[2]] target + own ratification.)*
  *(2026-12-11 Drive B re-drive: injection into `wr2s6` evidenced; §13
  standing accept ratified (amended order `wr2s6`→`vp6w4`). Attempt 5
  fail-closed `action_order_mismatch`, zero execution (audit-verified):
  model staged `vp6w4` first — opposite of attempts 1–4; "newest-first"
  hypothesis falsified, staging order is unstable across runs. Exact-order
  gate worked as delivered. Evidence: `.workspaces/spec084-*-attempt5*`,
  guidance §13 addendum. Both pods remain faulted; next attempt needs a
  fresh operator-ratified order amendment.)*
  *(2026-12-11 attempt 6: fail-closed `action_order_mismatch` AGAIN, zero
  execution (audit-verified). Discovered the attempt-5 order hint was NEVER
  DELIVERED: it was added to `positive_live_adapter._compose_message`, but the
  Drive-B runner monkeypatches `adapter._compose_message` with its own
  `_naming_message` (no order clause) — so attempts 5 AND 6 both ran unhinted
  and the model staged worst-first `vp6w4` (86 restarts, ~23 h) → `wr2s6`
  (~19, ~178 m) BOTH times. **Corrected finding: the model applies a stable
  WORST-FIRST heuristic on this pair when unhinted; the `[wr2s6, vp6w4]`
  authorization was fighting it.** Operator-ratified fix (guidance §14):
  amend [[2]] order to `vp6w4`→`wr2s6`, relocate+flip the worst-first hint
  into drive_b's `_naming_message` (the message actually sent), flip the
  adapter hint to match. Loader accepts, deny-only cross-rejects. Evidence:
  `.workspaces/spec084-*-attempt6*`, guidance §13 addendum + §14.)*
  *(2026-12-11 attempts 7–8: attempt 7 transient empty_proposal (zero exec,
  retried). **Attempt 8: worst-first amendment WORKED — exact-order gate
  PASSED for the first time on Drive B.** STANDING_VERDICT_APPLIED; step 1
  approved + ONE signed dispatch (execution_id f2112ee3…, confirm_id
  d192eb80…) really deleted `vp6w4`; replacement `ptlvn` Ready 1/1 / 0
  restarts (real recovery); exactly-once held (1 distinct execution_id,
  succeeded); step 2 `wr2s6` never dispatched. Then the delivered SPEC-081/082
  postcheck graded `met=False` → `chain_diverged`; cleanup ran. **Root cause
  (audited verdict evidence, NOT timing):** ptlvn was Ready, but (1) the
  read-only re-diagnosis could not attribute the deletion to the step, (2)
  SPEC-083 masking redacted the replacement-pod recovery values, (3) residual
  faulted `wr2s6` (step 2's target) left the workload degraded → strictness
  rule → met=false. Delivered fail-closed product behavior, reproducible
  (attempt 4 same). **The two-step happy path cannot complete against the
  delivered seam without a product-side change** (recovery settling window
  and/or per-step attribution + masking-robust grading). Operator decision
  point. Evidence: `.workspaces/spec084-*-attempt{7,8}*`,
  `spec084-drive-b-attempt8-postcheck-evidence.log`, guidance §14 addendum.)*
  *(2026-12-11 **G-3 CLOSED — operator decision.** Drive A ([[1]] single-step)
  PASSED end-to-end (attempt 7). Drive B ([[2]] two-step) is ACCEPTED as a
  live fail-closed divergence demonstration: attempt 8 proved every safety
  property with a REAL step-1 mutation — exact-order conformance, distinct-human
  approval, one signed dispatch, exactly-once audit, real operator-verified
  recovery of the replacement, fail-closed halt with step 2 never dispatched,
  cleanup — and the delivered postcheck seam's `met=False` grading is correct
  fail-closed product behavior, not a harness defect. The [[2]] two-step HAPPY
  PATH is blocked by the delivered seam's non-attribution + masking-blinded +
  whole-workload grading; the operator filed this as **SPEC-085** (draft,
  non-blocking, explicitly out of scope for v0.66.0). The controller's
  `chain_diverged` refusal was NOT weakened. Proceed to G-4 cleanup + G-5.)*
  *(2026-12-16 **G-3 RE-DRIVE ADDENDUM — Drive B [[2]] happy path PASSED on
  the real cluster, attempt 1**, under SPEC-085's hardened seam (v0.67.0).
  Operator-ratified gates R-A (staggered worst-first injection, refreshed
  after an ~11 h pause eroded the gap; RS `588999d455`, targets `h9khq` →
  `lss4d`), R-B (exact-target [[2]] authorization + `AGENT_POSTCHECK_SETTLE_SECONDS=30`
  deployed AND mirrored into the drive kernel + guidance §16 standing
  conditional accept), R-C (billable drive). Result: freeform proposal matched
  the ratified order exactly (zero retries); step 1 approved → ONE signed
  dispatch → real recovery → postcheck `met=True` (R-1 receipt attribution +
  R-2 raw evidence + R-3 per-step scoping; R-4 armed at 30 s, initial grade
  already met) → step 2 staged → approved → ONE signed dispatch → recovery →
  plan completed, no `chain_diverged`. Exactly-once audit family per step
  (distinct execution_ids `f6d394f8`/`7b1a2412`, dual-emitter rows, ONE
  step-1 verdict row, zero extra dispatches). Always-restore cleanup verified
  (clean sleep-600 RS `7c4b6585bd` 2/2 Ready 0 restarts; settle knob reverted
  to default-off; forwards terminated). Harness + product source unchanged.
  Binding plan + outcome record:
  `docs/workspace/spec085-drive-b-live-redrive-plan.md` (§12); guidance §16;
  evidence `.workspaces/spec085-*`. Bookkeeping: this addendum (operator
  decision 2026-12-16); a docs-only v0.67.1 verification release remains a
  separate gate. Superseded 2026-12-17: v0.67.1 shipped with the R-4
  settling-stability hardening (`14c88472`) — not docs-only.)*
- [x] G-4 Cleanup verified: workload restored (clean sleep-600 spec /
  RollingUpdate / replicas 2), parks disposed, sessions deleted, forwards
  terminated.
  *(2026-12-11 verified: §7 restore patch applied via `--patch-file`
  (`.workspaces/spec084-restore-patch.json`) — command back to `sh -c 'sleep
  600'`, marker-check + emptyDir volume/volumeMounts removed; rollout
  succeeded; new ReplicaSet `6f6978fcd5`, 2/2 pods Running 1/1 with 0 restarts
  and clean (empty) logs. All six drive port-forwards (identity 18001,
  tool-gateway 18002, audit 18003, skills-hub 18004, execution-runtime 18005,
  postgres 15432) terminated — 0 listening. Every drive attempt's cleanup
  disposed its parks and deleted its session (audit-confirmed).)*
- [x] G-5 Release train: 27-surface lockstep bump, CHANGELOG/release note,
  delivered flips, split commits, annotated tag, offered L3 deep review before
  push, deploy dev-k8s, post-deploy verification.
  *(Closed 2026-12-12: root `make verify` rerun green end-to-end
  (`MAKE_VERIFY_EXIT=0`, SPEC-063 campaign 797 passed; run 1's campaign
  failure proven environmental — the evidence recorded
  `host_suspension.suspended=true`, ~67 min host sleep mid-campaign killed the
  disposable Postgres — and run 2's portal-leg exit was the documented vitest
  scheduler-drain race with all 622 passing, fixed by raising
  `DRAIN_ITERATIONS` 10 → 16 per the file's raise-in-place guidance,
  test-harness only). 27-surface bump to 0.66.0 validated
  (`make validate-version`, eight `uv lock --check`, frozen imports all
  0.66.0); CHANGELOG 0.66.0 section, release note + index entry, and the
  spec/index/roadmap `delivered` flips landed; SPEC-085 indexed as `draft`.
  Commits `ba64bc14`/`17ef3ced`/`2f08a7a6`/`f0249dde` + annotated tag
  `v0.66.0`; offered L3 deep review clean (0 findings) before push;
  `ca0a7785..f0249dde main` + tag pushed; build `0.66.0-dev-k8s-f0249dde`
  (clean); deploy exit 0; post-deploy verification green — all products +
  web-ui on the new tag, pods Ready 0 restarts, portal HTTP 200 fresh asset,
  gateway `/metrics` 200 / auth-gated route 401, port-forwards torn down.)*