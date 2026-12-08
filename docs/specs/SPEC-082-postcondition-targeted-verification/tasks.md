# SPEC-082 Tasks — Postcondition-Targeted Step Verification

> APPROVED 2026-12-06 — binding. Target v0.64.0. Commit, push, deploy, and
> version-bump remain separate gates. Tick only what is actually done.

## R-1 — Bounded read-only postcondition-scoped probe

- [x] Add `_postcondition_probe_prompt(goal, step)` (targets the step's declared
      postcondition; read-tier only; report-what-you-observed).
- [x] Add `observe_step_postcondition(...)`: one `DIAGNOSTICIAN` +
      `read_only=True` turn over `{session_id}::orch::postcheck::probe`, same
      bearer token, no dispatch; returns `""` on error/empty.
- [x] Wire into `_chain_next_plan_step` between `run_bounded_diagnosis` and
      `verify_step_postcondition`; grade over `generic diagnosis + probe evidence`.
- [x] Fallback: probe error/empty → grade generic diagnosis alone (v0.63.0
      behavior); contradiction → strict `met=False` (OQ-4).

## R-2 — Plan contract and HITL ceiling unchanged

- [x] No edit to `synthesize_remediation_plan`, `_validate_freeform_step`,
      `_resolve_admitted_tools`, or plan/card schemas.
- [x] Probe lives only on the resume/chain path (post-approval); confirm
      `plan_revision` and card frame are byte-identical.

## R-3 — Shared budget, fail closed

- [x] Probe draws from the shared `AGENT_ORCHESTRATION_MAX_STEPS` budget; no new
      step-count knob.
- [x] Budget-exhausted / probe-error → skip probe, strict `met=False` preserved.
- [x] At most one extra read-only billable turn per executed step (resume only).

## R-4 — Verification observability (incl. bundled Option-C)

- [x] `post_execution_verification` audit phase records `met`, `evidence`, and a
      `probe_contributed` flag (existing closed enum; no new `event_type`).
- [x] Option-C: WARNING-log `FreeFormStepRejected.code` + `session_id` at the
      `routes.py` 422 path so refusals are diagnosable without a billable re-run.
- [x] Structured probe logs (start / result / fallback) render their fields in the
      log **message** (printf-style), not a dropped `LogRecord` extra — the
      deployed `basicConfig` default formatter ignores extras (delivery follow-up).

## R-5 — Live-check stageable prompt

- [x] Reword `STAGEABLE_MESSAGE` in `conversational-remediation-livecheck.sh` to
      request only the single admitted `k8s.delete_pod` action (drop the
      "inspect / report pod health" preamble).
- [x] Park-and-deny behavior and safe cleanup unchanged; the leg still never
      approves/executes a real mutation.
- [x] `LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN=1` leg parks (HTTP 200)
      and denies cleanly — PASSED 2026-12-06 on the tier-3 declared-step path with
      the free-form knob off (as at v0.63.0); zero dispatch, safe cleanup.

## Delivery Gate

- [x] R-1..R-4 acceptance criteria met (postcondition-scoped probe, plan/HITL
      contract unchanged, shared budget + flag, observability incl. the Option-C
      refusal-code log now rendered in the message string).
- [~] R-5 acceptance: criteria 1 (reword `STAGEABLE_MESSAGE`) and 3 (never
      approves/executes a real mutation) met. **Criterion 2 NOT met** — it required
      the `DRIVE_TURN=1` leg to run *with freeform enabled* and validate a *tier-2*
      plan (HTTP 200 park). That is not achievable within R-2 scope: the free-form
      elicitation turn is read-only by construction, so the model can still compose
      a non-admitted read step and the mutating-only admission refuses the whole
      plan (`tool_not_admitted`, a bounded 422 — expected SPEC-081 R-1 behavior).
      The delivery gate therefore closed on the **tier-3 declared-step** path with
      the free-form knob off, exactly as at v0.63.0.
- [x] Unit tests green (probe combines; error→fallback; contradiction→fail closed;
      budget→skip; no dispatch; flag-off == v0.63.0; Option-C log fires).
- [x] Existing R-2 chain regression tests stay green.
- [x] Full `make verify` green.
- [x] `make conversational-remediation-livecheck` mocked legs green.
- [x] Version bump → commit → L3 scan offer (0 findings) → push → deploy → gated
      billable live-check (PASSED) — all executed 2026-12-06.
- [x] Post-delivery: flipped spec status to `delivered`, updated
      `docs/specs/README.md` and the delivery-roadmap.

## Changelog

- 2026-12-08: Follow-up review finding **L-3** addressed for the six SPEC-081
  plan-chain lifecycle logs in `orchestration.py`: safe correlation fields now
  render in printf-style messages and remain structured attributes for OTLP.
  Both divergence branches log `evidence_chars`, never raw evidence, in either
  surface; durable audit/card evidence is unchanged. Six regression cases failed
  on the original missing-message-fields behavior and pass with the fix. The
  full agent-platform suite passes (2200 tests + 32 subtests); mocked livecheck
  34 passed; docs-check and version lockstep passed. Recorded under `Unreleased`,
  with VERSION unchanged and no new live drive, release, or deployment.
  Composition behavior is unchanged; the tier-2 usability investigation is a
  separate workstream and is not part of this logging fix.
- 2026-12-07: Post-release review follow-up. A second
  code & doc review of `v0.63.0..HEAD` passed with nits — no Critical/High; the
  R-1/R-2/R-3 safety invariants hold. Fixed: **(L-1)** added the missing
  `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED` row to
  `docs/guides/configuration-reference.md`; **(L-2)** corrected two release-note
  overclaims — the probe prompt is composed from the step's *declared* fields,
  which on the free-form path are themselves model-authored (admission-bounded),
  and the R-5 rehearsal targets the healthy `scratch-restart-demo` deployment,
  not a "degraded sample-app pod"; **(M-1)** made livecheck leg 2c branch-tolerant:
  it now accepts EITHER the 200 park-proof (deny + cleanup as before) OR the
  documented SPEC-081 R-1 fail-closed 422 naming `tool_not_admitted`, asserting
  ZERO parks + ZERO dispatch (`REFUSAL_PROOF`) — the refusal path observed
  systematically on the deployed freeform-on cluster — and reworded the
  unsatisfiable "pod name discovered inside the single step" clause to draw the
  pod name from the turn's read-only diagnosis evidence. Mocked leg extended with
  four refusal scenarios (`--local` 34 green); `test_conversational_remediation.py`
  85 green; `make docs-check` PASS (0 unresolved env vars). Context: both SPEC-082
  log deliverables were confirmed rendering live on image
  `0.64.0-dev-k8s-a623b83c` (probe `postcondition probe completed` and Option-C
  `free-form remediation plan refused`); `a623b83c` itself was the probe-log
  message-rendering fix (same `extra=`-dropped-by-formatter class as the Option-C
  fix recorded below), with the test asserting on `getMessage()`.
- 2026-12-06: **Delivered as v0.64.0.** Delivery gate closed — root `make verify`
  green, L3 deep security review clean (0 findings), and the real-cluster live
  acceptance **PASSED**: the read-only pre-flight (401/401) plus the gated billable
  one-turn park-and-deny, run with `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED=false`
  (the shipped default) so the turn is deterministic on the **tier-3 declared-step**
  path exactly as at v0.63.0 (`PARK_PROOF` session `ses-03240fd8…` / `confirm_id
  ae9e28ec…` / `mutation_calls=1`; approver 403 naming `remediate:stage`;
  diagnosis-only 4xx; `chat_completed` audited; **zero** execution across the
  session family; `CLEANUP_PROOF disposed_without_approval=true deleted=true`).
  Tagged on the gate-validated artifact `aa0aca0e`; spec flipped to `delivered`,
  `docs/specs/README.md` + the delivery-roadmap updated. **Corrections in the
  same-day delivery follow-up:** (1) **Option-C defect fixed** — the refusal `code`
  was logged in a `LogRecord` extra that `configure_logging()`'s `basicConfig`
  default formatter drops, so it was invisible in deployed logs; it now renders in
  the WARNING **message** (printf-style) and the unit test asserts on `getMessage()`
  (`test_conversational_remediation.py` 85 green). (2) **R-5 record corrected** —
  the reword is a best-effort prompt tightening that does **not** make the
  acceptance leg exercise tier-2; the read-only free-form elicitation can still
  compose a non-admitted read step and fail closed (`tool_not_admitted`, bounded
  422), expected SPEC-081 R-1 behavior out of R-2 scope. The release note /
  CHANGELOG / spec / README now state this accurately.
- 2026-12-06: Implemented R-1..R-5 (Stages A/B/C). Probe seam
  (`observe_step_postcondition` + `_postcondition_probe_prompt`) wired into
  `_chain_next_plan_step`, flag-gated by `AGENT_REMEDIATION_POSTCHECK_PROBE_ENABLED`
  (code default off; dev-k8s overlay on) and the shared orchestration budget;
  R-4 `post_execution_verification` audit (`met`/`evidence`/`probe_contributed`),
  Option-C refusal-code WARNING at the routes 422 boundary, and structured probe
  start/result/fallback logs (result logs the evidence LENGTH only, never text);
  R-5 `STAGEABLE_MESSAGE` reworded to a single admitted `k8s.delete_pod`. Unit
  tests green (85 in `test_conversational_remediation.py`) and full `make verify`
  green (agent-platform 2190 passed; SPEC-063 execution-failure campaign 797
  passed). Release-gate items (version bump/commit/scan/push/deploy) and the gated
  billable `DRIVE_TURN=1` live-check remain unticked pending explicit go-ahead.
- 2026-12-06: Approved (binding). Added the R-5 live-check prompt section and
  folded it into the Delivery Gate; target v0.64.0.
- 2026-12-06: Created as a `draft` alongside SPEC-082 (tasks for R-1..R-4 +
  Delivery Gate). Not binding until approval.
