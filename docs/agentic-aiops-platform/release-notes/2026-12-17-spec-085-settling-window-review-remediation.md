# v0.67.2 — Post-release review remediation (settling-window dead zone + record corrections)

**Release type:** PATCH — remediation of the five findings from the combined
code & doc review of the v0.67.1 train (`bf3cb8af..7375052d`), all
operator-approved. No contract, policy, wire, or portal behavior change; no
delivered guard weakened.

## What shipped

### 1. Settling-window dead zone fixed (medium)

The v0.67.1 hardened R-4 loop reserved a full 5 s interval *before* each
attempt (`now + interval <= deadline`), so `AGENT_POSTCHECK_SETTLE_SECONDS`
values ≤ 10 could never produce the two consecutive met re-grades that
stability confirmation requires — the window silently always failed closed
there, contradicting the documented semantics. The deadline is now checked
at each attempt's **start**; the final attempt's sleep may overshoot the
deadline by less than one interval (documented). Fail-closed direction only:
no security weakening, and the recommended operator value 30 is unaffected.
Stable confirmation still needs two re-grades, so values below ~10 s
(realistically 15–20 s with probe/grade latency) cannot confirm and fail
closed — the configuration reference and guidance now say so explicitly.

### 2. Record corrections (low + nits)

- The portal test-setup drain-ceiling rationale comment's historical
  `v0.66.0` reference (2026-12-11 event), corrupted by two successive
  blanket version replacements, is restored. `setup.ts` carries no version
  constant and is excluded from future blanket replacements.
- The three stale "docs-only v0.67.1" forward references in the G-3
  addendum records (SPEC-084 spec/tasks, re-drive plan §10/§12) carry
  superseding notes: v0.67.1 shipped with the R-4 hardening (`14c88472`).
- The cap formula in CHANGELOG v0.67.1, the SPEC-085 changelog, and the
  configuration reference now matches the code: `max(1, min(12, s // 5))`.

### 3. New proof (nit)

`test_settling_nonconsecutive_met_fails_closed`: a T,F,T verdict sequence
(two met grades, no adjacent pair) must fail closed — pins the CONSECUTIVE
requirement against a hypothetical "any two met grades" regression.

## Verification

- `test_conversational_remediation.py`: 115 passed (incl. the new proof).
- Installed offline livecheck `--local`: 34 passed
  (`EXECUTE_REMEDIATION_LIVECHECK_LOCAL_OK`).
- Root `make verify`: exit 0.
- `make validate-version`: 29-surface lockstep at 0.67.2.
- Review-verified properties of the v0.67.1 hardening (adjacent-met
  stability, clock-independent cap, additive closed-vocabulary audit keys,
  first-pass restore on every non-settled exit) are unchanged by this patch.
