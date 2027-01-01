"""Engine tests: the lift guard, the delegated-vocabulary boundary, semantics.

The lift guard is the SPEC-089 R-6 diff guard: everything from ``OUTCOME_ALLOW``
down in policy-center's engine must be platform-gateway's engine text verbatim
modulo package/settings renames (the ``token_verifier`` parity pattern). Reading
the sibling product's source is a test-only file read — no runtime cross-product
import exists (per-product packaging; each image ships only its own package).
"""

from __future__ import annotations

import pathlib
import unittest

from policy_center.core.config import PolicyCenterSettings
from policy_center.services import policy_engine

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
LIFT_SOURCE = (
    REPO_ROOT
    / "products/platform-gateway/src/platform_gateway/services/policy_engine.py"
)
LIFTED = (
    REPO_ROOT / "products/policy-center/src/policy_center/services/policy_engine.py"
)
MARKER = 'OUTCOME_ALLOW = "allow"'
RENAMES = {
    "PlatformGatewaySettings": "PolicyCenterSettings",
    "platform_gateway": "policy_center",
    "PLATFORM_GATEWAY_POLICY_PATH": "POLICY_CENTER_POLICY_PATH",
    "PLATFORM_GATEWAY_*": "POLICY_CENTER_*",
}


def _core(path: pathlib.Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text[text.index(MARKER) :]


class LiftGuardTests(unittest.TestCase):
    def test_lifted_core_is_identical_modulo_renames(self) -> None:
        expected = _core(LIFT_SOURCE)
        for old, new in RENAMES.items():
            expected = expected.replace(old, new)
        self.assertEqual(_core(LIFTED), expected)

    def test_vocabulary_is_the_delegated_first_party_surface(self) -> None:
        self.assertEqual(
            policy_engine.PROTECTED_ACTIONS,
            frozenset({"luban-ci:read", "luban-ci:mutate", "luban-ci:destroy"}),
        )
        # Every delegated action has a bridged path (the approval API), so
        # require_approval is valid on all of them — unlike tool-gateway.
        self.assertEqual(
            policy_engine.APPROVAL_BRIDGED_ACTIONS, policy_engine.PROTECTED_ACTIONS
        )


class DelegatedBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        policy_engine.reset_policy_state()
        self.settings = PolicyCenterSettings()

    def tearDown(self) -> None:
        policy_engine.reset_policy_state()

    def test_platform_vocabulary_is_denied_not_evaluated(self) -> None:
        # A-2: the shared bundle's platform allow rules load here, so without
        # the boundary this engine would authorize vocabulary it does not own.
        for action in ("tools:mutate", "secrets:deliver", "chat", "remediate:stage"):
            with self.subTest(action=action):
                decision = policy_engine.evaluate_delegated(
                    self.settings, ["platform-admin"], action
                )
                self.assertEqual(decision.decision, "deny")
                self.assertEqual(decision.matched_rule_ids, [])
                self.assertIn("delegated vocabulary", decision.reason)

    def test_unknown_action_denies_by_default(self) -> None:
        decision = policy_engine.evaluate_delegated(
            self.settings, ["operator"], "luban-ci:unknown"
        )
        self.assertEqual(decision.decision, "deny")
        self.assertEqual(decision.matched_rule_ids, [])

    def test_read_allow_and_mutate_require_approval(self) -> None:
        allow = policy_engine.evaluate_delegated(
            self.settings, ["developer"], "luban-ci:read"
        )
        self.assertEqual(allow.decision, "allow")
        self.assertEqual(allow.matched_rule_ids, ["allow-luban-ci-read"])
        for action in ("luban-ci:mutate", "luban-ci:destroy"):
            with self.subTest(action=action):
                decision = policy_engine.evaluate_delegated(
                    self.settings, ["developer"], action
                )
                self.assertEqual(decision.decision, "require_approval")
                self.assertEqual(decision.approval_tier, "tier_2")
                self.assertEqual(
                    decision.approval.decided_by_roles, ("approver", "platform-admin")
                )
                # tier_2 forbids self-approval by default (SPEC-030).
                self.assertFalse(decision.approval.effective_self_approval())

    def test_ungranted_roles_deny(self) -> None:
        for role in ("read-only-observer", "auditor", "unknown"):
            with self.subTest(role=role):
                decision = policy_engine.evaluate_delegated(
                    self.settings, [role], "luban-ci:read"
                )
                self.assertEqual(decision.decision, "deny")

    def test_agent_role_axis_is_fail_closed(self) -> None:
        # The client sends its agent identifier (agent:<name>), which is not in
        # the closed SPEC-073 vocabulary: a scoped rule must not match it.
        decision = policy_engine.evaluate_delegated(
            self.settings, ["operator"], "luban-ci:read", "agent:ci-bot"
        )
        self.assertEqual(decision.decision, "allow")


class BundleProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        policy_engine.reset_policy_state()

    def tearDown(self) -> None:
        policy_engine.reset_policy_state()

    def test_packaged_bundle_matches_shared_contracts(self) -> None:
        canonical = (
            REPO_ROOT / "shared/shared-contracts/policies/policy-default.yaml"
        ).read_text(encoding="utf-8")
        packaged = (
            REPO_ROOT
            / "products/policy-center/src/policy_center/policies/policy-default.yaml"
        ).read_text(encoding="utf-8")
        self.assertEqual(packaged, canonical)

    def test_metadata_reports_packaged_default_and_hash(self) -> None:
        import hashlib

        settings = PolicyCenterSettings()
        meta = policy_engine.bundle_metadata(settings)
        self.assertEqual(meta["source"], "packaged-default")
        self.assertEqual(meta["version"], 1)
        text = (
            REPO_ROOT / "shared/shared-contracts/policies/policy-default.yaml"
        ).read_text(encoding="utf-8")
        self.assertEqual(meta["sha256"], hashlib.sha256(text.encode()).hexdigest())

    def test_configured_missing_path_raises_no_silent_fallback(self) -> None:
        settings = PolicyCenterSettings(policy_path="/nonexistent/policy.yaml")
        with self.assertRaises(policy_engine.PolicyLoadError):
            policy_engine.load_bundle(settings)


if __name__ == "__main__":
    unittest.main()