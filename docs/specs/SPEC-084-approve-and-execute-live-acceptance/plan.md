# SPEC-084 Implementation Plan

**Binding** — operator-approved 2026-12-09 ([spec](spec.md); all five Open
Questions ratified exactly as recommended). Target **v0.66.0** pinned (OQ-1);
no release/version, commit/push, deployment, model maintenance, or paid/live
drive authorization is granted by this plan. Harness-only: no product src,
contract, policy, or portal change.

## Execute authorization class (R-1)

- Add `shared/platform-ops/e2e/execute_composition.py` (OQ-2: new module; the
  deny-only `positive_composition.py` stays byte-identical). Strict loader:
  required `mode: "execute"`, the SPEC-083 field discipline (environment,
  provider/model, integer budgets, retries == 0, scenarios [[1],[2]] with exact
  `{tool_name, arguments}` steps, cleanup, requester/approver users + token env
  names), unknown fields rejected.
- Cross-rejection proofs: the deny-only loader rejects any `mode` field; the
  execute loader rejects missing/`"deny"` mode. No env bypass, no `--force`,
  no transport selection from environment or report filenames.

## Execute controller (R-2)

- `run_execute(adapter, authorization)` mirrors `run_positive`'s shape:
  enforced cumulative provider lease → preflight → per scenario: create
  session → compose (freeform, exact-order check against the authorization) →
  separate human grounding assessment (`review_postconditions`) → card
  (two-step traverses advisory owner review first) → **approve** → bounded
  receipt wait → recovery evidence → exactly-once family evidence →
  dispose/delete in `finally`.
- Preflight extends the SPEC-083 six fields with a non-billable
  execution-posture check: the dev-k8s policy admits the approver role's
  approval of the admitted mutation and the execution worker is reachable.
  Fires before any model call.
- Stable secret-free BLOCKED codes for: order/card mismatch (pre-approval),
  approval refusal, receipt timeout, execution failure, probe refusal, chain
  divergence, receipt-success-but-no-recovery. Cleanup always runs.

## Adapter approve leg (R-3)

- Extend `positive_live_adapter.py` additively: `approve(session, confirm_id)`
  posts the production `POST /api/v2/chat/confirm` with the approver headers
  (token-provider refresh applies), then bounded-waits (OQ-4: lease deadline,
  no extension) polling durable session/audit evidence for the execution
  receipt and the postcheck/chain frames.
- `family_evidence` gains execute counts; the execute controller asserts
  exactly-one approval / `execution_requested` / `execution_completed` per
  executed step and zero extra dispatches across the derived-session family.
- Deny-only surface unchanged: `deny`, `dispose_and_delete`, raw-parked
  verification, persistent portal, token refresh all byte-identical.

## Recoverable fault rehearsal (R-4)

- Operator guidance (docs): restore `scratch-restart-demo` to the marker-check
  command + emptyDir `/scratch`; inject via `kubectl exec <pod> -- touch
  /scratch/fault-marker` + PID-1 kill; verify deterministic crash-loop with the
  fixed log line; always-restore cleanup (clean sleep-600 spec / RollingUpdate /
  replicas 2). All injection/restore is operator-side kubectl, outside the
  platform; no platform fault tooling.
- The live authorization names the exact faulted pod names; scenario 1 targets
  one, scenario 2 both in the authorized order.

## Recovery evidence (R-5)

- Drive-side recovery assertion via operator-side read-tier kubectl checks
  (OQ-3) for EVERY executed step: replacement pod Ready=true, restarts stable
  at 0 over a bounded observation window, clean-start log present /
  fault-marker log absent.
- Capture the SPEC-082 postcondition-probe verdict from the durable evidence
  **where the delivered seam emits it** (R-5 grounding correction ratified
  2026-12-09: only the chain advance from a non-final step of a registered
  multi-step plan — two-step step 1); the two-step leg additionally captures
  the SPEC-081 chain advance (re-diagnosis + step-2 staging). Single-step and
  final-step recovery rest on the operator-side checks. Receipt success
  without recovery is BLOCKED.

## Gated two-leg livecheck (R-6)

- Add `shared/platform-ops/e2e/execute-remediation-livecheck.sh` mirroring the
  conversational-remediation-livecheck pattern: `--local` (default) runs the
  mocked-I/O pytest leg; `--live` runs the read-only pre-flight; the billable
  drive only with the explicit execute authorization file.
- Mocked leg (`products/agent-platform/tests`): scripted dispatch/receipt
  double (OQ-5) proves controller logic, authorization cross-rejection,
  exactly-once assertions, and every fail-closed path — no cluster, network,
  or paid call; collected by the ordinary suite so it cannot be skipped
  silently.

## Records and gates (R-7)

- Reconcile spec index, delivery roadmap, spike memo banner, and operator
  guidance; archive drive evidence (proposals, assessments, verdicts,
  receipts, probe results, audit family) under `.workspaces/`.
- Gate order unchanged: spec approval (pins target) → implementation + offline
  proofs → root `make verify` → separately ratified execute authorization →
  live drive → records → release train (bump, split commits, annotated tag,
  offered L3 deep review before push, deploy, post-deploy verification).