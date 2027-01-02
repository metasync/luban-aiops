"""Policy-center approval inbox proxy tests (SPEC-090 R-3/R-4).

Validates the gateway-side gates for the two policy-approvals proxy routes:
per-action policy enforcement (policy_approvals:list / policy_approvals:
decide), the caller's *own* human bearer forwarded unchanged (never a minted
machine credential — ratified OQ-3), 503 when policy-center is unconfigured,
and upstream error mapping (502 on transport/5xx, 4xx passed through
verbatim including the decision 409 already_resolved detail and 403 reason).
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from platform_gateway.app import create_app
from platform_gateway.core.config import PlatformGatewaySettings, get_settings
from platform_gateway.schemas.api import IdentityContext
from platform_gateway.services.policy_engine import reset_policy_state

INBOX_PAYLOAD = {
    "pending": [{"approval_id": "apr-1", "status": "pending"}],
    "history": [{"approval_id": "apr-0", "status": "approved"}],
    "history_total": 1,
}

CONFLICT_DETAIL = {
    "reason": "already_resolved",
    "status": "denied",
    "approver": "someone.else",
    "decided_at": "2027-01-02T00:00:00Z",
}


def _identity(role: str) -> IdentityContext:
    return IdentityContext(
        subject=f"user-{role}", username=f"{role}.user", roles=[role]
    )


class _FakeResponse:
    def __init__(self, status_code: int, payload) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeAsyncClient:
    """Stand-in for httpx.AsyncClient capturing the proxied calls."""

    def __init__(self, response=None, raise_exc=None) -> None:
        self._response = response
        self._raise = raise_exc
        self.calls: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> bool:
        return False

    async def get(self, url, params=None, headers=None):
        self.calls.append({"method": "GET", "url": url, "params": params, "headers": headers})
        if self._raise is not None:
            raise self._raise
        return self._response

    async def post(self, url, json=None, headers=None):
        self.calls.append({"method": "POST", "url": url, "json": json, "headers": headers})
        if self._raise is not None:
            raise self._raise
        return self._response


def _settings(**overrides) -> PlatformGatewaySettings:
    defaults = dict(require_auth=True, policy_center_url="http://policy-center:8000")
    defaults.update(overrides)
    return PlatformGatewaySettings(**defaults)


class PolicyApprovalsProxyBase(unittest.TestCase):
    def setUp(self) -> None:
        reset_policy_state()
        self.app = create_app()
        self._use_settings(_settings())
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        reset_policy_state()

    def _use_settings(self, settings: PlatformGatewaySettings) -> None:
        self.app.dependency_overrides[get_settings] = lambda: settings

    def _patch_identity(self, role: str):
        identity = _identity(role)

        async def fake_identity(settings, request, request_id):
            return identity

        return patch(
            "platform_gateway.api.routes.policy_approvals.resolve_request_identity",
            fake_identity,
        )

    def _patch_httpx(self, fake: _FakeAsyncClient):
        return patch(
            "platform_gateway.services.policy_center_client.httpx.AsyncClient",
            return_value=fake,
        )


class InboxProxyTests(PolicyApprovalsProxyBase):
    def _get(self, fake, role="approver", **query):
        with self._patch_identity(role), self._patch_httpx(fake):
            return self.client.get(
                "/api/v1/policy-approvals/inbox",
                headers={"authorization": "Bearer human-session-token"},
                params=query,
            )

    def test_approver_inbox_proxied_with_own_bearer_unchanged(self) -> None:
        fake = _FakeAsyncClient(response=_FakeResponse(200, INBOX_PAYLOAD))
        response = self._get(fake, history_limit=5, history_offset=2)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), INBOX_PAYLOAD)
        call = fake.calls[0]
        self.assertEqual(call["url"], "http://policy-center:8000/approvals")
        self.assertEqual(call["params"], {"history_limit": 5, "history_offset": 2})
        # The caller's OWN human bearer is forwarded verbatim — no delegated
        # token is minted for this hop (ratified OQ-3).
        self.assertEqual(call["headers"]["authorization"], "Bearer human-session-token")
        self.assertIn("x-request-id", call["headers"])

    def test_ungranted_role_denied_before_upstream(self) -> None:
        fake = _FakeAsyncClient(response=_FakeResponse(200, INBOX_PAYLOAD))
        response = self._get(fake, role="operator")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(fake.calls, [])

    def test_unconfigured_policy_center_is_503(self) -> None:
        self._use_settings(_settings(policy_center_url=""))
        fake = _FakeAsyncClient(response=_FakeResponse(200, INBOX_PAYLOAD))
        response = self._get(fake)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(fake.calls, [])

    def test_transport_and_5xx_map_to_502(self) -> None:
        for fake in (
            _FakeAsyncClient(raise_exc=httpx.ConnectError("boom")),
            _FakeAsyncClient(response=_FakeResponse(500, {"detail": "internal"})),
        ):
            self.assertEqual(self._get(fake).status_code, 502)

    def test_upstream_4xx_passes_through_verbatim(self) -> None:
        fake = _FakeAsyncClient(response=_FakeResponse(403, {"detail": "denied by policy"}))
        response = self._get(fake)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "denied by policy"})


class DecisionProxyTests(PolicyApprovalsProxyBase):
    def _decide(self, fake, role="approver", body=None):
        with self._patch_identity(role), self._patch_httpx(fake):
            return self.client.post(
                "/api/v1/policy-approvals/apr-1/decision",
                headers={"authorization": "Bearer human-session-token"},
                json=body if body is not None else {"decision": "approve", "reason": "ok"},
            )

    def test_decision_proxied_with_own_bearer_and_body(self) -> None:
        fake = _FakeAsyncClient(response=_FakeResponse(200, {"approval_id": "apr-1", "status": "approved"}))
        response = self._decide(fake)
        self.assertEqual(response.status_code, 200)
        call = fake.calls[0]
        self.assertEqual(call["url"], "http://policy-center:8000/approvals/apr-1/decision")
        self.assertEqual(call["json"], {"decision": "approve", "reason": "ok"})
        self.assertEqual(call["headers"]["authorization"], "Bearer human-session-token")

    def test_conflict_409_detail_passes_through_verbatim(self) -> None:
        fake = _FakeAsyncClient(response=_FakeResponse(409, {"detail": CONFLICT_DETAIL}))
        response = self._decide(fake)
        self.assertEqual(response.status_code, 409)
        # The winner's truthful outcome reaches the portal unchanged so it can
        # render the real resolution rather than a generic error (SPEC-087).
        self.assertEqual(response.json(), {"detail": CONFLICT_DETAIL})

    def test_ungranted_role_denied_before_upstream(self) -> None:
        fake = _FakeAsyncClient(response=_FakeResponse(200, {}))
        response = self._decide(fake, role="developer")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(fake.calls, [])

    def test_transport_and_5xx_map_to_502(self) -> None:
        for fake in (
            _FakeAsyncClient(raise_exc=httpx.ConnectError("boom")),
            _FakeAsyncClient(response=_FakeResponse(503, {"detail": "degraded"})),
        ):
            self.assertEqual(self._decide(fake).status_code, 502)

    def test_crafted_approval_id_is_quoted_into_upstream_path(self) -> None:
        # A percent-encoded ?/# decodes into the path parameter; the client
        # must re-quote it so the upstream path/query cannot be shifted
        # (agent_client quote precedent, post-release review L-1).
        fake = _FakeAsyncClient(response=_FakeResponse(200, {"approval_id": "apr-1", "status": "approved"}))
        with self._patch_identity("approver"), self._patch_httpx(fake):
            response = self.client.post(
                "/api/v1/policy-approvals/apr-1%3Fx%3Dy%23z/decision",
                headers={"authorization": "Bearer human-session-token"},
                json={"decision": "approve"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            fake.calls[0]["url"],
            "http://policy-center:8000/approvals/apr-1%3Fx%3Dy%23z/decision",
        )

    def test_upstream_redirect_maps_to_502_not_500(self) -> None:
        # follow_redirects=False: a 3xx with an empty body must take the
        # honest 502 outage mapping, never fall through to .json() (L-1).
        class _EmptyBodyResponse(_FakeResponse):
            def json(self):
                raise ValueError("empty body")

        fake = _FakeAsyncClient(response=_EmptyBodyResponse(307, None))
        response = self._decide(fake)
        self.assertEqual(response.status_code, 502)


if __name__ == "__main__":
    unittest.main()
