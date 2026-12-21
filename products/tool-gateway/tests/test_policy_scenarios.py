"""Scenario-harness self-tests for the tools engine (SPEC-048 R-2).

The tool-gateway counterpart of the platform-gateway self-tests: the
harness must pass on the identical canonical bundle and fail on a
deliberately flipped grant, under this engine's non-parity semantics
(require_approval rules skipped at load, SPEC-030 R-2).
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CONTRACTS_DIR = REPO_ROOT / "shared" / "shared-contracts"
HARNESS = CONTRACTS_DIR / "scripts" / "validate_policy_scenarios.py"
SHARED_BUNDLE = CONTRACTS_DIR / "policies" / "policy-default.yaml"


def _run_harness(bundle: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HARNESS), "--engine", "tools", "--bundle", str(bundle)],
        capture_output=True,
        text=True,
        timeout=120,
    )


class ScenarioHarnessSelfTests(unittest.TestCase):
    def test_canonical_bundle_passes(self) -> None:
        result = _run_harness(SHARED_BUNDLE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK:", result.stdout)

    def test_flipped_grant_fails(self) -> None:
        # Grant auditor tools:invoke: contradicts the named-denial
        # expectation and leaves a granted pair with no scenario.
        bundle = yaml.safe_load(SHARED_BUNDLE.read_text())
        rule = next(r for r in bundle["rules"] if r["id"] == "allow-operators-tools")
        rule["match"]["roles_any"].append("auditor")
        with tempfile.NamedTemporaryFile(
            "w", suffix=".yaml", delete=False
        ) as fixture:
            yaml.safe_dump(bundle, fixture)
            fixture_path = Path(fixture.name)
        try:
            result = _run_harness(fixture_path)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("FAIL:", result.stdout)
        finally:
            fixture_path.unlink()


class Spec086WriteTierScenarioTests(unittest.TestCase):
    """SPEC-086 R-6: the promoted ``ansible.launch_job_template`` inherits the
    action-level ``tools:mutate`` scenarios (scenarios are role x action, not
    per-tool). Pin the entries the new write tool rides on THIS engine: the
    granted trio allows (require_approval rules are skipped at load, SPEC-030
    R-2 — the tier_2 park lives on the platform-gateway confirm path), and
    every role without the grant stays denied."""

    def setUp(self) -> None:
        scenarios = yaml.safe_load(
            (CONTRACTS_DIR / "policies" / "policy-scenarios.yaml").read_text()
        )
        self.tools = scenarios["tools"]

    def _mutate_entries(self):
        return [
            entry for entry in self.tools
            if entry.get("action") == "tools:mutate"
            or "tools:mutate" in (entry.get("actions") or [])
        ]

    def test_granted_trio_allows_on_the_tools_engine(self) -> None:
        entries = [
            e for e in self._mutate_entries()
            if set(e.get("roles") or []) == {"platform-admin", "approver", "operator"}
            and not e.get("agent_role")
        ]
        self.assertTrue(entries)
        self.assertTrue(all(e["expect"] == "allow" for e in entries))

    def test_every_ungranted_role_stays_denied(self) -> None:
        entries = self._mutate_entries()
        for role in ("developer", "read-only-observer", "auditor"):
            matching = [
                e for e in entries
                if role in (e.get("roles") or [e.get("role")])
                and not e.get("agent_role")
            ]
            self.assertTrue(matching, f"no tools:mutate denial scenario for {role}")
            self.assertTrue(
                all(e["expect"] == "deny" for e in matching),
                f"{role} tools:mutate scenario is not deny",
            )

    def test_diagnostician_agent_role_cannot_mutate(self) -> None:
        # The orchestration-path deny the new tool inherits: a diagnostician
        # read posture never reaches the write tier.
        entries = [
            e for e in self._mutate_entries()
            if e.get("role") == "operator" and e.get("agent_role") == "diagnostician"
        ]
        self.assertTrue(entries)
        self.assertTrue(all(e["expect"] == "deny" for e in entries))
