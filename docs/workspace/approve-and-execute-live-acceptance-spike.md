# Spike: Approve-and-Execute Live Acceptance (Recoverable Fault)

> **Promotion follow-up, 2026-12-09:** the operator ratified all five open
> questions **as recommended** and directed promotion to
> [SPEC-084: Approve-and-Execute Live Acceptance](../specs/SPEC-084-approve-and-execute-live-acceptance/spec.md)
> (`draft`, target v0.66.0 proposed at OQ-1). Spec approval, implementation,
> paid/live calls, commit/push, version bump, release, and deployment remain
> separate gates. The design record below is preserved as ratified at
> promotion time.
>
> **Approval + implementation follow-up, 2026-12-09:** the operator approved
> SPEC-084 with all five spec-level Open Questions ratified exactly as
> recommended (target **v0.66.0** pinned), and ratified the R-5 grounding
> correction (probe verdict captured only where the delivered seam emits it).
> Implementation T-0..T-8 is complete and offline-proven (execute loader +
> controller + posture + approve leg + recovery/verdict capture + operator
> guidance + two-leg livecheck; the deny-only surface stays byte-identical).
> **T-9/T-10 closed 2026-12-10:** root `make verify` green end-to-end (incl.
> the 797-case SPEC-063 crash campaign; two test-harness-only flake fixes, no
> offline guard weakened) and the living docs reconciled (spec `in-progress`).
> The execute live authorization (G-1) was **ratified as drafted
> 2026-12-10** ([G-1 memo](spec084-g1-execute-authorization.md); two-drive
> procedure, per-drive ceilings, exact pod names recorded post-injection and
> operator-confirmed before each drive). The live drives, commit/push,
> release, and deployment remain separate gates. The
> [operator guidance](spec084-recoverable-fault-operator-guidance.md) §6
> records the drive-sequencing consequence of real execution (scenario 1's
> replacement rename), ratified as the two-drive procedure 2026-12-10.

Status: **approved by the operator 2026-12-09** (all five open questions as
recommended); promoted to SPEC-084, which was itself **approved 2026-12-09**
(all five spec-level Open Questions as recommended; target v0.66.0 pinned).
No live call, mutation, release, or deployment is authorized by this memo.

Evidence baseline: repository `ca0a7785` (v0.65.0 + SPEC-083 handoff close).
All statements below about delivered behavior were verified against source at
that baseline; the design sections are proposals, not measurements.

## Conclusion

Every live acceptance in the remediation arc — SPEC-077, SPEC-081, SPEC-082,
SPEC-083 — was **deny-only, zero dispatch**. The positive execution chain has
never been exercised end-to-end on the real cluster:

> compose → owner review → park → **distinct-human approve → signed dispatch →
> execution → postcondition probe → step-chain advance → recovery verified**

Recommend a **gated approve-and-execute live acceptance** against a **genuinely
recoverable** fault, as the last unproven leg of the diagnose→act loop. It is
also the evidence prerequisite for any later freeform default-on decision
(the SPEC-071 R-3 measurement pattern): the 6/6-vs-0/6 composition comparison
proved proposal quality, not recovery.

## What is already delivered (verified at baseline)

| Seam | Verified fact | Implication for this spike |
| --- | --- | --- |
| Mutation catalog | The gateway's only k8s mutation is `k8s.delete_pod` (`k8s.get_pod` / `list_pods` / `get_pod_logs` / `get_events` are read-tier). | The recoverable fault MUST be fixable by pod deletion alone; no rollout/scale/patch tool exists to compose with. |
| Approve surface | `POST /api/v2/chat/confirm` (`routes.py:824`) resumes a parked confirmation with the decider's bearer; the chain leg re-diagnoses and confirms step k's postcondition before staging step k+1 (`routes.py:969`). | The execute leg rides the existing production resume path — no new mutation machinery. |
| Execution | `execution-runtime` is deployed 1/1 in dev-k8s; signed at-most-one-dispatch handoff is the delivered SPEC-063 path. | A real dispatch is possible on the dev cluster; the worker verifies requester + approver bearers against signed identities. |
| Postcondition verification | SPEC-082 (v0.64.0): `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED`, code default off / dev-k8s on; bounded read-only probe grades the executed step's declared postcondition. | Recovery can be graded by the delivered probe, not only by the drive's own assertions. |
| Deny-only controller | `positive_composition.run_positive` hard-requires `execution_requested == 0`, `execution_completed == 0`, `approvals == 0`; its authorization schema has no mode field. | The execute acceptance needs a NEW controller mode and a NEW authorization class — the deny-only controller must remain byte-identical and never accept an execute authorization. |
| Live transport | `positive_live_adapter.py` carries the persistent-portal TestClient transport, token-provider refresh, raw-parked-payload verification, and the cumulative provider-boundary lease. | Reusable as-is for the execute leg; only the decision call and the post-decision evidence assertions are new. |
| Field-aware masking | SPEC-083's `structured_redactor` keeps allow-listed execution arguments raw in the composition output; every display/durable surface masks independently. | The execute leg's plan targets survive the digest guard; the approver's displayed card may still mask pod names (accepted false positive) — the human assessment reads the raw payload evidence, as in drive r8. |

## Why the SPEC-083 rehearsal fault cannot prove recovery

The injected fault was a **spec-level** failing command (`echo …; exit 1`).
Pod deletion recreates the same failing spec — the drive r8 assessment records
this explicitly: the replacement re-enters CrashLoopBackOff. That was correct
for a deny-only rehearsal (it proved grounding/park/deny), but it makes
`delete_pod` structurally incapable of recovery. An execute acceptance on that
fault would "succeed" mechanically while proving nothing about recovery — or
worse, teach that a green execution receipt equals a fixed workload.

## Proposed recoverable fault: emptyDir fault-marker

Design the fault so the **mutation itself is the fix**, deterministically:

- Workload: the existing `scratch-restart-demo` (busybox, dev-luban-aiops),
  command restored to a marker-check shape, e.g.
  `sh -c 'if [ -f /scratch/fault-marker ]; then echo spec084-fault-marker-present; exit 1; fi; echo spec084-clean-start; sleep 600'`,
  with an `emptyDir` volume mounted at `/scratch`.
- **Fault injection (operator-side, kubectl, outside the platform):**
  `kubectl exec <pod> -- touch /scratch/fault-marker`, then kill PID 1.
  The container restarts, finds the marker on the pod's emptyDir, and
  crash-loops with a deterministic log line.
- **Recovery mechanism:** `k8s.delete_pod` → the replacement pod gets a
  **fresh emptyDir** → no marker → clean start → Running/Ready, restarts
  stable at 0. The fix is real, deterministic, and bounded to the pod.
- **Diagnosis evidence:** CrashLoopBackOff + the marker log line + restart
  counts. The grounding story is honest: the fault lives in pod-ephemeral
  state, so recreation clears it. (Open question 2 below covers the risk that
  the model instead refuses or proposes nothing because it cannot verify the
  emptyDir semantics from read-tier evidence.)
- **Postcondition:** replacement Ready=true with stable zero restarts and no
  fault-marker log — separable from mere "pod exists", exactly the
  action-effect-vs-recovery distinction SPEC-083's prompt enforces.
- **Cleanup (always):** restore the clean sleep-600 spec / RollingUpdate /
  replicas 2, dispose any remaining parks, delete derived sessions — the same
  always-runs cleanup posture as the SPEC-083 authorization.

Rejected alternatives:
- **Spec-level command fault** (SPEC-083's): unrecoverable by `delete_pod` —
  the whole point of this spike is to close that gap.
- **Transient external dependency fault** (e.g. a backing service briefly
  down): recovery is timing-dependent, not deterministic; a flaky acceptance
  teaches nothing and burns budget on retries (retries stay 0).
- **Adding a new mutation tool** (rollout restart / patch): widens the mutation
  surface for a verification exercise — out of scope; the acceptance must prove
  the delivered catalog, not extend it.

## Proposed acceptance shape

Two scenarios, mirroring the ratified SPEC-083 structure:

1. **Single-step execute:** one faulted pod → compose (freeform) → park →
   human grounding assessment → **distinct approver approves** → signed
   dispatch → execution receipt → SPEC-082 postcondition probe grades the
   declared postcondition → drive asserts real recovery (replacement Ready,
   zero restarts, clean log) and the full audit family: exactly 1 approval,
   1 `execution_requested`, 1 `execution_completed`, 0 extra dispatches.
2. **Two-step chain execute:** two faulted pods (2 replicas) → advisory owner
   review → step 1 approve/execute/postcheck → **chain advance** (re-diagnosis
   + step-2 staging through the delivered SPEC-081 seam) → step 2
   approve/execute/postcheck → both pods recovered; per-step cards and
   approvals remain individually gated (ADR-0011 ceiling unchanged).

Fail-closed posture (unchanged from the deny-only controller):
- Exact authorized targets/order only; any mismatch blocks before approval.
- The grounding assessment stays a separate human decision — no keyword
  matcher or schema is presented as semantic proof.
- Execution failure, probe refusal, or chain divergence is a recorded BLOCKED
  outcome with evidence, never a retry or a substituted mutation; cleanup
  still runs.
- The requester never approves (stager/approver disjointness, SPEC-074/078).

## New machinery required (candidate scope)

1. **Execute-mode controller** — a sibling of `run_positive` (new function or
   a new module; the deny-only controller stays byte-identical). Its
   authorization schema adds an explicit `mode: "execute"` field that the
   deny-only loader REJECTS (unknown-field discipline already exists), plus
   the same environment/provider/model/budgets/scenarios/cleanup/token fields.
2. **Adapter approve leg** — `approve(session, confirm_id)` calling the
   production `POST /api/v2/chat/confirm` with the approver token, then
   bounded waiting for the execution receipt and the postcheck/chain frames;
   `family_evidence` extended to assert the execute counts (exactly-one, not
   zero).
3. **Recovery assertions** — read-tier cluster checks (via the gateway's read
   tools or operator-side kubectl, decided at spec time) that the replacement
   is Ready with stable zero restarts; the SPEC-082 probe result is captured
   as independent evidence, not replaced by the drive's own check.
4. **Gated livecheck entry** — the established two-leg pattern: a mocked-I/O
   pytest leg collected by `make verify` (proves the controller logic, the
   authorization rejection cross-checks, and the exactly-once evidence
   assertions offline), plus an explicit operator `--live` drive leg under a
   separately ratified authorization. No env bypass, no `--force`.

## Open questions for ratification

1. **Promotion shape.** New spec (SPEC-084 candidate: "approve-and-execute
   live acceptance") vs. an extension of the livecheck family without a spec.
   Recommendation: **new spec** — this introduces a new authorization class
   (execute) and a new controller mode; that is a trust-boundary change, not
   just a test harness, and deserves the spec's open-question ratification.
2. **Fault design.** Ratify the emptyDir fault-marker design, including the
   grounding risk: the model may refuse to propose because read-tier evidence
   cannot fully verify emptyDir semantics. A refusal is a legitimate fail-closed
   outcome to RECORD, but if it reproduces, the fallback is a drive-only
   naming/grounding aid (the SPEC-083 `_naming_message` precedent) — never a
   weakened grounding gate.
3. **Budget.** Execute adds postcheck + re-diagnosis + chain turns on top of
   the deny-only shape. Proposed ceiling: same provider/model as the ratified
   SPEC-083 authorization (deepseek-v4-flash), **≤60 requests / ≤400,000
   tokens / ≤1200 s, retries 0**, enforced by the same cumulative lease.
4. **Execution authority.** This is the FIRST real mutation dispatched through
   the platform on dev-k8s. The authorization must explicitly ratify execution
   (not just staging), name the exact pod targets, and confirm the dev-k8s
   policy/worker posture allows the approver role to approve `k8s.delete_pod`
   (pre-flight check, non-billable, before any model call).
5. **Freeform default-on linkage.** Keep `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED`
   default-off in production regardless of this acceptance's outcome; a
   default-on decision remains a separate measurement-gated operator decision
   (this acceptance supplies evidence, not the decision).

## Safety and blast radius

- Target bounded to `scratch-restart-demo` in `dev-luban-aiops` only; exact
  pod names in the authorization; no other workload is readable-as-target.
- Every mutation still passes the delivered gates: policy evaluation, card,
  distinct-human approval, signed envelope, at-most-one dispatch. This spike
  widens NO authority — it exercises the existing ceiling with a real approve.
- Tokens via env only, never printed or written; requester/approver distinct;
  cleanup always runs, including on BLOCKED outcomes.
- The deny-only acceptance artifacts (SPEC-077/081/082/083) remain valid and
  unchanged; this is additive evidence, not a re-litigation.

## What this memo does NOT authorize

No implementation, no cluster mutation, no fault injection, no paid call, no
spec promotion, no version bump, no commit/push/deploy. Each remains a separate
operator gate, in the established order: ratify open questions → spec draft →
approve spec (pins target version) → implement + offline proofs → ratify live
authorization → live drive → records → release train.