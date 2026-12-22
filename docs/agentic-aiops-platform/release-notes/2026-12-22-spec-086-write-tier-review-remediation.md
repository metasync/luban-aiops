# SPEC-086 Write-Tier Review Remediation (v0.68.1)

Date: 2026-12-22

Post-release code & doc review of the SPEC-086 v0.68.0 delivery train
(`8092195b..4200fec7`, 46 files). Verdict: **no critical security or
correctness defect** in the production code paths; every hard constraint
verified (read posture byte-identical to v0.67.2, signing input never
mutated, `tools:mutate` deny-by-default intact, ServiceNow read tier
unaffected, dev/CI-only posture, 27-surface version lockstep). Five
findings were remediated as a patch release — hardening, one regression
test, and record corrections; **no behavior change to any shipped read- or
write-tier surface**.

## Findings and fixes

- **R-5 full-drive acceptance gap (major, record accuracy).** The A-3
  livecheck proves registration only — it never dispatches a launch — while
  the R-5 acceptance criterion requires park → distinct-human approval →
  one signed dispatch → launch fact → outcome verification. The operator
  chose to close the gap with a full-drive livecheck against the deployed
  mock (rather than an inheritance amendment); the evidence is recorded in
  the SPEC-086 tasks closure after the v0.68.1 redeploy.
- **Overstated masking claim (minor).** plan.md and the formatter/test
  docstrings claimed a secret under *any* `extra_vars` key never reaches
  the frame or durable record in plaintext. The delivered, ratified A-2
  guarantee is narrower and now stated precisely: the projection masks
  **secret-named** keys; the raw `parameters` sibling masks `extra_vars`
  wholesale (fail-closed); a value under a generically-named declared key
  renders verbatim by design — the SPEC-055 R-7 trade-off, as for
  `http.post` body values.
- **Mock job-id race (minor, dev/CI only).** The MCP SDK dispatches sync
  tools in worker threads; `_NEXT_JOB_ID += 1` was a non-atomic global.
  Replaced with `itertools.count(2)` (atomic under the GIL). Smoke proof:
  20 concurrent launches draw 20 distinct ids.
- **Depth-1 projection vs recursive validation (nit, latent).** The A-1
  declared-keys-only projection filtered one level while validation
  recursed. Extracted `_project_object` mirroring `_validate_object`'s
  recursion; a depth-2 regression test pins the pairing. No shipped binding
  declares depth-2 objects — zero impact today, guarantee held for any
  future binding.
- **Release-note trailing newline (nit).**

## Verification

- tool-gateway **1106 passed** (76 subtests; +1 depth-2 regression test),
  `test_hitl_confirmations.py` **130 passed**.
- Mock smoke PASSED: launch → pending → first-poll → successful; failure
  template → failed with fatal stdout; canned job 1 unchanged; 20
  concurrent launches → 20 distinct ids.
- `make docs-check` and `make validate-version` PASS at VERSION 0.68.1.
- R-5 full-drive acceptance (park → distinct-human approval → one signed
  dispatch → launch fact → outcome poll) re-driven post-deploy: launch
  approved by luban-approver, job 2 terminal **successful**; evidence in
  the SPEC-086 tasks closure record.

## Operator action

None required. Dev/CI machinery only; the production user-delegated write
path remains SPEC-070/DI-070-gated.