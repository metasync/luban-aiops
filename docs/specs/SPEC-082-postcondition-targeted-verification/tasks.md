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
- [x] Structured probe logs (start / result / fallback) via `log_fields`.

## R-5 — Live-check stageable prompt

- [x] Reword `STAGEABLE_MESSAGE` in `conversational-remediation-livecheck.sh` to
      request only the single admitted `k8s.delete_pod` action (drop the
      "inspect / report pod health" preamble).
- [x] Park-and-deny behavior and safe cleanup unchanged; the leg still never
      approves/executes a real mutation.
- [ ] `DRIVE_TURN=1` leg parks (HTTP 200) and denies cleanly on a healthy cluster
      (gated billable; run only with explicit go-ahead).

## Delivery Gate

- [ ] R-1..R-5 acceptance criteria met.
- [x] Unit tests green (probe combines; error→fallback; contradiction→fail closed;
      budget→skip; no dispatch; flag-off == v0.63.0; Option-C log fires).
- [x] Existing R-2 chain regression tests stay green.
- [x] Full `make verify` green.
- [x] `make conversational-remediation-livecheck` mocked legs green.
- [ ] Version bump → commit → L3 scan offer → push → deploy → gated billable
      live-check (each a separate gate, explicit go-ahead).
- [ ] Post-delivery: flip spec status to `delivered`, update `docs/specs/README.md`
      and the delivery-roadmap.

## Changelog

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
