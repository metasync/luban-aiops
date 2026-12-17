# SPEC-085 Implementation Tasks

Derived from the binding [plan](plan.md); **operator-approved 2026-12-14**
([spec](spec.md), all four Open Questions ratified exactly as recommended).
Implementation is authorized to begin; commit/push, version bump, release,
and deployment remain separate gates.

## Implementation

- [x] T-0 Record spec approval and binding plan; pin target version (OQ-4);
  VERSION unchanged until the release gate. *(2026-12-14: spec `approved`,
  v0.67.0 pinned; plan/tasks binding created.)*
- [x] T-1 R-1 step-scoped attribution: load execution receipt from
  `EXECUTION_RECORD_STORE.load_for_session`, filter by `confirm_id`, inject
  structural causation block into `_postcondition_prompt`; omit on failure
  (fail-closed). *(2026-12-14: `orchestration.py` `_chain_next_plan_step`
  receipt loading + `receipt_context` kwarg threaded through
  `verify_step_postcondition` → `_postcondition_prompt`.)*
- [x] T-2 R-2 masking-robust grading: additive `BlockingReply.raw_content`
  field; `reply_text(preserve_raw=True)` stores pre-redaction text;
  `_synthesize` returns `(content, raw_content)` tuple;
  `DiagnosisResult.raw_diagnosis`; grading path prefers raw over masked;
  `observe_step_postcondition` prefers raw evidence. Human-facing masking
  unchanged. *(2026-12-14: `runtime_kernel.py`, `kernel_streaming.py`,
  `orchestration.py` — all landed; two-value `__iter__` contract preserved.)*
- [x] T-3 R-3 per-step chain scoping: `chain_position=(k, plan.step_count)`
  passed to `_postcondition_prompt`; non-final scoping clause (residual faults
  addressed by later steps do not force met=False); final-step note; None
  omits scoping (single-step path unchanged). *(2026-12-14:
  `orchestration.py` prompt builder + caller.)*
- [x] T-4 R-4 bounded settling window: `RuntimeSettings.postcheck_settle_seconds`
  (env `AGENT_POSTCHECK_SETTLE_SECONDS`, default 0, ceiling 60, startup
  validation); bounded re-probe/re-grade loop at 5 s intervals inside
  `_chain_next_plan_step`; expiry fails closed; default-off preserves
  delivered semantics. *(2026-12-14: `runtime_settings.py` +
  `orchestration.py`; `docs/guides/configuration-reference.md` row added.)*
- [x] T-5 Offline proofs: 9 new test methods covering R-1 prompt attribution
  (5), R-2 raw-evidence grading (2), R-4 settling retry + default-off (2).
  Full agent-platform suite 2549 passed + 32 subtests; livecheck --local 34
  passed; `make docs-check` PASS. *(2026-12-14:
  `test_conversational_remediation.py` — `TestSpec085PostconditionPrompt`,
  `TestSpec085MaskingRobustGrading`, `TestSpec085SettlingWindow`;
  PLAN_REGISTRY cleanup prevents cross-test state leak.)*
- [x] T-6 Root `make verify` (full monorepo regression gate). *(2026-12-15:
  exit 0 end-to-end — 8 products green (2549+150+94+63+138+564+296+1087),
  portal 622/622 (44 files), 7 overlays rendered, docs-check PASS, policy
  25 rules + 169+42 scenarios, version 0.66.0 lockstep OK, secret vocabulary
  OK, password policy OK, audit-contract + custody + multiproc + edge proofs
  passed, SPEC-063 campaign 797 passed exit 0.)*
- [x] T-7 Reconcile living state docs: SPEC-082 spec.md superseding note,
  recoverable-fault operator guidance (settling-window knob), delivery-roadmap
  slice status, spec index. *(2026-12-15: SPEC-082 superseding note added;
  operator guidance §15 documents R-1..R-4 resolution + knob; delivery-roadmap
  R4 already Closed (post-closure hardening, no slice entry needed per
  SPEC-084 precedent); specs README stops at SPEC-062 (no 080+ entries);
  configuration-reference row landed at T-4.)*

## Release Gates (separate ratifications)

- [x] G-1 Commit implementation + docs; offer L3 deep security review before
  push. *(2026-12-15: 4 split commits `2b3c0b07`/`f4d272ef`/`c3971d26`/`1e587271`;
  L3 deep review clean — 0 findings.)*
- [x] G-2 Version bump v0.67.0 (29-surface lockstep); CHANGELOG section,
  release note, delivered flips (spec/index/roadmap). *(2026-12-15:
  `make validate-version` OK; CHANGELOG v0.67.0 section; release note
  `2026-12-15-spec-085-postcheck-chain-attribution-and-masking.md`; spec
  status → delivered; SPEC-082 superseding note; guidance §15.)*
- [x] G-3 Split commits + annotated tag v0.67.0; push main + tag.
  *(2026-12-15: tag `v0.67.0` on `1e587271`; pushed
  `1cd5cb55..1e587271 main` + tag to origin.)*
- [x] G-4 Build + deploy dev-k8s; post-deploy verification (all products on
  new tag, pods Ready, portal HTTP 200, gateway metrics/auth gates).
  *(2026-12-15: build `0.67.0-dev-k8s-1e587271` clean; deploy exit 0
  (agent-service rolled out, session store provisioned, realm reconciled);
  9/9 services on the new tag; all pods Running 1/1 with 0 restarts;
  gateway `/metrics` 200.)*

## v0.67.1 patch release handoff (2026-12-17)

- [x] P-1 L3 deep review of the delivered seam returned ONE medium finding
  (`security-decision-weakening`, CWE-693): the R-4 settling loop
  re-sampled a probabilistic grade, so a lone flipped `met=True` could
  authorize the next mutating step. Operator chose "Fix now".
- [x] P-2 Hardening landed (`14c88472`): two-consecutive-met stability
  confirmation, explicit attempt cap `min(12, settle_seconds // 5)`,
  durable settling trail (`settle_attempts`/`settle_verdicts`/`settled` in
  the closed audit vocabulary), fail-closed restore of the first-pass grade
  on expiry. Proofs: strengthened `test_settling_retries_until_confirmed`
  (>=3 grades) + new `test_settling_single_flip_fails_closed`.
- [x] P-3 Root `make verify` exit 0 on the hardened tree (agent-platform
  2550 passed; full run green after clearing two leaked disposable
  SPEC-063 Postgres containers whose load caused Docker-watchdog and
  custody-timeout flakes in earlier attempts).
- [x] P-4 Release artifacts (`51bfb85f`): CHANGELOG `0.67.1 — 2026-12-17`,
  release note `2026-12-17-spec-085-settling-stability-hardening-and-live-
  two-step-verification.md` + README index (including repair of the missing
  2026-12-15 v0.67.0 entry), spec R-4 acceptance bullet + changelog,
  configuration-reference row, operator guidance §15 addendum.
- [x] P-5 Bump `0.67.1` 29-surface lockstep (`558ce87a`);
  `make validate-version` OK; annotated tag `v0.67.1`.
- [x] P-6 Fresh L3 deep review before push: **0 findings**. Pushed
  `bf3cb8af..558ce87a main` + tag `v0.67.1` to origin.
- [x] P-7 Build `0.67.1-dev-k8s-558ce87a` exit 0; deploy applied the overlay
  on the same tag (the tail `rollout restart` rate-limit error is cosmetic —
  all deployments rolled to the new template regardless).
- [x] P-8 Post-deploy verification: 11/11 platform workloads on
  `0.67.1-dev-k8s-558ce87a`, pods Running 1/1 with 0 restarts;
  `AGENT_POSTCHECK_SETTLE_SECONDS` absent from the agent-service env
  (default-off posture); gateway `/metrics` 200; portal `/` 200.

## v0.67.2 review-remediation handoff (2026-12-17)

- [x] Q-1 Combined code & doc review of the v0.67.1 train
  (`bf3cb8af..7375052d`): 0 critical/high, 1 medium (settling dead zone for
  knob ≤ 10 — reserve-a-full-interval deadline check made stable
  confirmation unreachable; fail-closed direction), 2 low (setup.ts
  historical comment corrupted by blanket bumps; stale "docs-only v0.67.1"
  references), 2 nits (cap formula docs; non-consecutive met untested).
  Operator approved fixing all five.
- [x] Q-2 Remediation landed (`1976cd27`): deadline checked at attempt start
  (final sleep may overshoot < one interval, documented); effective minimum
  stated in code/config-reference/guidance/spec; setup.ts comment restored
  to v0.66.0 and excluded from bumps; superseding notes on all stale
  references; cap formula aligned to `max(1, min(12, s // 5))`; new
  `test_settling_nonconsecutive_met_fails_closed` (T,F,T → fail closed).
- [x] Q-3 Verification: 115 file proofs; livecheck `--local` 34 passed;
  root `make verify` exit 0.
- [x] Q-4 Release artifacts (`63a1fd5b`): CHANGELOG `0.67.2 — 2026-12-17`,
  release note `2026-12-17-spec-085-settling-window-review-remediation.md`
  + README entry, SPEC-085 R-4 bullet + changelog.
- [x] Q-5 Bump `0.67.2` (`f834512e`, 27 files — setup.ts excluded, no version
  surface); `make validate-version` OK; annotated tag `v0.67.2`.
- [x] Q-6 Fresh L3 deep review before push: **0 findings**. Pushed
  `7375052d..f834512e main` + tag `v0.67.2` to origin.
- [x] Q-7 Build `0.67.2-dev-k8s-f834512e` exit 0; deploy exit 0 (operator
  gate ratified separately).
- [x] Q-8 Post-deploy verification: 11/11 platform workloads on
  `0.67.2-dev-k8s-f834512e`, pods Running with 0 restarts;
  `AGENT_POSTCHECK_SETTLE_SECONDS` absent from the agent-service env;
  gateway `/metrics` 200 (in-pod probe); portal `/` 200.