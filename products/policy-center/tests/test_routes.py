"""Route + contract tests for POST /policy/evaluate (SPEC-089 R-1/R-3/R-5).

Contract tests validate the live request/response against the shared JSON
schemas, and pin the mirrored approval block the approver side consumes so it
is never "simplified away" (the client parses only decision/matched_rule_ids/
reason, but the mirror is contractual).
"""

from __future__ import annotations

import json
import os
import pathlib
import unittest
from unittest import mock

import jsonschema
from fastapi.testclient import TestClient

from policy_center.app import create_app
from policy_center.core.config import get_settings
from policy_center.services import policy_engine

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCHEMAS = REPO_ROOT / "shared/shared-contracts/schemas"
TOKEN = "test-machine-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def _body(**overrides) -> dict:
    payload = {
        "action": "luban-ci:read",
        "subject": "operator.user",
        "roles": ["operator"],
    }
    payload.update(overrides)
    return payload


class RouteTestBase(unittest.TestCase):
    env: dict[str, str] = {}

    def setUp(self) -> None:
        policy_engine.reset_policy_state()
        get_settings.cache_clear()
        self._env = mock.patch.dict(
            os.environ,
            {
                "POLICY_CENTER_ENABLED": "true",
                "POLICY_CENTER_MACHINE_TOKEN": TOKEN,
                "POLICY_CENTER_POLICY_PATH": "",
                "OTEL_TRACES_EXPORTER": "none",
                "OTEL_METRICS_EXPORTER": "none",
                "OTEL_LOGS_EXPORTER": "none",
                **self.env,
            },
            clear=False,
        )
        self._env.start()
        self.client = TestClient(create_app())

    def tearDown(self) -> None:
        self._env.stop()
        get_settings.cache_clear()
        policy_engine.reset_policy_state()


class EvaluateContractTests(RouteTestBase):
    def test_allow_response_validates_against_policy_decision(self) -> None:
        response = self.client.post("/policy/evaluate", headers=AUTH, json=_body())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        jsonschema.validate(payload, _schema("policy-decision.schema.json"))
        self.assertEqual(payload["decision"], "allow")
        self.assertEqual(payload["matched_rule_ids"], ["allow-luban-ci-read"])
        self.assertEqual(payload["subject"], "operator.user")

    def test_require_approval_mirror_is_pinned(self) -> None:
        response = self.client.post(
            "/policy/evaluate",
            headers=AUTH,
            json=_body(action="luban-ci:mutate", roles=["developer"]),
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        jsonschema.validate(payload, _schema("policy-decision.schema.json"))
        self.assertEqual(payload["decision"], "require_approval")
        self.assertEqual(payload["approval_tier"], "tier_2")
        self.assertEqual(
            payload["approval"],
            {"tier": "tier_2", "decided_by_roles": ["approver", "platform-admin"]},
        )

    def test_deny_by_default_is_a_200_with_empty_rule_ids(self) -> None:
        response = self.client.post(
            "/policy/evaluate", headers=AUTH, json=_body(roles=["auditor"])
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        jsonschema.validate(payload, _schema("policy-decision.schema.json"))
        self.assertEqual(payload["decision"], "deny")
        self.assertEqual(payload["matched_rule_ids"], [])

    def test_delegated_vocabulary_boundary_denies_platform_actions(self) -> None:
        response = self.client.post(
            "/policy/evaluate",
            headers=AUTH,
            json=_body(action="secrets:deliver", roles=["platform-admin"]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["decision"], "deny")
        self.assertEqual(response.json()["matched_rule_ids"], [])

    def test_full_request_shape_is_accepted(self) -> None:
        response = self.client.post(
            "/policy/evaluate",
            headers=AUTH,
            json=_body(
                principal_kind="agent",
                agent_role="agent:ci-bot",
                on_behalf_of="operator.user",
                environment="snd",
                risk_tier="read_only",
                tool_name="list_workflows",
                target={"project": "p", "environment": "snd", "cluster": "c"},
                request={"arguments_digest": "sha256:abc"},
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["decision"], "allow")

    def test_extra_field_is_rejected_with_400(self) -> None:
        response = self.client.post(
            "/policy/evaluate", headers=AUTH, json=_body(bogus="x")
        )
        self.assertEqual(response.status_code, 400)

    def test_missing_required_field_is_rejected_with_400(self) -> None:
        response = self.client.post(
            "/policy/evaluate", headers=AUTH, json={"action": "luban-ci:read"}
        )
        self.assertEqual(response.status_code, 400)

    def test_unknown_enum_value_is_rejected_with_400(self) -> None:
        response = self.client.post(
            "/policy/evaluate", headers=AUTH, json=_body(risk_tier="catastrophic")
        )
        self.assertEqual(response.status_code, 400)

    def test_malformed_json_is_rejected_with_400(self) -> None:
        response = self.client.post(
            "/policy/evaluate",
            headers={**AUTH, "Content-Type": "application/json"},
            content="{not json",
        )
        self.assertEqual(response.status_code, 400)


class CallerAuthTests(RouteTestBase):
    def test_missing_token_is_401_before_evaluation(self) -> None:
        with mock.patch.object(
            policy_engine, "evaluate_delegated", side_effect=AssertionError("evaluated")
        ) as guarded:
            response = self.client.post("/policy/evaluate", json=_body())
        self.assertEqual(response.status_code, 401)
        guarded.assert_not_called()

    def test_wrong_token_is_401(self) -> None:
        response = self.client.post(
            "/policy/evaluate",
            headers={"Authorization": "Bearer not-the-token"},
            json=_body(),
        )
        self.assertEqual(response.status_code, 401)

    def test_non_bearer_scheme_is_401(self) -> None:
        response = self.client.post(
            "/policy/evaluate",
            headers={"Authorization": "Basic dXNlcjpwYXNz"},
            json=_body(),
        )
        self.assertEqual(response.status_code, 401)

    def test_empty_bearer_is_401(self) -> None:
        response = self.client.post(
            "/policy/evaluate", headers={"Authorization": "Bearer "}, json=_body()
        )
        self.assertEqual(response.status_code, 401)

    def test_valid_token_is_accepted(self) -> None:
        response = self.client.post("/policy/evaluate", headers=AUTH, json=_body())
        self.assertEqual(response.status_code, 200)


class UnconfiguredTokenTests(RouteTestBase):
    env = {"POLICY_CENTER_MACHINE_TOKEN": ""}

    def test_startup_refuses_an_enabled_service_without_a_token(self) -> None:
        # Fail-closed: an enabled service with no machine token must not come up.
        with self.assertRaises(ValueError):
            with TestClient(create_app()) as client:
                client.get("/health/live")


class DisabledKnobTests(RouteTestBase):
    env = {"POLICY_CENTER_ENABLED": "false", "POLICY_CENTER_MACHINE_TOKEN": ""}

    def test_decision_route_is_unavailable_when_disabled(self) -> None:
        response = self.client.post("/policy/evaluate", headers=AUTH, json=_body())
        self.assertEqual(response.status_code, 404)

    def test_health_and_metrics_still_served(self) -> None:
        self.assertEqual(self.client.get("/health/live").status_code, 200)
        ready = self.client.get("/health/ready")
        self.assertEqual(ready.status_code, 200)
        self.assertFalse(ready.json()["enabled"])
        self.assertEqual(self.client.get("/metrics").status_code, 200)


class DegradedBundleTests(RouteTestBase):
    env = {"POLICY_CENTER_POLICY_PATH": "/nonexistent/policy.yaml"}

    def test_unloadable_bundle_is_503_never_an_allow(self) -> None:
        response = self.client.post("/policy/evaluate", headers=AUTH, json=_body())
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("decision", response.json())

    def test_readiness_reports_degraded(self) -> None:
        self.assertEqual(self.client.get("/health/ready").status_code, 503)


class ReadinessProvenanceTests(RouteTestBase):
    def test_ready_reports_bundle_version_source_and_hash(self) -> None:
        payload = self.client.get("/health/ready").json()
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["enabled"])
        self.assertEqual(payload["policy"]["source"], "packaged-default")
        self.assertEqual(payload["policy"]["version"], 1)
        self.assertEqual(len(payload["policy"]["sha256"]), 64)


if __name__ == "__main__":
    unittest.main()