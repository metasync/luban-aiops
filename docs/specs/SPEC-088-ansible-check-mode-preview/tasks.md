# SPEC-088 Tasks — Ansible Check-Mode Preview

Binding tasks approved 2026-12-24 with the spec and [plan](plan.md).
Target **v0.70.0**. Implementation authorized to begin; commit/push,
version bump, release, and deployment remain separate gates.

## Stage 1 — generic `const` validation

- [ ] `validate_parameters` + `_validate_object` enforce declared `const`
      (both levels, dotted paths, structured `INVALID_PARAMETERS`, never raises)
- [ ] const tests: match / mismatch / missing, top level + nested;
      no-const schemas validate unchanged (existing adapter suite green)

## Stage 2 — binding entry + mock check path

- [ ] registry grounding: two admitted entries sharing one `server_name`
      (surface an amendment if the seam refuses)
- [ ] `ansible.check_job_template` admitted: write tier, required
      `check_mode` const `true`, plan-facts-only description, machinery-proof
      flag; real launch entry byte-identical
- [ ] mock check-mode path: check job pending → first poll terminal with
      plan facts (per-task verdicts incl. ≥1 `not_checkable`, counts,
      `check_mode: true`), CHECK MODE stdout; non-check path unchanged
- [ ] admission/tier/allowlist posture tests + const-violation negatives
      (zero server contact) + launch regression pin

## Stage 3 — check-mode card

- [ ] A-2 formatter recognizes the check tool; headline names CHECK MODE
      preview (no changes applied); masking + raw-parameters fail-closed
      inherited
- [ ] check-card payload + masking tests; launch-card regression pin

## Stage 4 — livecheck + evidence

- [ ] `ansible-mcp-check.sh` check leg (discovery, park → distinct-human
      approval → terminal plan facts incl. not_checkable, const negative);
      existing legs unchanged
- [ ] focused suites green; root `make verify` green (record exit + campaign)
- [ ] gated dev-k8s live drive evidence recorded below (separate live gate)

## Stage 5 — delivery boundary (separate gates)

- [ ] living docs reconciled (tool-configuration, READMEs; config-reference
      only if a knob changes)
- [ ] CHANGELOG + release note + spec index + roadmap; spec status flips
- [ ] 27-surface bump to 0.70.0 + validate-version + docs-check
- [ ] split commits + annotated tag v0.70.0 (commit gate)
- [ ] L3 deep review (scan gate) + push (push gate)
- [ ] rebuild + redeploy clean coordinated tag (deployment gate)

## Live-drive evidence

(to be recorded under the established live-verification gate)

## Delivery Gate

- [ ] all acceptance criteria in `spec.md` verified (R-1..R-4 offline + R-5 live)
- [ ] diff guard held (only plan-named surfaces + bump + docs)
- [ ] living state docs updated
- [ ] CHANGELOG entry referencing SPEC-088
- [ ] spec index updated; spec status `delivered`