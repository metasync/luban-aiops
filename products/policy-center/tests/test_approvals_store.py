"""Store-level tests for the R-2 approval lifecycle (SPEC-089 R-2).

Pins the SPEC-087-hardened semantics on both backends: create-dedupe on the
idempotency key, claim-once decide (TTL-guarded), claim-once expiry, the
truthful outcome of a racing approve/sweep, and the Postgres SQL shape via a
fake driver (the house confirmation_records pattern). The packaged migration
must stay byte-identical to the canonical shared-contracts copy.
"""

from __future__ import annotations

import pathlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import jsonschema
import yaml

from policy_center.core.config import PolicyCenterSettings
from policy_center.services import approvals

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
CANONICAL_SQL = (
    REPO_ROOT / "shared/shared-contracts/sql/policy-center-approvals-v1.sql"
)
PACKAGED_SQL = (
    REPO_ROOT
    / "products/policy-center/src/policy_center/contracts/policy-center-approvals-v1.sql"
)


def _payload(**overrides) -> dict:
    payload = {
        "tool": "ci.deploy",
        "requested_by": "agent:ci-bot",
        "idempotency_key": "key-1",
        "policy_matched_rule": "require-approval-luban-ci-mutate",
    }
    payload.update(overrides)
    return payload


def _past(record: dict) -> None:
    """Force a record past its TTL (memory backend test seam)."""
    record["expires_at"] = approvals._iso(
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )


class MemoryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = approvals.InMemoryApprovalStore()

    def _create(self, **overrides) -> dict:
        return self.store.create(approvals.new_record(_payload(**overrides), 3600))

    def test_create_returns_pending_with_ttl(self) -> None:
        record = self._create()
        self.assertEqual(record["status"], "pending")
        created = approvals._parse_iso(record["created_at"])
        expires = approvals._parse_iso(record["expires_at"])
        self.assertEqual((expires - created).total_seconds(), 3600)

    def test_dedupe_returns_same_id_even_with_different_payload(self) -> None:
        first = self._create()
        second = self._create(tool="other.tool", requested_by="someone.else")
        self.assertEqual(first["approval_id"], second["approval_id"])
        # The winner's record is authoritative — never re-created.
        self.assertEqual(second["tool"], "ci.deploy")

    def test_distinct_keys_create_distinct_approvals(self) -> None:
        first = self._create()
        second = self._create(idempotency_key="key-2")
        self.assertNotEqual(first["approval_id"], second["approval_id"])

    def test_get_unknown_is_none(self) -> None:
        self.assertIsNone(self.store.get("apr-unknown"))

    def test_decide_claim_once(self) -> None:
        record = self._create()
        claimed = self.store.claim_decision(
            record["approval_id"], status="approved", approver="bob", reason="ok"
        )
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["status"], "approved")
        self.assertEqual(claimed["approver"], "bob")
        self.assertIsNotNone(claimed["decided_at"])
        # The loser's claim finds no pending row — the outcome is irrevocable.
        self.assertIsNone(
            self.store.claim_decision(
                record["approval_id"], status="denied", approver="carol", reason=None
            )
        )
        self.assertEqual(self.store.get(record["approval_id"])["status"], "approved")

    def test_decide_claim_refuses_past_ttl_pending(self) -> None:
        record = self._create()
        _past(self.store._by_id[record["approval_id"]])
        self.assertIsNone(
            self.store.claim_decision(
                record["approval_id"], status="approved", approver="bob", reason=None
            )
        )

    def test_expiry_claim_once_and_sweep(self) -> None:
        stale = self._create()
        fresh = self._create(idempotency_key="key-2")
        _past(self.store._by_id[stale["approval_id"]])
        self.assertEqual(self.store.expire_stale_pending(), [stale["approval_id"]])
        closed = self.store.get(stale["approval_id"])
        self.assertEqual(closed["status"], "expired")
        self.assertIsNotNone(closed["decided_at"])
        self.assertEqual(self.store.get(fresh["approval_id"])["status"], "pending")
        # A second sweep finds nothing; an expiry claim on a settled row is None.
        self.assertEqual(self.store.expire_stale_pending(), [])
        self.assertIsNone(self.store.claim_expired(stale["approval_id"]))

    def test_racing_approve_and_expiry_resolve_to_one_outcome(self) -> None:
        record = self._create()
        _past(self.store._by_id[record["approval_id"]])
        # Expiry wins the claim first — the late approve must not overwrite it.
        self.assertIsNotNone(self.store.claim_expired(record["approval_id"]))
        self.assertIsNone(
            self.store.claim_decision(
                record["approval_id"], status="approved", approver="bob", reason=None
            )
        )
        self.assertEqual(self.store.get(record["approval_id"])["status"], "expired")

    def test_approve_before_ttl_then_expiry_claim_is_noop(self) -> None:
        record = self._create()
        self.store.claim_decision(
            record["approval_id"], status="approved", approver="bob", reason=None
        )
        _past(self.store._by_id[record["approval_id"]])
        # Never a false expired over an approved.
        self.assertIsNone(self.store.claim_expired(record["approval_id"]))
        self.assertEqual(self.store.expire_stale_pending(), [])
        self.assertEqual(self.store.get(record["approval_id"])["status"], "approved")


class SerializationTests(unittest.TestCase):
    def test_pending_and_settled_records_validate_against_schema(self) -> None:
        schema = approvals_schema()
        store = approvals.InMemoryApprovalStore()
        record = store.create(approvals.new_record(_payload(), 3600))
        jsonschema.validate(approvals.serialize(record), schema)
        claimed = store.claim_decision(
            record["approval_id"], status="denied", approver="bob", reason="no"
        )
        payload = approvals.serialize(claimed)
        jsonschema.validate(payload, schema)
        self.assertEqual(payload["approver"], "bob")
        self.assertEqual(payload["reason"], "no")

    def test_none_optionals_are_omitted_not_nulled(self) -> None:
        record = approvals.new_record(
            {"tool": "t", "requested_by": "r", "idempotency_key": "k"}, 3600
        )
        payload = approvals.serialize(record)
        for name in ("target", "on_behalf_of", "reason", "approver", "decided_at"):
            self.assertNotIn(name, payload)

    def test_target_none_subfields_are_stripped(self) -> None:
        record = approvals.new_record(
            _payload(target={"project": "p", "environment": None, "cluster": None}),
            3600,
        )
        payload = approvals.serialize(record)
        self.assertEqual(payload["target"], {"project": "p"})
        jsonschema.validate(payload, approvals_schema())


def approvals_schema() -> dict:
    import json

    path = REPO_ROOT / "shared/shared-contracts/schemas/approval.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


class _FakeCursor:
    def __init__(self, log: list, rows: list) -> None:
        self._log = log
        self._rows = rows

    def execute(self, sql, params=None):
        self._log.append((sql, params))

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self, log: list, rows: list) -> None:
        self._log = log
        self._rows = rows
        self.committed = False

    def cursor(self):
        return _FakeCursor(self._log, self._rows)

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _row_for(record: dict) -> tuple:
    return (
        record["approval_id"],
        record["idempotency_key"],
        record["status"],
        record["tool"],
        record.get("target"),
        record["requested_by"],
        record.get("on_behalf_of"),
        record.get("reason"),
        record.get("approver"),
        record.get("policy_matched_rule"),
        datetime.now(timezone.utc),
        datetime.now(timezone.utc) + timedelta(seconds=3600),
        None,
    )


class PostgresSqlShapeTests(unittest.TestCase):
    """The SQL is the contract on the deployed backend — pin its guards."""

    def _store(self, rows: list | None = None):
        log: list = []
        rows = rows if rows is not None else []
        store = approvals.PostgresApprovalStore(
            db_url="postgresql://fake", connect=lambda: _FakeConn(log, rows)
        )
        return store, log

    def test_create_inserts_or_returns_on_unique_key(self) -> None:
        record = approvals.new_record(_payload(), 3600)
        store, log = self._store(rows=[_row_for(record)])
        store.create(record)
        insert_sql, _ = log[0]
        self.assertIn("ON CONFLICT (idempotency_key) DO NOTHING", insert_sql)
        select_sql, params = log[1]
        self.assertIn("WHERE idempotency_key =", select_sql)
        self.assertEqual(params["idempotency_key"], "key-1")

    def test_decide_claim_is_conditional_and_ttl_guarded(self) -> None:
        store, log = self._store()
        store.claim_decision("apr-1", status="approved", approver="bob", reason=None)
        sql, _ = log[0]
        self.assertIn("AND status = 'pending'", sql)
        self.assertIn("AND expires_at > now()", sql)
        self.assertIn("RETURNING", sql)

    def test_expiry_claim_inverts_the_ttl_guard(self) -> None:
        store, log = self._store()
        store.claim_expired("apr-1")
        sql, _ = log[0]
        self.assertIn("AND status = 'pending'", sql)
        self.assertIn("AND expires_at <= now()", sql)

    def test_initialize_applies_migration_and_sweeps(self) -> None:
        store, log = self._store()
        store.initialize()
        ddl, _ = log[0]
        self.assertIn("CREATE TABLE IF NOT EXISTS policy_center_approvals", ddl)
        self.assertIn("idempotency_key     TEXT NOT NULL UNIQUE", ddl)
        sweep_sql, _ = log[1]
        self.assertIn("WHERE status = 'pending'", sweep_sql)
        self.assertIn("AND expires_at <= now()", sweep_sql)

    def test_driver_failure_is_fail_closed_not_memory_fallback(self) -> None:
        from contextlib import contextmanager

        @contextmanager
        def broken_connect():
            raise RuntimeError("connection refused")
            yield  # pragma: no cover

        store = approvals.PostgresApprovalStore(
            db_url="postgresql://fake", connect=broken_connect
        )
        with self.assertRaises(approvals.ApprovalStoreUnavailable):
            store.get("apr-1")
        with self.assertRaises(approvals.ApprovalStoreUnavailable):
            store.initialize()

    def test_factory_raises_on_unavailable_postgres(self) -> None:
        approvals.reset_approval_store()
        settings = PolicyCenterSettings(
            store_backend="postgres", db_url="postgresql://fake"
        )
        with mock.patch.object(
            approvals.PostgresApprovalStore,
            "initialize",
            side_effect=approvals.ApprovalStoreUnavailable("down"),
        ):
            with self.assertRaises(approvals.ApprovalStoreUnavailable):
                approvals.get_approval_store(settings)
        approvals.reset_approval_store()


class MigrationParityTests(unittest.TestCase):
    def test_packaged_migration_is_byte_identical_to_canonical(self) -> None:
        self.assertEqual(
            PACKAGED_SQL.read_bytes(), CANONICAL_SQL.read_bytes()
        )

    def test_canonical_migration_parses_as_expected_table(self) -> None:
        text = CANONICAL_SQL.read_text(encoding="utf-8")
        self.assertIn("policy_center_approvals", text)
        self.assertIn("UNIQUE", text)
        # Additive-only: no destructive statement may ride this migration.
        upper = text.upper()
        for forbidden in ("DROP TABLE", "DROP COLUMN", "TRUNCATE", "DELETE FROM"):
            self.assertNotIn(forbidden, upper)


class OrchestrationTests(unittest.TestCase):
    """Service-level lifecycle on the memory backend (no HTTP)."""

    def setUp(self) -> None:
        approvals.reset_approval_store()
        policy_engine_reset()
        self.settings = PolicyCenterSettings(enabled=True, machine_token="t")
        self.store = approvals.InMemoryApprovalStore()

    def tearDown(self) -> None:
        approvals.reset_approval_store()
        policy_engine_reset()

    def _identity(self, username="bob", roles=("approver",)):
        from policy_center.services.identity_auth import IdentityContext

        return IdentityContext(
            subject=username, username=username, roles=list(roles)
        )

    def test_lookup_unknown_raises_not_found(self) -> None:
        with self.assertRaises(approvals.ApprovalNotFound):
            approvals.lookup_approval(self.store, "apr-unknown")

    def test_lookup_lazily_reconciles_expiry(self) -> None:
        handle = approvals.create_approval(self.settings, self.store, _payload())
        _past(self.store._by_id[handle["approval_id"]])
        looked_up = approvals.lookup_approval(self.store, handle["approval_id"])
        self.assertEqual(looked_up["status"], "expired")

    def test_decide_settled_raises_truthful_conflict(self) -> None:
        handle = approvals.create_approval(self.settings, self.store, _payload())
        approvals.decide_approval(
            self.settings, self.store, handle["approval_id"], self._identity(), "approve"
        )
        # Force the TTL past — the conflict must still say approved.
        _past(self.store._by_id[handle["approval_id"]])
        with self.assertRaises(approvals.ApprovalConflict) as ctx:
            approvals.decide_approval(
                self.settings,
                self.store,
                handle["approval_id"],
                self._identity("carol"),
                "deny",
            )
        self.assertEqual(ctx.exception.record["status"], "approved")
        self.assertEqual(ctx.exception.record["approver"], "bob")

    def test_decide_past_ttl_pending_reports_expired_conflict(self) -> None:
        handle = approvals.create_approval(self.settings, self.store, _payload())
        _past(self.store._by_id[handle["approval_id"]])
        with self.assertRaises(approvals.ApprovalConflict) as ctx:
            approvals.decide_approval(
                self.settings,
                self.store,
                handle["approval_id"],
                self._identity(),
                "approve",
            )
        self.assertEqual(ctx.exception.record["status"], "expired")

    def test_unresolvable_rule_fails_closed(self) -> None:
        for rule in (None, "no-such-rule"):
            handle = approvals.create_approval(
                self.settings,
                self.store,
                _payload(idempotency_key=f"k-{rule}", policy_matched_rule=rule),
            )
            with self.assertRaises(approvals.ApprovalForbidden) as ctx:
                approvals.decide_approval(
                    self.settings,
                    self.store,
                    handle["approval_id"],
                    self._identity(),
                    "approve",
                )
            self.assertEqual(ctx.exception.reason, "approval_rule_unavailable")

    def test_forbidden_decider_does_not_consume_the_claim(self) -> None:
        handle = approvals.create_approval(
            self.settings, self.store, _payload(requested_by="bob")
        )
        with self.assertRaises(approvals.ApprovalForbidden):
            approvals.decide_approval(
                self.settings,
                self.store,
                handle["approval_id"],
                self._identity("bob"),
                "approve",
            )
        granted = approvals.decide_approval(
            self.settings,
            self.store,
            handle["approval_id"],
            self._identity("carol"),
            "approve",
        )
        self.assertEqual(granted["status"], "approved")

    def test_on_behalf_of_counts_as_self(self) -> None:
        handle = approvals.create_approval(
            self.settings,
            self.store,
            _payload(requested_by="agent:ci-bot", on_behalf_of="bob"),
        )
        with self.assertRaises(approvals.ApprovalForbidden) as ctx:
            approvals.decide_approval(
                self.settings,
                self.store,
                handle["approval_id"],
                self._identity("bob"),
                "approve",
            )
        self.assertEqual(ctx.exception.reason, "self_approval_forbidden")

    def test_lost_claim_answers_the_truthful_record(self) -> None:
        handle = approvals.create_approval(self.settings, self.store, _payload())
        original_claim = self.store.claim_decision

        def racing_claim(*args, **kwargs):
            # A racing decide wins the claim inside our call window; our
            # claim then finds no pending row and returns None.
            original_claim(
                handle["approval_id"],
                status="denied",
                approver="carol",
                reason=None,
            )
            return None

        with mock.patch.object(
            self.store, "claim_decision", side_effect=racing_claim
        ):
            with self.assertRaises(approvals.ApprovalConflict) as ctx:
                approvals.decide_approval(
                    self.settings,
                    self.store,
                    handle["approval_id"],
                    self._identity(),
                    "approve",
                )
        self.assertEqual(ctx.exception.record["status"], "denied")
        self.assertEqual(ctx.exception.record["approver"], "carol")


def policy_engine_reset() -> None:
    from policy_center.services import policy_engine

    policy_engine.reset_policy_state()


class BundleOverrideTests(unittest.TestCase):
    """OQ-4/SPEC-030 tier semantics via a modified canonical bundle copy."""

    def setUp(self) -> None:
        approvals.reset_approval_store()
        policy_engine_reset()
        self.store = approvals.InMemoryApprovalStore()

    def tearDown(self) -> None:
        approvals.reset_approval_store()
        policy_engine_reset()

    def _settings_with_rule_override(self, tmpdir, **approval_overrides):
        canonical = (
            REPO_ROOT / "shared/shared-contracts/policies/policy-default.yaml"
        )
        bundle = yaml.safe_load(canonical.read_text(encoding="utf-8"))
        for rule in bundle["rules"]:
            if rule["id"] == "require-approval-luban-ci-mutate":
                rule["decision"]["approval"].update(approval_overrides)
        path = pathlib.Path(tmpdir) / "bundle.yaml"
        path.write_text(yaml.safe_dump(bundle), encoding="utf-8")
        return PolicyCenterSettings(
            enabled=True, machine_token="t", policy_path=str(path)
        )

    def _decide(self, settings, handle, username="bob"):
        from policy_center.services.identity_auth import IdentityContext

        return approvals.decide_approval(
            settings,
            self.store,
            handle["approval_id"],
            IdentityContext(subject=username, username=username, roles=["approver"]),
            "approve",
        )

    def test_tier_2_forbids_self_approval_by_default(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = self._settings_with_rule_override(tmpdir)
            handle = approvals.create_approval(
                settings, self.store, _payload(requested_by="bob")
            )
            with self.assertRaises(approvals.ApprovalForbidden) as ctx:
                self._decide(settings, handle, "bob")
            self.assertEqual(ctx.exception.reason, "self_approval_forbidden")

    def test_explicit_allow_self_approval_overrides_tier_default(self) -> None:
        import tempfile

        # SPEC-030: tier_2 can never allow self-approval (the engine rejects
        # that authoring at load); the override direction that exists is
        # tier_1 with an explicit allow_self_approval: false.
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = self._settings_with_rule_override(
                tmpdir, tier="tier_1", allow_self_approval=False
            )
            handle = approvals.create_approval(
                settings, self.store, _payload(requested_by="bob")
            )
            with self.assertRaises(approvals.ApprovalForbidden) as ctx:
                self._decide(settings, handle, "bob")
            self.assertEqual(ctx.exception.reason, "self_approval_forbidden")

    def test_tier_2_with_allow_self_approval_true_fails_bundle_load(self) -> None:
        import tempfile

        from policy_center.services import policy_engine

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = self._settings_with_rule_override(
                tmpdir, allow_self_approval=True
            )
            with self.assertRaises(policy_engine.PolicyLoadError):
                policy_engine.load_bundle(settings)

    def test_tier_1_allows_self_approval(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = self._settings_with_rule_override(tmpdir, tier="tier_1")
            handle = approvals.create_approval(
                settings, self.store, _payload(requested_by="bob")
            )
            granted = self._decide(settings, handle, "bob")
            self.assertEqual(granted["status"], "approved")


if __name__ == "__main__":
    unittest.main()