# Approve-and-Execute Live Acceptance (v0.66.0)

Date: 2026-12-11

A verification release delivering **SPEC-084 approve-and-execute live
acceptance (recoverable fault)** — the harness-only spec that closed the last
unproven leg of the diagnose→act loop. Every prior live acceptance
(SPEC-077/081/082/083) was **deny-only with zero dispatch**; this release ran
the real thing on dev-k8s: distinct-human approval → signed at-most-one
dispatch → real `k8s.delete_pod` execution → receipt → operator-side verified
recovery → exactly-once audit-family evidence → fail-closed cleanup. There is
**no product source, contract, policy, wire, portal, or ADR change** in this
release; the mutation path shipped in v0.60.0–v0.65.0 is what was proven. The
release also files **SPEC-085** (draft, non-blocking), the substantive product
finding Drive B surfaced in the delivered postcheck seam.

## What changed

- **Execute-mode acceptance controller**
  (`shared/platform-ops/e2e/execute_composition.py`): strict authorization
  loader (`mode: "execute"`,
  provider budget, retries pinned to 0, exact scenario shapes `[[1]]` /
  `[[2]]` / `[[1],[2]]`), non-billable execution-posture preflight (six
  fields), per-scenario compose → exact-order gate → grounding review →
  (two-step) owner advisory review → per-step raw-card verification →
  distinct-human approve on the production `POST /api/v2/chat/confirm` →
  bounded receipt wait → per-step operator-side recovery evidence →
  probe-verdict capture → exactly-once family evidence → always-runs
  dispose-only cleanup. The byte-identical deny-only loader cross-rejects
  execute authorizations (`authorization_invalid`) and vice versa.
- **Adapter approve leg + evidence** (`positive_live_adapter.py`, additive):
  approve/deny on the production confirm route, receipt polling, independent
  read-tier recovery checks (never the receipt or a model-mediated read),
  and `execute_family_evidence` counting **distinct execution_ids** across
  the derived-session family (see the dedup fix below).
- **Gated two-leg livecheck** (`execute-remediation-livecheck.sh`): the
  mocked leg (32 offline proofs) runs inside `make verify`; `--live` is a
  read-only pre-flight; `--live-execute` is billable and mutates only under
  a separately ratified execute authorization file, never by default.
- **Recoverable fault procedure** (operator guidance §1–§14): an emptyDir
  fault-marker on `scratch-restart-demo` — pod-ephemeral state the admitted
  `k8s.delete_pod` genuinely clears — with operator-side injection/restore,
  evidenced crash-loops, and a restore patch returning the workload to the
  clean `sleep 600` spec, RollingUpdate strategy, replicas 2.

## Live acceptance (delivery gate)

Ratified separately from this release (G-1 authorization memo; guidance §6
two-drive sequencing because a real execution renames scenario 1's
replacement):

- **Drive A ([[1]] one-step) — PASSED 2026-12-11, attempt 7.** Standing
  conditional accept applied on exact conformance; the distinct approver
  approved on the production confirm route; ONE signed v3 dispatch
  (`execution_id 09ad7ee0-8873-4821-9460-d87fe71ab566`, handoff 200)
  executed `k8s.delete_pod` on the faulted pod; the replacement came up
  Ready 1/1, 0 restarts, clean start; exactly-once family evidence green
  (1 approval, 1 distinct dispatch, 0 extra, 0 pending); cleanup ran.
  `EXECUTE_COMPOSITION_OK: approved/executed/recovered = 1`.
- **Drive B ([[2]] two-step) — CLOSED by operator decision, attempt 8.**
  Eight attempts under three ratified amendments (order §12–§13, worst-first
  §14). Attempt 8 matched the exact authorized order, really executed step 1
  exactly-once (`execution_id f2112ee3…`; replacement `ptlvn` Ready, 0
  restarts), then the delivered SPEC-081/082 post-execution verification
  graded `met=False` and the controller blocked `chain_diverged` — step 2
  was **never dispatched**. Root cause (from the audited verdict): the
  read-only re-diagnosis could not attribute the deletion to its own step,
  field-aware masking redacted the recovery evidence, and the still-faulted
  step-2 target read as an uncleared fault. This is correct delivered
  fail-closed behavior, reproduced on attempts 4 and 8; the operator
  accepted it as a live fail-closed divergence demonstration and filed the
  two-step happy-path grading gap as **SPEC-085** (draft, explicitly out of
  v0.66.0 scope). The controller's `chain_diverged` refusal was **not**
  weakened.
- **G-4 cleanup closed:** workload restored 2/2 Ready on the clean spec,
  all port-forwards terminated, sessions/parks disposed by the drives.

## One harness defect, found live and fixed under ratification

Drive A attempt 5 blocked `execution_count_mismatch` on a fully correct
execution: the platform emits **two audit rows per execution event by
design** — the SPEC-037 kernel trail plus the SPEC-063 worker ledger mirror
(`state=dispatch_claimed` / `result_recorded`) sharing one `execution_id` —
and the adapter counted raw rows. The offline scripted double only modeled
the kernel emitter, so the defect was invisible offline. Ratified amendment:
`execute_family_evidence` counts distinct execution_ids (fail-closed sentinel
on a missing id), the offline double faithfully emits the worker-mirror rows,
and a new regression flips the mirror's outcome and expects the mismatch
block. Exactly-once semantics are unchanged — one **dispatch** per step —
and a conflicting mirror still fails closed.

## Test-harness maintenance

Two `make verify` flakes under acceptance load, test-harness only (no
offline guard weakened, no product runtime change): the portal vitest
scheduler-drain ceiling rises 6 → 16 in one committed step (the historical
progression was 6 → 10 → 16 following its documented raise-in-place guidance
— all 622 portal tests passed each time while a commit chain outlived the
ceiling under heavy concurrent load, first an AuthorizationCard-adjacent
chain during implementation, then a GraduateAsSkillButton-adjacent one on the
battery-powered release-train rerun; the intermediate 10 was superseded
before commit), and the telemetry/observability
tests now shut down global OTel providers in teardown (`shutdown_otel_globals`)
so lingering export threads cannot trip later offline guards in the same
session.

## Contract and schema impact

None. No route, policy action, audit `event_type`, stream schema,
`execution-request`, feature flag, ADR, or portal change. The execute
authorization file is acceptance-harness input, cross-rejected by the
deny-only loader; it grants nothing at runtime.

## Verification

- Focused execute-composition + adapter suites green (including the new
  worker-mirror and conflicting-mirror regressions).
- Full agent-platform suite: **2525 passed**.
- Root `make verify`: green end-to-end (`.s85-verify.log`), including the
  SPEC-063 crash-safety campaign and the mocked livecheck leg.
- 27-surface lockstep bump to 0.66.0 validated (`make validate-version`,
  exact uv.lock self-version lines, `uv run --frozen` import checks).
- Live-drive evidence archived under `.workspaces/spec084-*` (attempt logs,
  audit-evidence extracts, proposals/verdicts/assessments, injection and
  restore evidence).
