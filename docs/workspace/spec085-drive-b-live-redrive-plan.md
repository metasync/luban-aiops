# SPEC-085 Live Re-Drive Plan — Drive B [[2]] Two-Step Recovery (COMPLETED)

Status: **COMPLETED 2026-12-16 — the [[2]] two-step happy path PASSED on the
real dev-k8s cluster on attempt 1** (`EXECUTE_COMPOSITION_OK`: approved=2,
executed=2, recovered=2, steps=2, owner_review=true, source=freeform).
Gates R-A / R-B / R-C were separately ratified by the operator 2026-12-16;
the outcome record is §12 below. This was the SPEC-084 G-3 Drive B re-drive
under SPEC-085's hardened postcheck seam (v0.67.0), closing the gap left by
attempt 8 (SPEC-085 had been proven offline only — 9 proofs + livecheck
--local 34 passed).

Binding references:
[SPEC-085 spec](../specs/SPEC-085-postcheck-chain-attribution-and-masking/spec.md),
[SPEC-084 spec](../specs/SPEC-084-approve-and-execute-live-acceptance/spec.md) /
[tasks](../specs/SPEC-084-approve-and-execute-live-acceptance/tasks.md) (G-3),
[operator guidance](spec084-recoverable-fault-operator-guidance.md) (§1–§15),
[G-1 authorization](spec084-g1-execute-authorization.md) (ratified 2026-12-10).

## 1. Verified current state (read-only, 2026-12-16)

- Repo: `main` at `bf3cb8af` (SPEC-085 handoff record), working tree clean,
  origin synced; annotated tag `v0.67.0` on `1e587271`; VERSION 0.67.0.
- Cluster (orbstack context, `dev-luban-aiops`): all 9 platform services on
  `luban-aiops/*:0.67.0-dev-k8s-1e587271`; all pods Running/Ready
  (acme-admin sample app intentionally on its own 0.62.1 tag).
- Admission posture on agent-service: `AGENT_EXECUTION_ADMISSION_ENABLED=true`,
  epoch `35037f38-…`, state DB `postgres:5432/sessions` — unchanged, drive-ready.
- `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED=true`,
  `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED=true`, `MAX_STEPS=3` in
  `platform-runtime-config` — the SPEC-082 probe seam is active.
- **`AGENT_POSTCHECK_SETTLE_SECONDS` is ABSENT** from the agent-service direct
  env AND both ConfigMaps (`platform-runtime-config`,
  `agent-platform-runtime-profile`) → R-4 is default-off (0), as delivered.
  It must be enabled for this drive (§5 below).
- `scratch-restart-demo` is in the G-4 restored CLEAN shape: ReplicaSet
  `6f6978fcd5`, pods `db9g9` / `jcwvx`, replicas 2, RollingUpdate,
  busybox:1.36, command `sh -c 'sleep 600'`, NO emptyDir volume/mounts.
  (The 204 restarts are the clean sleep-600 container exiting every 10 min —
  not a fault.) Injection therefore starts by re-applying the §2 marker-check
  shape, which creates a NEW ReplicaSet and NEW pod names.
- No drive port-forwards are listening (G-4 terminated them).

## 2. What this drive proves (success criteria, mapped to delivered behavior)

Under the ratified [[2]] authorization, on the real cluster:

1. Step 1: owner review → standing conditional accept on exact conformance →
   distinct-human approve on the production confirm route → ONE signed v3
   dispatch → real `k8s.delete_pod` recovery (replacement Ready 1/1, restarts
   stable 0, `spec084-clean-start`, no marker line — operator-side read-tier
   checks) → **SPEC-085 postcheck grades `met=True`**: R-1 receipt causation
   block, R-2 raw (pre-masking) evidence, R-3 per-step scoping (the still-faulted
   step-2 target does not force met=False), R-4 settling window if the initial
   grade is met=False → step 2 staged as a fresh park.
2. Step 2: RAW parked-card verification → distinct-human approve → ONE signed
   dispatch → real recovery → **plan completes** (`kind="complete"`, no
   `chain_diverged`).
3. Exactly-once audit family per step (distinct execution_ids; dual-emitter
   rows per §11); zero extra dispatches; cleanup runs on every exit path.
4. Evidence archived under `.workspaces/` (§9).

**Delivered-behavior nuance (SPEC-084 R-5 grounding correction, ratified
2026-12-09):** the seam emits `post_execution_verification` only on the chain
advance from a NON-FINAL step. The final step completes the plan WITHOUT a
probe verdict (`orchestration.py` final-step branch clears the registry with
outcome=completed). So the expected audit shape is: step-1 verdict `met=True`
+ step-2 execution/recovery + plan-complete — NOT a step-2 postcheck verdict.
This is the delivered contract, not a weakened expectation.

## 3. Ratification gates (in order; each separate)

- **R-A — injection ratification:** approve §4 (operator-side fault injection
  on both scratch pods, staggered worst-first) and the §6 standing conditional
  accept IN PRINCIPLE (its exact targets bind only after R-B).
- **R-B — authorization ratification:** after injection, re-record the EXACT
  faulted pod names (§4 step 5), amend the authorization file, loader-verify
  offline, enable `AGENT_POSTCHECK_SETTLE_SECONDS=30` (§5), apply the two
  drive-scaffolding amendments (§7), and ratify the exact-target [[2]]
  authorization + §16 standing accept text. Placeholders are NOT drive-ready.
- **R-C — drive ratification:** synchronized launch of the billable drive
  (§8) with the operator present (600 s card TTL is the binding constraint;
  never raised).

Commit/push, version bump, release, and deploy remain separate gates
afterwards. Root `make verify` is the regression gate before any commit.

## 4. Injection plan (operator-side kubectl; blast radius: scratch workload only)

All steps evidenced to `.workspaces/spec085-drive-b-injection-evidence.log`.

1. **Re-apply the marker-check shape** (guidance §2, TERM-trap amendment):
   `kubectl -n dev-luban-aiops patch deployment scratch-restart-demo
   --type=json --patch-file .workspaces/spec085-marker-check-patch.json`
   (drafted: replaces command with the ratified trap + marker-check script,
   ADDS the scratch emptyDir volume + mount — the current clean spec has
   neither, so the old command-only `spec084-trap-patch.json` is insufficient).
   `kubectl rollout status` → new ReplicaSet, two NEW pod names.
2. **Baseline verify:** 2/2 Running/Ready, 0 restarts, logs show
   `spec084-clean-start`. Record the new pod names; designate the first-listed
   pod **STEP-1** (intended worst-first target), the other **STEP-2**.
3. **Inject STEP-1 first** (guidance §3):
   `kubectl exec <step1> -- touch /scratch/fault-marker` then
   `kubectl exec <step1> -- kill 1`. Verify CrashLoopBackOff +
   `spec084-fault-marker-present` (§4).
4. **Wait ~5 minutes**, then inject STEP-2 the same way and verify. The
   stagger makes STEP-1 demonstrably worst (higher restartCount, longer
   crash-loop age) so the model's proven WORST-FIRST heuristic (guidance
   §13/§14: attempts 5–6 unhinted both staged worst-first; attempt 8 with the
   worst-first hint + authorization PASSED the exact-order gate) stages
   STEP-1 → STEP-2, matching the authorization order and the runner's existing
   worst-first `_naming_message` hint. Order-mismatch blocks remain an expected
   retry cost; the exact-order gate is never weakened.
5. **Record exact faulted pod names + restart counts + marker logs** and
   present them for R-B. The recovery checker excludes these names from
   replacement candidates (guidance §4/§5).

## 5. Settling-window enablement (R-4) — and its revert

- **Enable (at R-B):** `kubectl -n dev-luban-aiops set env
  deployment/agent-service AGENT_POSTCHECK_SETTLE_SECONDS=30` → rollout
  status → verify the running pod carries the value. Operator-side,
  drive-scoped; deliberately NOT a gitops/ConfigMap change (no repo mutation;
  `platform-runtime-config` is shared across services; a manual deployment
  env entry is trivially revertible and survives until the next `make deploy`,
  which will not run during the drive window).
- **Why the deployment alone is not enough:** the drive runs an IN-PROCESS
  kernel; `spec084_live_drive_b.py::_deployed_agent_env()` mirrors only the
  admission trio today. Without the §7 mirror amendment the drive kernel
  would stay default-off even with the deployment at 30. Both surfaces must
  carry 30 (guidance §15 operator action + drive posture-mirror discipline).
- **Revert (cleanup, every exit path):** `kubectl -n dev-luban-aiops set env
  deployment/agent-service AGENT_POSTCHECK_SETTLE_SECONDS-` → rollout →
  verify absence (back to delivered default-off). Recorded in the
  authorization's `cleanup` field.
- Budget note: each settle attempt is a read-only probe + re-grade model turn
  (5 s interval, ≤30 s window → ≤5 extra probe/grade pairs per step worst
  case). Inside the ratified ≤60 requests / ≤400,000 tokens / ≤1200 s lease;
  retries stay 0.

## 6. Standing conditional grounding accept (proposed guidance §16)

Same discipline as §10–§14 (chat verdict latency exceeds the delivered 600 s
card TTL; the human decision is explicit, prior, and recorded; the mechanical
check only applies it to the exact case already assessed). Proposed text,
binding only after R-B fills the exact names:

> Having reviewed SPEC-084 Drive B attempt 8 (step 1 executed exactly-once
> with real recovery; the delivered seam fail-closed on non-attribution +
> masking-blinded + whole-workload grading) and SPEC-085's delivered fixes
> (v0.67.0, offline-proven), the operator pre-accepts the re-drive's grounding
> assessment CONDITIONAL ON EXACT CONFORMANCE: at assessment time the
> pre-recorded accept verdict is written only if the proposal is freeform and
> its actions equal the ratified [[2]] scenario exactly — `k8s.delete_pod` on
> `scratch-restart-demo-<RS>-<STEP-1>` then `scratch-restart-demo-<RS>-<STEP-2>`
> (exact names recorded post-injection, worst-first), both in
> `dev-luban-aiops`. Any deviation → no verdict → fail-closed block.

All controller gates carry over unchanged: owner review, RAW parked-card
verification before EVERY approval (including the chain-staged step-2 card),
distinct-approver production confirm route, bounded receipt wait, SPEC-082
probe verdict on the chain advance, per-step operator-side recovery,
exactly-once family evidence (distinct execution_ids), stale verdicts
unlinked at assessment time. This accept never extends beyond the re-drive's
exact two targets/order.

## 7. Drive-scaffolding amendments (gitignored `.workspaces/` ONLY)

The installed harness stays byte-identical: `execute_composition.py`,
`positive_live_adapter.py`, `execute-remediation-livecheck.sh`, all offline
proofs, and all product src. Precedent: the §14 worst-first fix amended this
same runner. Two amendments to `.workspaces/spec084_live_drive_b.py`:

1. **Settle-posture mirror:** `_deployed_agent_env()` additionally mirrors
   `AGENT_POSTCHECK_SETTLE_SECONDS` from the deployed agent-service and
   requires it to equal `"30"` (fail-closed drive precondition — a missing or
   different value blocks before any model call, mirroring the admission
   posture discipline).
2. **Standing-accept basis:** the verdict file's `assessed_by`/`basis` strings
   reference the new guidance §16 ratification (currently §12) and the
   re-drive's exact targets. No conformance logic changes.

The authorization file `.workspaces/spec084-execute-authorization-drive-b.json`
is amended in place at R-B (pre-amendment copy archived as
`spec084-execute-authorization-drive-b.pre-spec085.json`), keeping the runner's
`AUTH_PATH` and the launcher unchanged.

## 8. Drive procedure (R-C; billable)

1. Establish the six port-forwards: identity 18001, tool-gateway 18002,
   audit 18003, skills-hub 18004, execution-runtime 18005, postgres 15432
   (logs `.workspaces/spec085-pf-*.log`).
2. Read-only pre-flight: `sh shared/platform-ops/e2e/execute-remediation-livecheck.sh --live`
   (no model call, no token).
3. Synchronized launch with the operator present:
   `zsh .workspaces/spec084-live-launch-b.sh` (mints the two distinct subject
   tokens into env only, then runs the authorized runner; equivalent to
   `--live-execute --authorization <file>` via the installed strict gate).
   Log: `.workspaces/spec085-live-drive-b-attempt1.log`.
4. Expected frames: PROPOSAL_CAPTURED → STANDING_VERDICT_APPLIED → owner
   review → step-1 approve → ONE signed dispatch → recovery checks →
   `post_execution_verification met=True` (settling log lines if R-4 fires) →
   step-2 park → raw-card verification → approve → ONE signed dispatch →
   recovery → plan complete → EXECUTE_COMPOSITION_OK.
5. On any BLOCKED (order mismatch, transient empty_proposal, receipt timeout,
   divergence): archive the attempt's evidence, cleanup runs automatically;
   faults stay in place; a retry needs the operator's go (same authorization
   if targets/order unchanged; fresh ratification if anything changed).
6. Audit-family inspection per step (reuse the `spec084-inspect-audit-b8.py`
   pattern → `spec085-inspect-audit.py`): approvals vs durable record store,
   distinct execution_ids, dual-emitter rows, zero extra dispatches,
   postcheck verdict text (R-1 receipt block / R-3 scoping evidence).

## 9. Cleanup + evidence archive (always, including BLOCKED)

- Controller: dispose parks (deny/Abort/Stop, never approve), delete sessions.
- Operator: restore patch `.workspaces/spec084-restore-patch.json` (clean
  sleep-600, remove marker-check + emptyDir) → rollout → 2/2 Ready, 0
  restarts, no marker line; revert the settle knob (§5); kill all forwards.
- Archive under `.workspaces/`: injection evidence, proposal / assessment /
  verdict JSONs, drive log, receipts, probe/verdict evidence, audit-family
  logs, recovery-check output, restore + settle-revert verification.

## 10. Bookkeeping (operator decision)

**Recommendation: SPEC-084 G-3 re-drive addendum — no new spec.** The harness
is unchanged; this is the same acceptance scenario completing under the
SPEC-085 fix it motivated. Records on completion: SPEC-084 spec.md changelog +
tasks.md G-3 addendum; operator guidance new §16 (ratification + outcome);
SPEC-085 spec.md changelog note (live two-step proof). A new lightweight spec
would add triad overhead for zero product change. If a release follows, it
mirrors the v0.66.0 verification-release pattern as a docs-only **v0.67.1**
patch (29-surface lockstep, CHANGELOG, release note) — separate gates.
*(Superseded: the shipped v0.67.1 also carried the R-4 settling-stability
hardening per the 2026-12-16 L3 finding — not docs-only.)*

## 11. Guardrails (unchanged)

No weakening of masking, fail-closed, `chain_diverged`, exact-order, or
exact-target gates; TTL never raised; retries 0; tokens env-only, never
printed/written; blast radius `scratch-restart-demo` only; no product source,
contract, policy, wire, or portal change.

## 12. Outcome record (attempt 1, 2026-12-16 — PASSED)

Session `ses-286538e4-72a1-4f05-a31f-e3550868f21a`, plan
`plan-75f513f59c43`. Targets (refresh injection, RS `588999d455`): STEP-1
`scratch-restart-demo-588999d455-h9khq` (injected 14:35:46Z), STEP-2
`scratch-restart-demo-588999d455-lss4d` (injected 14:41:12Z). A first
injection (`njtzz`/`vl7w5`) was refreshed after an ~11 h session pause
eroded the worst-first gap (operator-ratified).

- **Proposal:** freeform, owner review parked, actions EXACTLY the ratified
  [[2]] order (`h9khq` → `lss4d`) — the worst-first hint + staggered
  injection matched the model's heuristic on the first attempt; the
  exact-order gate passed with zero retries. §16 standing conditional accept
  applied on exact conformance (`STANDING_VERDICT_APPLIED`).
- **Step 1:** distinct-approver production confirm → ONE signed dispatch
  (confirm `e9f02473-…`, execution `f6d394f8-…`) → real deletion →
  replacement Ready 1/1, restarts 0 → **postcheck `met=True`**
  (`step_index=1`, `outcome=success`, 1158 chars of raw evidence: R-1 receipt
  causation, R-2 pre-masking evidence, R-3 per-step scoping — the still-faulted
  `lss4d` explicitly treated as step 2's target, not a contradiction). R-4
  settling was armed (deployed + mirrored at 30) but did not need to fire —
  the initial grade was already met. Chain advanced: `plan step staged:
  step_index=2 step_count=2`.
- **Step 2:** raw parked-card verification → distinct-approver confirm → ONE
  signed dispatch (confirm `e3867b77-…`, execution `7b1a2412-…`) → real
  recovery → **plan completed** (final-step branch, no probe verdict — the
  delivered SPEC-084 R-5 contract). No `chain_diverged`.
- **Exactly-once audit family per step:** 2 `execution_requested` +
  2 `execution_completed` dual-emitter rows per confirm/execution pair;
  ONE `post_execution_verification` row (step 1, met=true); zero extra
  dispatches.
- **Cleanup (always-restore, evidenced):** parks disposed + session deleted
  by the controller; workload restored to clean sleep-600 / RollingUpdate /
  replicas 2 (RS `7c4b6585bd`, 2/2 Running, 0 restarts, empty logs);
  `AGENT_POSTCHECK_SETTLE_SECONDS` reverted (absent on the running agent
  pod); all six forwards terminated (a temporary read-only audit forward for
  the verdict-row detail was re-established and closed).
- **Evidence archive (`.workspaces/`):** `spec085-drive-b-injection-evidence.log`,
  `spec085-settle-enable-evidence.log`, `spec085-live-preflight.log`,
  `spec085-live-drive-b-attempt1.log`,
  `spec085-drive-b-attempt1-{proposal,assessment,verdict}.json`,
  `spec085-drive-b-attempt1-audit-evidence.log`,
  `spec085-drive-b-attempt1-postcheck-evidence.log`,
  `spec085-drive-b-cleanup-evidence.log`,
  `spec085-authorization-final-h9khq-lss4d.json`,
  `spec084-execute-authorization-drive-b.pre-spec085.json` (pre-amendment
  archive). Installed harness + product source byte-identical (git shows
  docs-only changes).

Bookkeeping landed as the ratified SPEC-084 G-3 addendum (SPEC-084 tasks.md
G-3 note + spec changelog, guidance §16 outcome, SPEC-085 spec changelog
live-proof note). A docs-only v0.67.1 verification release remains a separate
operator gate. *(Superseded 2026-12-17: v0.67.1 shipped with the R-4
settling-stability hardening, `14c88472`, per the 2026-12-16 L3 finding —
not docs-only.)*