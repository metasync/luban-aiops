"""Inbox tests for the approval list surface (SPEC-090 R-1/R-2).

The list route is human-authenticated like decide (the machine token is
never accepted), the envelope validates against approval-inbox.schema.json
with items exactly the delivered approval field set, and the expiry sweep
runs before listing — a past-TTL pending settles into history as expired,
never shown as live. Backend parity: the in-memory store is behaviorally
tested; the Postgres store's list SQL shape is pinned with the fake driver.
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
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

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


def _registry() -> Registry:
    approval = _schema("approval.schema.json")
    return Registry().with_resource(
        approval["$id"], Resource.from_contents(approval, DRAFT202012)
    )


def _validate_envelope(payload: dict) -> None:
    jsonschema.validate(
        payload, _schema("approval-inbox.schema.json"), registry=_registry()
    )


def _identity(username="bob", roles=("approver",)) -> IdentityContext:
    return IdentityContext(subject=username, username=username, roles=list(roles))


def _stamped(record: dict[str, object], seconds_ago: int) -> dict[str, object]:
    """Backdate created_at (and shift expires_at) for deterministic ordering."""
    created = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    record["created_at"] = approvals._iso(created)
    record["expires_at"] = approvals._iso(created + timedelta(seconds=3600))
    return record


def _payload(**overrides) -> dict:
    payload = {
        "tool": "ci.deploy",
        "requested_by": "agent:ci-bot",
        "idempotency_key": "key-1",
        "policy_matched_rule": RULE,
    }
    payload.update(overrides)
    return payload


class MemoryListTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = approvals.InMemoryApprovalStore()

    def _create(self, key: str, seconds_ago: int) -> dict:
        record = _stamped(approvals.new_record(_payload(idempotency_key=key), 3600), seconds_ago)
        return self.store.create(record)

    def test_pending_excludes_settled_and_past_ttl(self) -> None:
        live = self._create("k-live", 10)
        settled = self._create("k-settled", 20)
        stale = self._create("k-stale", 30)
        self.store.claim_decision(
            settled["approval_id"], status="approved", approver="bob", reason=None
        )
        self.store._by_id[stale["approval_id"]]["expires_at"] = approvals._iso(
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        pending = self.store.list_pending()
        self.assertEqual([r["approval_id"] for r in pending], [live["approval_id"]])

    def test_history_newest_first_with_pagination_math(self) -> None:
        ids = []
        for index, age in enumerate((30, 10, 20)):
            record = self._create(f"k-{index}", age)
            self.store.claim_decision(
                record["approval_id"], status="denied", approver="bob", reason=None
            )
            ids.append(record["approval_id"])
        history = self.store.list_history(10, 0)
        # ages 10, 20, 30 → ids[1], ids[2], ids[0] newest-first
        self.assertEqual([r["approval_id"] for r in history], [ids[1], ids[2], ids[0]])
        page = self.store.list_history(1, 1)
        self.assertEqual([r["approval_id"] for r in page], [ids[2]])
        self.assertEqual(self.store.count_history(), 3)

    def test_list_inbox_sweeps_before_listing(self) -> None:
        live = self._create("k-live", 10)
        stale = self._create("k-stale", 20)
        self.store._by_id[stale["approval_id"]]["expires_at"] = approvals._iso(
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        inbox = approvals.list_inbox(self.store, 10, 0)
        self.assertEqual(
            [r["approval_id"] for r in inbox["pending"]], [live["approval_id"]]
        )
        self.assertEqual(inbox["history_total"], 1)
        self.assertEqual(inbox["history"][0]["status"], "expired")
        _validate_envelope(inbox)


class PostgresListSqlShapeTests(unittest.TestCase):
    def _store(self, rows: list | None = None, one: tuple | None = None):
        log: list = []

        class _Cur:
            def execute(self, sql, params=None):
                log.append((sql, params))

            def fetchall(self):
                return rows or []

            def fetchone(self):
                return one

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class _Conn:
            def cursor(self):
                return _Cur()

            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return (
            approvals.PostgresApprovalStore(
                db_url="postgresql://fake", connect=lambda: _Conn()
            ),
            log,
        )

    def test_list_pending_guards_the_ttl(self) -> None:
        store, log = self._store()
        store.list_pending()
        sql, _ = log[0]
        self.assertIn("status = 'pending'", sql)
        self.assertIn("expires_at > now()", sql)
        self.assertIn("ORDER BY created_at DESC", sql)

    def test_list_history_paginates_settled_only(self) -> None:
        store, log = self._store()
        store.list_history(5, 10)
        sql, params = log[0]
        self.assertIn("status <> 'pending'", sql)
        self.assertIn("LIMIT %(limit)s OFFSET %(offset)s", sql)
        self.assertEqual(params, {"limit": 5, "offset": 10})

    def test_count_history_counts_settled_only(self) -> None:
        store, log = self._store(one=(7,))
        self.assertEqual(store.count_history(), 7)
        sql, _ = log[0]
        self.assertIn("count(*)", sql)
        self.assertIn("status <> 'pending'", sql)

    def test_list_failures_fail_closed(self) -> None:
        def _boom():
            raise RuntimeError("driver down")
            yield  # pragma: no cover

        store = approvals.PostgresApprovalStore(
            db_url="postgresql://fake", connect=_boom
        )
        with self.assertRaises(approvals.ApprovalStoreUnavailable):
            store.list_pending()
        with self.assertRaises(approvals.ApprovalStoreUnavailable):
            store.list_history(10, 0)
        with self.assertRaises(approvals.ApprovalStoreUnavailable):
            store.count_history()


class InboxRouteTestBase(unittest.TestCase):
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

    def _create(self, key: str) -> dict:
        response = self.client.post(
            "/approvals", headers=AUTH, json=_payload(idempotency_key=key)
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _decide(self, approval_id: str, decision: str = "approve") -> None:
        with mock.patch.object(
            identity_auth, "verify_token", return_value=_identity()
        ):
            response = self.client.post(
                f"/approvals/{approval_id}/decision",
                headers=HUMAN_AUTH,
                json={"decision": decision},
            )
        self.assertEqual(response.status_code, 200)

    def _list(self, **params):
        with mock.patch.object(
            identity_auth, "verify_token", return_value=_identity()
        ):
            return self.client.get("/approvals", headers=HUMAN_AUTH, params=params)


class InboxRouteTests(InboxRouteTestBase):
    def test_list_rejects_the_machine_token_before_store_access(self) -> None:
        with mock.patch.object(
            approvals, "get_approval_store", side_effect=AssertionError("store touched")
        ):
            response = self.client.get("/approvals", headers=AUTH)
        self.assertEqual(response.status_code, 401)

    def test_list_without_token_is_401(self) -> None:
        response = self.client.get("/approvals")
        self.assertEqual(response.status_code, 401)

    def test_list_envelope_validates_and_items_match_serialize(self) -> None:
        first = self._create("k-1")
        second = self._create("k-2")
        response = self._list()
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        _validate_envelope(payload)
        self.assertEqual(
            sorted(r["approval_id"] for r in payload["pending"]),
            sorted([first["approval_id"], second["approval_id"]]),
        )
        self.assertEqual(payload["history"], [])
        self.assertEqual(payload["history_total"], 0)
        # Items are exactly the delivered approval field set.
        for item in payload["pending"]:
            jsonschema.validate(item, _schema("approval.schema.json"))

    def test_past_ttl_pending_is_swept_into_history_not_shown_live(self) -> None:
        handle = self._create("k-stale")
        store = approvals.get_approval_store(get_settings())
        store._by_id[handle["approval_id"]]["expires_at"] = approvals._iso(
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        response = self._list()
        payload = response.json()
        self.assertEqual(payload["pending"], [])
        self.assertEqual(payload["history_total"], 1)
        self.assertEqual(payload["history"][0]["status"], "expired")
        _validate_envelope(payload)

    def test_settled_approvals_page_newest_first(self) -> None:
        ids = []
        for index in range(3):
            handle = self._create(f"k-{index}")
            self._decide(handle["approval_id"], "deny" if index else "approve")
            ids.append(handle["approval_id"])
        response = self._list(history_limit=1, history_offset=1)
        payload = response.json()
        self.assertEqual(payload["pending"], [])
        self.assertEqual(payload["history_total"], 3)
        self.assertEqual(len(payload["history"]), 1)
        full = self._list().json()
        # Newest-first with the documented deterministic tie-break: the
        # three records share a created_at second, so approval_id DESC
        # decides the order (mirrors both store backends).
        self.assertEqual(
            [r["approval_id"] for r in full["history"]],
            sorted(ids, reverse=True),
        )

    def test_pagination_bounds_are_rejected(self) -> None:
        # The app's honest-400 handler normalizes FastAPI validation
        # errors — out-of-bound pagination is a rejected request, not a
        # fabricated page.
        self.assertEqual(self._list(history_limit=0).status_code, 400)
        self.assertEqual(self._list(history_limit=51).status_code, 400)
        self.assertEqual(self._list(history_offset=-1).status_code, 400)

    def test_unavailable_store_is_503_never_an_empty_inbox(self) -> None:
        with mock.patch.object(
            approvals,
            "get_approval_store",
            side_effect=approvals.ApprovalStoreUnavailable("down"),
        ):
            response = self._list()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"]["reason"], "approval_store_unavailable"
        )


if __name__ == "__main__":
    unittest.main()
