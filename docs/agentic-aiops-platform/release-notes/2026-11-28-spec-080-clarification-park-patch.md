# v0.62.1 — SPEC-080 Clarification Park and Live-Check Patch

Date: 2026-11-28
Release type: patch (agent-platform correctness + security-hardening fixes from
the v0.62.0 SPEC-080 billable live-check follow-up and L3 deep review; no new
surfaces, no contract/schema changes, no breaking changes)

## Summary

v0.62.1 is a follow-up patch to v0.62.0
([SPEC-080](../../specs/SPEC-080-agent-initiated-clarification/spec.md)
agent-initiated clarification). The v0.62.0 billable live-check surfaced two
defects — a product mis-classification that parked a clarification as a
*mutating* confirmation, and a live-check assertion that required a wire frame
the dev default never emits — and the pre-push L3 deep review surfaced an
access-control weakness in the product fix. This patch ships both corrections
and the hardening, plus release housekeeping (version lockstep and dependency
lockfiles refreshed). With `AGENT_ASKUSER_ENABLED` off (the default) every
deployed path stays byte-identical.

## Change Set

### Fixed

- **Clarification parked as a confirmation**: `GatewayPermissionMiddleware`
  mis-classified the read-only external `AskUser` builtin, so an
  agent-initiated clarification parked as a *mutating* confirmation
  (Approve/Deny + approver routing through the SPEC-031 inbox) instead of a
  `park_kind="clarification"` the **session owner** answers in-line. The
  permission gate now ALLOWs `AskUser` as a read-only external builtin, so the
  turn parks as a clarification and resumes on the owner's answer via
  `POST /api/v1/sessions/{id}/clarification/answer`. Regression tests exercise
  the real permission → event routing with an extended `_StubTool`.
- **Live-check resume asserted a wire `message_end` that never arrives**: the
  clarification live-check's drive leg hard-required a wire `message_end` on
  the resumed turn. With target authorization **off** (the dev default)
  agentscope's `reply_end` is not a v2 stream type and is coerced to
  `message_delta`, so no wire `message_end` is emitted for any turn and the
  portal settles on stream close (legacy parity). Replaced with a
  mode-agnostic completion contract: require no re-park and no error frame,
  accept a terminal frame when present, and rely on the point-1
  `chat_completed` audit as the authoritative completion signal. The mock now
  mirrors the real target-auth-off terminal contract.

### Security

- **Hardened the clarification ALLOW branch (L3 deep review, CWE-863)**: the
  read-only-external ALLOW branch added by the fix above is bound to a closed
  name allowlist (`READ_ONLY_EXTERNAL_BUILTIN_NAMES = {"AskUser"}`) **plus** a
  registration-origin check (the resolved tool carries no `gateway_tool_name`)
  — never to the self-declared `is_read_only` / `is_external_tool` attributes
  alone, which a model could otherwise satisfy to ride the branch past the
  SPEC-020 approval gate. Two regressions pin that a non-builtin read-only
  external tool and a gateway-discovered tool named `AskUser` both still ASK.

### Changed

- Version lockstep bumped to 0.62.1 (VERSION, pyproject, metadata,
  `__version__`) and per-product `uv.lock` files refreshed.

## Validation

- New regression tests cover all three corrections: the real permission →
  event routing (clarification ALLOW, mutating ASK), and the two hardening
  guards (non-builtin read-only external → ASK; gateway tool named `AskUser` →
  ASK).
- agent-platform suite green (1983 passed); middleware + live-check 112
  passed; `make validate-version` OK at 0.62.1.
- Billable paid leg reaches `CLARIFICATION_LIVECHECK_TURN_OK` (park →
  owner-answer → same-turn resume, zero mutations, `chat_completed` audited);
  the browser live-check confirms the in-UI clarification card and owner-only
  answer.
- L3 deep security review re-run at the push gate on the amended v0.62.1
  commit.

## Upgrade Notes

- No breaking changes; no new knobs (the fix reads the existing
  `AGENT_ASKUSER_ENABLED`, default off). Rebuild and redeploy to pick up the
  corrections — clusters running a v0.62.0 image keep working but retain the
  clarification-parked-as-confirmation defect whenever the flag is enabled.
