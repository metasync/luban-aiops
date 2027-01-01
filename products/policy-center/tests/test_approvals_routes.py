"""Route + contract tests for the approval API (SPEC-089 R-2/R-3/R-5).

Every served approval response validates against approval.schema.json — the
client's pydantic model is extra="forbid", so any field beyond the schema
fails client validation and denies the held call. Auth splits by audience:
create/look-up take the machine bearer; decide takes a verified human JWT and
never the machine token. 401 is proven to precede any store access.
"""

from __future__ import annotations

import json
import os
import pathlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import jsonschema
from fastapi.testclient import TestClient

from policy_center.app import create_app
from policy_center.core.config import get_settings
from policy_center.services import approvals, identity_auth, policy_engine
from policy_center.services.identity_auth import IdentityContext

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCHEMAS = REPO_ROOT / "shared/shared-contracts/schemas"
TOKEN = "test-machine-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
HUMAN_AUTH = {"Authorization": "Bearer human-jwt"}
RULE = "require-approval-luban-ci-mutate"


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def _body(**overrides) -> dict:
    payload = {
        "tool": "ci.deploy",
        "requested_by": "agent:ci-bot",
        "idempotency_key": "key-1",
        "policy_matched_rule": RULE,
    }
    payload.update(overrides)
    return payload


def _identity(username="bob", roles=("approver",)) -> IdentityContext:
    return IdentityContext(subject=username, username=username, roles=list(roles))


class ApprovalRouteTestBase(unittest.TestCase):
    env: dict[str, str] = {}

    def setUp(self) -> None:
        policy_engine.reset_policy_state()
        approvals.reset_approval_store()
        identity_auth.reset_verifier_state()
        get_settings.cache_clear()
        self._env = mock.patch.dict(
            os.environ,
            {
                "POLICY_CENTER_ENABLED": "true",
                "POLICY_CENTER_MACHINE_TOKEN": TOKEN,
                "POLICY_CENTER_POLICY_PATH": "",
                "POLICY_CENTER_IDENTITY_ISSUER_URL": "luban-identity-broker",
                "POLICY_CENTER_IDENTITY_JWKS_URL": "http://identity/jwks",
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
        approvals.reset_approval_store()
        identity_auth.reset_verifier_state()

    def _create(self, **overrides) -> dict:
        response = self.client.post("/approvals", headers=AUTH, json=_body(**overrides))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _decide(self, approval_id, decision="approve", identity=None, **kwargs):
        with mock.patch.object(
            identity_auth, "verify_token", return_value=identity or _identity()
        ):
            return self.client.post(
                f"/approvals/{approval_id}/decision",
                headers=HUMAN_AUTH,
                json={"decision": decision, **kwargs},
            )

    def _force_past_ttl(self, approval_id: str) -> None:
        store = approvals.get_approval_store(get_settings())
        store._by_id[approval_id]["expires_at"] = approvals._iso(
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )


class ApprovalContractTests(ApprovalRouteTestBase):
    def test_create_response_validates_against_approval_schema(self) -> None:
        response = self.client.post(
            "/approvals",
            headers=AUTH,
            json=_body(target={"project": "p", "environment": "snd"}, reason="held"),
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        jsonschema.validate(payload, _schema("approval.schema.json"))
        self.assertEqual(payload["status"], "pending")
        self.assertTrue(payload["approval_id"])
        self.assertIn("expires_at", payload)
        self.assertIn("created_at", payload)

    def test_repeat_create_dedupes_to_same_id(self) -> None:
        first = self._create()
        second = self._create(tool="different.tool")
        self.assertEqual(first["approval_id"], second["approval_id"])
        self.assertEqual(second["tool"], "ci.deploy")

    def test_decided_response_validates_and_attributes(self) -> None:
        handle = self._create()
        response = self._decide(handle["approval_id"], reason="looks safe")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        jsonschema.validate(payload, _schema("approval.schema.json"))
        self.assertEqual(payload["status"], "approved")
        self.assertEqual(payload["approver"], "bob")
        self.assertEqual(payload["reason"], "looks safe")
        self.assertIsNotNone(payload["decided_at"])
        self.assertEqual(payload["requested_by"], "agent:ci-bot")

    def test_deny_records_denied(self) -> None:
        handle = self._create()
        response = self._decide(handle["approval_id"], decision="deny")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "denied")

    def test_lookup_returns_current_handle(self) -> None:
        handle = self._create()
        response = self.client.get(f"/approvals/{handle['approval_id']}", headers=AUTH)
        self.assertEqual(response.status_code, 200)
        jsonschema.validate(response.json(), _schema("approval.schema.json"))
        self.assertEqual(response.json()["approval_id"], handle["approval_id"])

    def test_unknown_lookup_is_404_not_fabricated_pending(self) -> None:
        response = self.client.get("/approvals/apr-unknown", headers=AUTH)
        self.assertEqual(response.status_code, 404)

    def test_unknown_decide_is_404(self) -> None:
        response = self._decide("apr-unknown")
        self.assertEqual(response.status_code, 404)

    def test_invalid_create_bodies_are_400(self) -> None:
        cases = [
            _body(extra_field="x"),
            {"tool": "t", "requested_by": "r"},  # missing idempotency_key
            _body(target={"environment": "dev"}),  # unknown enum
            _body(target={"secret": "s"}),  # extra target field
        ]
        for payload in cases:
            response = self.client.post("/approvals", headers=AUTH, json=payload)
            self.assertEqual(response.status_code, 400, payload)

    def test_invalid_decision_bodies_are_400(self) -> None:
        handle = self._create()
        for payload in ({"decision": "maybe"}, {"decision": "approve", "x": 1}, {}):
            with mock.patch.object(
                identity_auth, "verify_token", return_value=_identity()
            ):
                response = self.client.post(
                    f"/approvals/{handle['approval_id']}/decision",
                    headers=HUMAN_AUTH,
                    json=payload,
                )
            self.assertEqual(response.status_code, 400, payload)


class ApprovalAuthTests(ApprovalRouteTestBase):
    def test_create_without_token_is_401_before_store_access(self) -> None:
        with mock.patch.object(
            approvals, "get_approval_store", side_effect=AssertionError("store touched")
        ):
            response = self.client.post("/approvals", json=_body())
        self.assertEqual(response.status_code, 401)

    def test_lookup_with_wrong_token_is_401(self) -> None:
        response = self.client.get(
            "/approvals/apr-1", headers={"Authorization": "Bearer wrong"}
        )
        self.assertEqual(response.status_code, 401)

    def test_decide_rejects_the_machine_token_before_store_access(self) -> None:
        handle = self._create()
        with mock.patch.object(
            approvals, "get_approval_store", side_effect=AssertionError("store touched")
        ):
            response = self.client.post(
                f"/approvals/{handle['approval_id']}/decision",
                headers=AUTH,
                json={"decision": "approve"},
            )
        self.assertEqual(response.status_code, 401)
        # The approval stays pending — the machine caller decided nothing.
        store = approvals.get_approval_store(get_settings())
        self.assertEqual(store.get(handle["approval_id"])["status"], "pending")

    def test_decide_without_token_is_401(self) -> None:
        handle = self._create()
        response = self.client.post(
            f"/approvals/{handle['approval_id']}/decision", json={"decision": "approve"}
        )
        self.assertEqual(response.status_code, 401)

    def test_decide_with_unverifiable_jwt_is_401(self) -> None:
        handle = self._create()
        with mock.patch.object(
            identity_auth,
            "verify_token",
            side_effect=identity_auth.TokenVerificationError("invalid token"),
        ):
            response = self.client.post(
                f"/approvals/{handle['approval_id']}/decision",
                headers=HUMAN_AUTH,
                json={"decision": "approve"},
            )
        self.assertEqual(response.status_code, 401)


class UnconfiguredIdentityTests(ApprovalRouteTestBase):
    env = {
        "POLICY_CENTER_IDENTITY_ISSUER_URL": "",
        "POLICY_CENTER_IDENTITY_JWKS_URL": "",
    }

    def test_decide_fails_closed_when_identity_plane_unconfigured(self) -> None:
        handle = self._create()
        response = self.client.post(
            f"/approvals/{handle['approval_id']}/decision",
            headers=HUMAN_AUTH,
            json={"decision": "approve"},
        )
        self.assertEqual(response.status_code, 401)
        store = approvals.get_approval_store(get_settings())
        self.assertEqual(store.get(handle["approval_id"])["status"], "pending")


class ApprovalLifecycleRouteTests(ApprovalRouteTestBase):
    def test_past_ttl_pending_reports_expired_on_lookup(self) -> None:
        handle = self._create()
        self._force_past_ttl(handle["approval_id"])
        response = self.client.get(f"/approvals/{handle['approval_id']}", headers=AUTH)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "expired")
        self.assertIsNotNone(payload["decided_at"])
        jsonschema.validate(payload, _schema("approval.schema.json"))

    def test_past_ttl_pending_cannot_be_decided(self) -> None:
        handle = self._create()
        self._force_past_ttl(handle["approval_id"])
        response = self._decide(handle["approval_id"])
        self.assertEqual(response.status_code, 409)
        detail = response.json()["detail"]
        self.assertEqual(detail["reason"], "already_resolved")
        self.assertEqual(detail["status"], "expired")

    def test_settled_conflict_is_truthful_never_false_expired(self) -> None:
        handle = self._create()
        self.assertEqual(self._decide(handle["approval_id"]).status_code, 200)
        # The TTL elapses AFTER the approve — the conflict must say approved.
        self._force_past_ttl(handle["approval_id"])
        response = self._decide(handle["approval_id"], decision="deny",
                                identity=_identity("carol"))
        self.assertEqual(response.status_code, 409)
        detail = response.json()["detail"]
        self.assertEqual(detail["reason"], "already_resolved")
        self.assertEqual(detail["status"], "approved")
        self.assertEqual(detail["approver"], "bob")
        self.assertIsNotNone(detail["decided_at"])

    def test_repeat_create_after_expiry_returns_expired_not_new_pending(self) -> None:
        handle = self._create()
        self._force_past_ttl(handle["approval_id"])
        again = self._create()
        self.assertEqual(again["approval_id"], handle["approval_id"])
        self.assertEqual(again["status"], "expired")


class ApprovalAuthorizationRouteTests(ApprovalRouteTestBase):
    def test_self_approval_forbidden_on_tier_2(self) -> None:
        handle = self._create(requested_by="bob")
        response = self._decide(handle["approval_id"], identity=_identity("bob"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["reason"], "self_approval_forbidden")

    def test_on_behalf_of_self_approval_forbidden(self) -> None:
        handle = self._create(on_behalf_of="bob")
        response = self._decide(handle["approval_id"], identity=_identity("bob"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["reason"], "self_approval_forbidden")

    def test_wrong_role_is_403(self) -> None:
        handle = self._create()
        response = self._decide(
            handle["approval_id"], identity=_identity("carol", roles=("operator",))
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["reason"], "approver_role_required")

    def test_platform_admin_may_decide(self) -> None:
        handle = self._create()
        response = self._decide(
            handle["approval_id"], identity=_identity("admin", roles=("platform-admin",))
        )
        self.assertEqual(response.status_code, 200)

    def test_missing_or_unknown_rule_fails_closed(self) -> None:
        for rule in (None, "no-such-rule"):
            handle = self._create(
                idempotency_key=f"k-{rule}", policy_matched_rule=rule
            )
            response = self._decide(handle["approval_id"])
            self.assertEqual(response.status_code, 403)
            self.assertEqual(
                response.json()["detail"]["reason"], "approval_rule_unavailable"
            )

    def test_forbidden_decider_leaves_the_approval_decidable(self) -> None:
        handle = self._create(requested_by="bob")
        self.assertEqual(
            self._decide(handle["approval_id"], identity=_identity("bob")).status_code,
            403,
        )
        self.assertEqual(
            self._decide(handle["approval_id"], identity=_identity("carol")).status_code,
            200,
        )


class DegradedApprovalTests(ApprovalRouteTestBase):
    def test_unavailable_store_is_503_on_every_route(self) -> None:
        handle = self._create()
        with mock.patch.object(
            approvals,
            "get_approval_store",
            side_effect=approvals.ApprovalStoreUnavailable("down"),
        ):
            self.assertEqual(
                self.client.post("/approvals", headers=AUTH, json=_body()).status_code,
                503,
            )
            self.assertEqual(
                self.client.get(
                    f"/approvals/{handle['approval_id']}", headers=AUTH
                ).status_code,
                503,
            )
            with mock.patch.object(
                identity_auth, "verify_token", return_value=_identity()
            ):
                self.assertEqual(
                    self.client.post(
                        f"/approvals/{handle['approval_id']}/decision",
                        headers=HUMAN_AUTH,
                        json={"decision": "approve"},
                    ).status_code,
                    503,
                )

    def test_degraded_bundle_blocks_decide_but_not_create(self) -> None:
        handle = self._create()
        with mock.patch.object(
            policy_engine,
            "load_bundle",
            side_effect=policy_engine.PolicyLoadError("missing"),
        ):
            response = self._decide(handle["approval_id"])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"]["reason"], "policy_bundle_unavailable"
        )


class DisabledKnobApprovalTests(ApprovalRouteTestBase):
    env = {"POLICY_CENTER_ENABLED": "false"}

    def test_approval_routes_unavailable_when_knob_off(self) -> None:
        self.assertEqual(
            self.client.post("/approvals", headers=AUTH, json=_body()).status_code, 404
        )
        self.assertEqual(
            self.client.get("/approvals/apr-1", headers=AUTH).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                "/approvals/apr-1/decision", headers=AUTH, json={"decision": "approve"}
            ).status_code,
            404,
        )


if __name__ == "__main__":
    unittest.main()