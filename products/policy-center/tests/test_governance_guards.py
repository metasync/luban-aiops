"""SPEC-089 R-6 governance guards: gateway-unchanged diff pins + coarse guard.

Two proof families, both test-enforced:

1. **Gateway-unchanged diff guards.** SPEC-089 changes no delivered gateway
   behavior: tool-gateway's engine is byte-identical to the pre-implementation
   baseline (the approved-docs commit ``7ed0cffb``), and platform-gateway's
   engine gains ONLY the ratified A-1 load-time skip plus — under SPEC-090
   R-4's own authority — the additive ``policy_approvals:list`` /
   ``policy_approvals:decide`` vocabulary constants. Both deltas live upstream
   of the evaluation core (``def evaluate(`` to EOF), which is byte-identical
   to the baseline across SPEC-089 AND SPEC-090. The pins below are
   change-detectors: a future spec that legitimately touches either engine
   updates them under its own authority, never silently. The lift guard in
   ``test_policy_engine.py`` completes the chain (policy-center's core ==
   platform-gateway's current core modulo renames).

2. **Coarse-guard proofs.** policy-center is authoritative for action
   outcomes only (spec R-6): an ``allow`` is advisory outcome data, never an
   execution grant or a principal elevation — Kubernetes/Argo RBAC and the
   gateway's own enforcement remain the source of truth downstream. The
   service exposes no execution surface at all, an allow on one
   (principal, action) pair grants nothing on any other pair, and an approved
   approval is a decision record, not an operation.
"""

from __future__ import annotations

import hashlib
import pathlib
import unittest

import jsonschema

from policy_center.core.config import PolicyCenterSettings
from policy_center.services import approvals, policy_engine
from policy_center.services.identity_auth import IdentityContext

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
TOOL_GATEWAY_ENGINE = (
    REPO_ROOT / "products/tool-gateway/src/tool_gateway/services/policy_engine.py"
)
PLATFORM_GATEWAY_ENGINE = (
    REPO_ROOT
    / "products/platform-gateway/src/platform_gateway/services/policy_engine.py"
)
SCHEMAS = REPO_ROOT / "shared/shared-contracts/schemas"

# Baseline: 7ed0cffb (approved SPEC-089 docs, before any implementation).
# tool-gateway's engine is unchanged by SPEC-089 — full-file pin.
TOOL_GATEWAY_SHA256 = (
    "c35e5489dbb8cb5fdccf11d957e10deef4475918644fa1886e4b0e6f5dcd47b2"
)
# platform-gateway full-file pin. SPEC-089 A-1 added the load-time skip;
# SPEC-090 R-4 additively registers the policy_approvals:list /
# policy_approvals:decide vocabulary constants (and their live-matrix set
# entries) strictly upstream of ``def evaluate(``. Both deltas are load-path
# only — the evaluation core pin below is unchanged across SPEC-090, which
# is the additive-only proof. Re-baselined under SPEC-090's own authority
# per the change-detector contract in this module's docstring.
PLATFORM_GATEWAY_SHA256 = (
    "7240625d64b16f3f853ce5dcb50964348f55c0ae4a66b904cc39ae047df0d370"
)
# platform-gateway evaluation core (``def evaluate(`` to EOF): identical
# before and after A-1 AND after SPEC-090 R-4 — both deltas live upstream of
# the evaluation core (A-1 in _parse_rules, SPEC-090 in the action
# vocabulary), so evaluate() semantics never move.
PLATFORM_GATEWAY_EVALUATE_SHA256 = (
    "919bf34484e57321b5667c71e9f0dd9b8add5054d0249cb307e080391e5ec090"
)
EVALUATE_MARKER = "def evaluate("


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _schema(name: str) -> dict:
    import json

    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


class GatewayDiffGuardTests(unittest.TestCase):
    def test_tool_gateway_engine_is_unchanged_by_spec_089(self) -> None:
        text = TOOL_GATEWAY_ENGINE.read_text(encoding="utf-8")
        self.assertEqual(
            _sha256(text),
            TOOL_GATEWAY_SHA256,
            "tool-gateway's policy_engine.py changed — SPEC-089 R-6 pins it "
            "byte-identical to the 7ed0cffb baseline; update this pin only "
            "under a new spec's authority",
        )

    def test_platform_gateway_gains_only_the_a1_load_skip(self) -> None:
        text = PLATFORM_GATEWAY_ENGINE.read_text(encoding="utf-8")
        self.assertEqual(
            _sha256(text),
            PLATFORM_GATEWAY_SHA256,
            "platform-gateway's policy_engine.py changed beyond the ratified "
            "A-1 + SPEC-090 R-4 state — SPEC-089 R-6 allows only the A-1 "
            "load-time skip and SPEC-090 R-4 only the additive policy_approvals "
            "vocabulary, both upstream of the evaluation core",
        )
        # The A-1 skip is present and lives in the load path (_parse_rules),
        # strictly upstream of the evaluation core.
        self.assertIn("SPEC-089 A-1", text)
        self.assertLess(text.index("SPEC-089 A-1"), text.index(EVALUATE_MARKER))

    def test_platform_gateway_evaluation_core_is_unchanged(self) -> None:
        text = PLATFORM_GATEWAY_ENGINE.read_text(encoding="utf-8")
        core = text[text.index(EVALUATE_MARKER) :]
        self.assertEqual(
            _sha256(core),
            PLATFORM_GATEWAY_EVALUATE_SHA256,
            "platform-gateway's evaluation core changed — A-1 is a load-time "
            "skip only; evaluate() semantics must stay byte-identical",
        )


class CoarseGuardTests(unittest.TestCase):
    """An allow is an outcome, never an execution grant (spec R-6)."""

    def setUp(self) -> None:
        policy_engine.reset_policy_state()
        self.settings = PolicyCenterSettings()

    def tearDown(self) -> None:
        policy_engine.reset_policy_state()
        approvals.reset_approval_store()

    def test_the_service_exposes_no_execution_surface(self) -> None:
        import os
        from unittest.mock import patch

        from policy_center.app import create_app

        env = {
            "POLICY_CENTER_ENABLED": "true",
            "POLICY_CENTER_MACHINE_TOKEN": "test-token",
        }
        with patch.dict(os.environ, env):
            from policy_center.core.config import get_settings

            get_settings.cache_clear()
            try:
                app = create_app()
                paths = app.openapi()["paths"]
            finally:
                get_settings.cache_clear()
        # The complete enabled surface: decisions, approval records, health,
        # metrics. Nothing invokes, executes, or mutates any target — a
        # downstream enforcer's denial stays a denial regardless of an allow.
        self.assertEqual(
            {path: sorted(ops) for path, ops in paths.items()},
            {
                "/policy/evaluate": ["post"],
                "/approvals": ["get", "post"],
                "/approvals/{approval_id}": ["get"],
                "/approvals/{approval_id}/decision": ["post"],
                "/health/live": ["get"],
                "/health/ready": ["get"],
            },
        )

    def test_an_allow_never_elevates_the_principal(self) -> None:
        # developer x luban-ci:read is an allow ...
        allow = policy_engine.evaluate_delegated(
            self.settings, ["developer"], "luban-ci:read"
        )
        self.assertEqual(allow.decision, "allow")
        # ... and grants nothing on any other pair: the same principal still
        # parks on approval for write-class actions, ungranted roles still
        # deny, unknown actions still deny. Downstream RBAC is untouched.
        for action in ("luban-ci:mutate", "luban-ci:destroy"):
            with self.subTest(action=action):
                decision = policy_engine.evaluate_delegated(
                    self.settings, ["developer"], action
                )
                self.assertEqual(decision.decision, "require_approval")
        for role in ("read-only-observer", "unknown"):
            with self.subTest(role=role):
                decision = policy_engine.evaluate_delegated(
                    self.settings, [role], "luban-ci:read"
                )
                self.assertEqual(decision.decision, "deny")
        unknown = policy_engine.evaluate_delegated(
            self.settings, ["developer"], "luban-ci:unknown"
        )
        self.assertEqual(unknown.decision, "deny")

    def test_an_allow_decision_carries_outcome_fields_only(self) -> None:
        decision = policy_engine.evaluate_delegated(
            self.settings, ["developer"], "luban-ci:read"
        )
        payload = decision.to_dict()
        schema = _schema("policy-decision.schema.json")
        jsonschema.validate(payload, schema)
        # additionalProperties:false already forbids extra authority fields;
        # pin the concrete key set so a future field addition is a deliberate
        # contract change, never a silent grant.
        self.assertEqual(
            set(payload),
            {"decision", "matched_rule_ids", "reason", "action"},
        )

    def test_an_approved_approval_is_a_record_not_an_operation(self) -> None:
        store = approvals.InMemoryApprovalStore()
        created = approvals.create_approval(
            self.settings,
            store,
            {
                "tool": "luban-ci.deploy",
                "requested_by": "bob",
                "idempotency_key": "coarse-guard-1",
                "policy_matched_rule": "require-approval-luban-ci-mutate",
            },
        )
        decided = approvals.decide_approval(
            self.settings,
            store,
            created["approval_id"],
            IdentityContext(subject="carol", username="carol", roles=["approver"]),
            "approve",
        )
        self.assertEqual(decided["status"], "approved")
        schema = _schema("approval.schema.json")
        jsonschema.validate(decided, schema)
        # The decided record carries exactly the schema's decision fields —
        # no execution handle, no target mutation, no credential. Approving
        # records a decision; nothing is executed here (the route-inventory
        # pin above proves there is no execution surface to execute with).
        self.assertLessEqual(set(decided), set(schema["properties"]))
        self.assertNotIn("execution", decided)
        self.assertNotIn("result", decided)


if __name__ == "__main__":
    unittest.main()