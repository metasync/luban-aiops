"""SPEC-031 R-1/R-2/R-3/R-4: durable confirmation records, cards, inbox.

Covers the confirmation record store (in-memory semantics, Postgres SQL
shape via a fake driver, factory backend selection), the kernel-facing
surfaces (session-detail cards, pending-confirmation fallback), the
approver inbox endpoint, and the race-resilient already_resolved
semantics on the confirm route.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from agent_service.api.v2.routes import chat_confirm
from agent_service.app import create_app
from agent_service.schemas.v2 import AgentChatConfirmRequest
from agent_service.services.confirmation_records import (
    CONFIRMATION_RECORD_STORE,
    HISTORY_WINDOW_DAYS,
    INBOX_LIMIT,
    PER_SESSION_CAP,
    InMemoryConfirmationRecordStore,
    PostgresConfirmationRecordStore,
    build_confirmation_record_store,
    make_record,
)
from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY


def _iso(stamp: datetime) -> str:
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _record(
    confirm_id: str,
    session_id: str = "ses-1",
    owner: str = "alice",
    parked_at: datetime | None = None,
    turn_index: int | None = None,
    flow_summary: dict | None = None,
    approval_kind: str | None = None,
    message: str | None = None,
    park_kind: str = "confirmation",
    questions: list | None = None,
    plan_id: str | None = None,
    step_index: int | None = None,
    step_count: int | None = None,
    plan_summary: str | None = None,
) -> dict:
    record = make_record(
        confirm_id,
        session_id,
        owner,
        [{"call_id": "call-1", "tool_name": "k8s.restart_service"}],
        "tools:mutate",
        turn_index=turn_index,
        flow_summary=flow_summary,
        approval_kind=approval_kind,
        message=message,
        park_kind=park_kind,
        questions=questions,
        plan_id=plan_id,
        step_index=step_index,
        step_count=step_count,
        plan_summary=plan_summary,
    )
    if parked_at is not None:
        record["parked_at"] = _iso(parked_at)
    return record


@pytest.fixture(autouse=True)
def _clean_state():
    CONFIRMATION_REGISTRY._by_session.clear()
    records = getattr(CONFIRMATION_RECORD_STORE, "_by_confirm_id", None)
    if records is not None:
        records.clear()
    yield
    CONFIRMATION_REGISTRY._by_session.clear()
    if records is not None:
        records.clear()


# --- In-memory store semantics ---


class TestInMemoryStore:
    def test_save_and_load_for_session_ordered_by_parked_at(self) -> None:
        store = InMemoryConfirmationRecordStore()
        base = datetime.now(timezone.utc)
        store.save_parked(_record("cf-2", parked_at=base))
        store.save_parked(_record("cf-1", parked_at=base - timedelta(minutes=5)))
        rows = store.load_for_session("ses-1")
        assert [row["confirm_id"] for row in rows] == ["cf-1", "cf-2"]

    def test_save_and_load_round_trips_turn_index(self) -> None:
        """SPEC-033 R-1: the parking turn ordinal survives the store."""
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1", turn_index=4))
        store.save_parked(_record("cf-2"))
        rows = store.load_for_session("ses-1")
        assert rows[0]["turn_index"] == 4
        assert rows[1]["turn_index"] is None
        assert store.load_pending_for_session("ses-1")["turn_index"] is None

    def test_save_and_load_round_trips_flow_summary(self) -> None:
        """SPEC-051 R-6: the card-level browser-flow headline survives the
        store so the inbox and session detail replay the same workflow
        framing; a non-browser (or pre-spec) card round-trips None."""
        store = InMemoryConfirmationRecordStore()
        summary = {
            "skill_id": "samples/password-reset",
            "origin": "http://admin.local",
            "title": "Reset User Password",
            "description": "Reset a user's password in the admin portal",
            "flow_intent": "Submit the password reset for the user.",
            "risk_class": "write",
        }
        store.save_parked(_record("cf-1", flow_summary=summary))
        store.save_parked(_record("cf-2"))
        rows = store.load_for_session("ses-1")
        assert rows[0]["flow_summary"] == summary
        assert rows[1]["flow_summary"] is None
        assert store.load_pending_for_session("ses-1")["flow_summary"] is None
        assert store.load_record("ses-1", "cf-1")["flow_summary"] == summary

    def test_save_and_load_round_trips_approval_kind_and_message(self) -> None:
        """SPEC-054 R-1/R-4: the declared kind and the top-line card message
        survive the store, so the inbox and the re-loaded owner transcript
        replay the same kind and message the live operator card showed; a
        pre-column (or non-action) card round-trips None for both."""
        store = InMemoryConfirmationRecordStore()
        store.save_parked(
            _record(
                "cf-1",
                approval_kind="action",
                message='Delete pod "web-1" in namespace "default"',
            )
        )
        store.save_parked(_record("cf-2"))
        rows = store.load_for_session("ses-1")
        assert rows[0]["approval_kind"] == "action"
        assert rows[0]["message"] == 'Delete pod "web-1" in namespace "default"'
        assert rows[1]["approval_kind"] is None
        assert rows[1]["message"] is None
        assert store.load_pending_for_session("ses-1")["message"] is None
        assert store.load_record("ses-1", "cf-1")["approval_kind"] == "action"

    def test_save_and_load_round_trips_park_kind_and_questions(self) -> None:
        """SPEC-080 R-1: the park discriminator and the projected
        clarification questions survive the store, so a parked clarification
        re-renders from the durable record after a simulated re-login; a
        confirmation round-trips ``park_kind="confirmation"`` and no
        questions (the deployed path is unchanged)."""
        store = InMemoryConfirmationRecordStore()
        questions = [
            {
                "question": "Which cluster should I inspect?",
                "header": "Cluster",
                "multi_select": False,
                "options": [
                    {"label": "prod", "description": "Production"},
                    {"label": "stage", "description": "Staging"},
                ],
            }
        ]
        store.save_parked(
            _record(
                "cf-clarify",
                park_kind="clarification",
                questions=questions,
            )
        )
        store.save_parked(_record("cf-confirm"))
        by_id = {row["confirm_id"]: row for row in store.load_for_session("ses-1")}
        # The clarification carries its kind + questions back verbatim.
        assert by_id["cf-clarify"]["park_kind"] == "clarification"
        assert by_id["cf-clarify"]["questions"] == questions
        # A confirmation defaults its kind and carries no questions.
        assert by_id["cf-confirm"]["park_kind"] == "confirmation"
        assert by_id["cf-confirm"]["questions"] is None
        # Simulated re-login: the owner's session view still holds the
        # parked clarification with its questions intact.
        reloaded = store.load_record("ses-1", "cf-clarify")
        assert reloaded["park_kind"] == "clarification"
        assert reloaded["questions"] == questions
        assert reloaded["status"] == "pending"

    def test_save_and_load_round_trips_plan_step(self) -> None:
        """SPEC-081 R-4: a parked remediation-plan step round-trips its
        additive plan correlation (plan_id, step_index, step_count,
        plan_summary) through the durable store, so the re-loaded owner
        transcript and the approver inbox render the identical 'Step i of
        N — <summary>' line; a non-plan card round-trips all four as None
        (the deployed single-proposal path stays byte-identical)."""
        store = InMemoryConfirmationRecordStore()
        store.save_parked(
            _record(
                "cf-step",
                plan_id="plan-1",
                step_index=2,
                step_count=3,
                plan_summary="Restore checkout availability",
            )
        )
        store.save_parked(_record("cf-plain"))
        by_id = {row["confirm_id"]: row for row in store.load_for_session("ses-1")}
        assert by_id["cf-step"]["plan_id"] == "plan-1"
        assert by_id["cf-step"]["step_index"] == 2
        assert by_id["cf-step"]["step_count"] == 3
        assert by_id["cf-step"]["plan_summary"] == "Restore checkout availability"
        # A card with no plan correlation carries all four as None.
        assert by_id["cf-plain"]["plan_id"] is None
        assert by_id["cf-plain"]["step_index"] is None
        assert by_id["cf-plain"]["step_count"] is None
        assert by_id["cf-plain"]["plan_summary"] is None
        # Simulated re-login: the owner's session view still holds the step.
        reloaded = store.load_record("ses-1", "cf-step")
        assert reloaded["plan_id"] == "plan-1"
        assert reloaded["step_index"] == 2

    def test_clarification_never_enters_approver_inbox(self) -> None:
        """SPEC-080 R-1: a clarification has no approver, so it is excluded
        from the approver inbox (pending queue and history) while remaining
        visible in the owner's session view — matching the Postgres
        ``AND park_kind = 'confirmation'`` inbox filter."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(
            _record(
                "cf-clarify",
                park_kind="clarification",
                questions=[
                    {
                        "question": "Which namespace?",
                        "header": "Namespace",
                        "options": [
                            {"label": "ops", "description": "Operations"},
                            {"label": "dev", "description": "Development"},
                        ],
                    }
                ],
                parked_at=now,
            )
        )
        store.save_parked(_record("cf-confirm", parked_at=now))
        # The approver pending inbox holds only the confirmation card.
        pending_ids = [row["confirm_id"] for row in store.load_pending_inbox()]
        assert pending_ids == ["cf-confirm"]
        # The owner's session view still holds both (the clarification is
        # answerable in-line by its owner, not routed to an approver).
        session_ids = [row["confirm_id"] for row in store.load_for_session("ses-1")]
        assert set(session_ids) == {"cf-clarify", "cf-confirm"}
        # Once answered, the clarification stays out of the inbox history.
        store.mark_resolved("ses-1", "cf-clarify", "approved", "alice", "answer")
        store.mark_resolved("ses-1", "cf-confirm", "approved", "bob", "approve")
        history, total = store.load_inbox_history(50, 0)
        history_ids = [row["confirm_id"] for row in history]
        assert history_ids == ["cf-confirm"]
        assert total == 1

    def test_mark_resolved_attributes_decider_and_outcome(self) -> None:
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1"))
        store.mark_resolved("ses-1", "cf-1", "approved", "bob", "approve")
        record = store.load_record("ses-1", "cf-1")
        assert record["status"] == "approved"
        assert record["decider_user_id"] == "bob"
        assert record["decision"] == "approve"
        assert record["decided_at"] is not None

    def test_mark_resolved_ignores_unknown_and_foreign_ids(self) -> None:
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1"))
        store.mark_resolved("ses-1", "nope", "approved", "bob", "approve")
        store.mark_resolved("ses-other", "cf-1", "approved", "bob", "approve")
        assert store.load_record("ses-1", "cf-1")["status"] == "pending"

    def test_mark_resolved_second_write_is_noop(self) -> None:
        """SPEC-031 R-4: the first outcome wins — the claim-time write
        owns the resolution, the resume's safety-net write is a no-op."""
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1"))
        store.mark_resolved("ses-1", "cf-1", "approved", "bob", "approve")
        first = store.load_record("ses-1", "cf-1")
        store.mark_resolved("ses-1", "cf-1", "denied", "carol", "deny")
        record = store.load_record("ses-1", "cf-1")
        assert record["status"] == "approved"
        assert record["decider_user_id"] == "bob"
        assert record["decision"] == "approve"
        assert record["decided_at"] == first["decided_at"]

    def test_load_pending_for_session_returns_most_recent_pending(self) -> None:
        store = InMemoryConfirmationRecordStore()
        base = datetime.now(timezone.utc)
        store.save_parked(_record("cf-old", parked_at=base - timedelta(hours=1)))
        store.save_parked(_record("cf-new", parked_at=base))
        store.mark_resolved("ses-1", "cf-new", "denied", "bob", "deny")
        pending = store.load_pending_for_session("ses-1")
        assert pending["confirm_id"] == "cf-old"
        store.mark_resolved("ses-1", "cf-old", "approved", "bob", "approve")
        assert store.load_pending_for_session("ses-1") is None

    def test_per_session_cap_evicts_oldest_first(self) -> None:
        store = InMemoryConfirmationRecordStore()
        base = datetime.now(timezone.utc)
        for index in range(PER_SESSION_CAP + 5):
            store.save_parked(
                _record(f"cf-{index:03d}", parked_at=base + timedelta(seconds=index))
            )
        rows = store.load_for_session("ses-1")
        assert len(rows) == PER_SESSION_CAP
        assert rows[0]["confirm_id"] == "cf-005"
        assert rows[-1]["confirm_id"] == f"cf-{PER_SESSION_CAP + 4:03d}"

    def test_delete_session_removes_only_that_session(self) -> None:
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1", session_id="ses-1"))
        store.save_parked(_record("cf-2", session_id="ses-2"))
        assert store.delete_session("ses-1") is True
        assert store.delete_session("ses-1") is False
        assert store.load_for_session("ses-1") == []
        assert len(store.load_for_session("ses-2")) == 1

    def test_inbox_split_keeps_pending_and_recent_history_only(self) -> None:
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(_record("cf-pending", parked_at=now))
        store.save_parked(
            _record("cf-recent", parked_at=now - timedelta(days=5))
        )
        store.mark_resolved("ses-1", "cf-recent", "approved", "bob", "approve")
        store.save_parked(
            _record("cf-stale", parked_at=now - timedelta(days=60))
        )
        store.mark_resolved("ses-1", "cf-stale", "denied", "bob", "deny")
        # A resolved record whose decision aged past the window drops out.
        aged = _record(
            "cf-aged", session_id="ses-aged", parked_at=now - timedelta(days=40)
        )
        store.save_parked(aged)
        store.mark_resolved("ses-aged", "cf-aged", "approved", "bob", "approve")
        store._by_confirm_id["cf-aged"]["decided_at"] = _iso(
            now - timedelta(days=HISTORY_WINDOW_DAYS + 1)
        )
        # SPEC-036 R-2: pending and resolved history are separate
        # queries; the pending queue holds parked work only.
        pending_ids = [row["confirm_id"] for row in store.load_pending_inbox()]
        assert pending_ids == ["cf-pending"]
        history, total = store.load_inbox_history(50, 0)
        history_ids = [row["confirm_id"] for row in history]
        # Retention is decided_at-based: cf-stale was decided just now, so
        # it stays despite its old park; cf-aged fell out of the window.
        assert history_ids == ["cf-recent", "cf-stale"]
        assert total == 2

    def test_pending_inbox_caps_at_limit_most_recent_first(self) -> None:
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        for index in range(INBOX_LIMIT + 10):
            # One record per session keeps the per-session cap out of play.
            store.save_parked(
                _record(
                    f"cf-{index:03d}",
                    session_id=f"ses-{index:03d}",
                    parked_at=now + timedelta(seconds=index),
                )
            )
        rows = store.load_pending_inbox()
        assert len(rows) == INBOX_LIMIT
        assert rows[0]["confirm_id"] == f"cf-{INBOX_LIMIT + 9:03d}"

    def test_inbox_history_paginates_with_total(self) -> None:
        """SPEC-036 R-2: offset paging with the windowed total."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        for index in range(15):
            session_id = f"ses-{index:02d}"
            store.save_parked(
                _record(
                    f"cf-{index:02d}",
                    session_id=session_id,
                    parked_at=now + timedelta(seconds=index),
                )
            )
            store.mark_resolved(
                session_id, f"cf-{index:02d}", "approved", "bob", "approve"
            )
        page_one, total = store.load_inbox_history(10, 0)
        assert total == 15
        assert len(page_one) == 10
        # Newest park first.
        assert page_one[0]["confirm_id"] == "cf-14"
        page_two, total_two = store.load_inbox_history(10, 10)
        assert total_two == 15
        assert len(page_two) == 5
        seen = {row["confirm_id"] for row in page_one} | {
            row["confirm_id"] for row in page_two
        }
        assert len(seen) == 15

    def test_is_ready(self) -> None:
        assert InMemoryConfirmationRecordStore().is_ready() is True

    # --- SPEC-087 R-1: inbox-load TTL expiry sweep ---

    def test_expire_stale_pending_closes_past_ttl_with_no_decider(self) -> None:
        """A past-TTL pending confirmation is definitionally unconfirmable;
        the sweep writes the same shape the live expiry writes."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(
            _record("cf-old", parked_at=now - timedelta(seconds=601))
        )
        reconciled = store.expire_stale_pending(600)
        assert reconciled == [{"session_id": "ses-1", "confirm_id": "cf-old"}]
        record = store.load_record("ses-1", "cf-old")
        assert record["status"] == "expired"
        assert record["decider_user_id"] is None
        assert record["decision"] is None
        assert record["decided_at"] is not None

    def test_expire_stale_pending_leaves_within_ttl_untouched(self) -> None:
        """SPEC-036 R-2: live parked work cannot be hidden — a within-TTL
        park stays pending even when its live counterpart is already gone
        (the documented restart boundary)."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(
            _record("cf-young", parked_at=now - timedelta(seconds=599))
        )
        assert store.expire_stale_pending(600) == []
        assert store.load_record("ses-1", "cf-young")["status"] == "pending"

    def test_expire_stale_pending_never_rewrites_resolved(self) -> None:
        """SPEC-031 R-4 claim-once: a resolved record is never rewritten,
        however old its park."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(
            _record("cf-done", parked_at=now - timedelta(seconds=601))
        )
        store.mark_resolved("ses-1", "cf-done", "approved", "bob", "approve")
        assert store.expire_stale_pending(600) == []
        record = store.load_record("ses-1", "cf-done")
        assert record["status"] == "approved"
        assert record["decider_user_id"] == "bob"

    def test_expire_stale_pending_race_yields_one_outcome(self) -> None:
        """A racing approve and sweep yield exactly one outcome in either
        interleaving (claim-once on both paths)."""
        now = datetime.now(timezone.utc)
        old = now - timedelta(seconds=601)
        # Approve wins the race.
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1", parked_at=old))
        store.mark_resolved("ses-1", "cf-1", "approved", "bob", "approve")
        assert store.expire_stale_pending(600) == []
        assert store.load_record("ses-1", "cf-1")["status"] == "approved"
        # Sweep wins the race.
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1", parked_at=old))
        assert len(store.expire_stale_pending(600)) == 1
        store.mark_resolved("ses-1", "cf-1", "approved", "bob", "approve")
        record = store.load_record("ses-1", "cf-1")
        assert record["status"] == "expired"
        assert record["decider_user_id"] is None

    def test_expire_stale_pending_skips_clarification_rows(self) -> None:
        """Clarification-park reconciliation is a noted analog, out of the
        ratified scope (SPEC-087 Non-Goals)."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(
            _record(
                "cf-clar",
                parked_at=now - timedelta(seconds=601),
                park_kind="clarification",
            )
        )
        assert store.expire_stale_pending(600) == []
        assert store.load_record("ses-1", "cf-clar")["status"] == "pending"

    def test_expire_stale_pending_zero_timeout_closes_all_pending(self) -> None:
        """Bridging disabled (``0``): no live park can exist anywhere, so
        every pending confirmation closes — the startup sweep semantics."""
        store = InMemoryConfirmationRecordStore()
        store.save_parked(_record("cf-1"))
        store.save_parked(_record("cf-2"))
        reconciled = store.expire_stale_pending(0)
        assert {row["confirm_id"] for row in reconciled} == {"cf-1", "cf-2"}
        assert store.load_pending_inbox() == []

    def test_expired_row_moves_from_pending_inbox_to_history(self) -> None:
        """The reconciled orphan surfaces in inbox history as expired,
        never in the pending queue (SPEC-031 R-4: an outcome, not a
        disappearance)."""
        store = InMemoryConfirmationRecordStore()
        now = datetime.now(timezone.utc)
        store.save_parked(
            _record("cf-old", parked_at=now - timedelta(seconds=601))
        )
        assert len(store.load_pending_inbox()) == 1
        store.expire_stale_pending(600)
        assert store.load_pending_inbox() == []
        history, total = store.load_inbox_history(10, 0)
        assert total == 1
        assert history[0]["confirm_id"] == "cf-old"
        assert history[0]["status"] == "expired"


# --- Postgres backend (fake driver) ---


class _FakeCursor:
    def __init__(self, calls: list[dict], rows=None) -> None:
        self._calls = calls
        self._rows = rows or []

    def execute(self, sql, params=None):
        self._calls.append({"sql": sql, "params": params})

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_connect(calls: list[dict], rows=None, fail: bool = False):
    @contextmanager
    def connect():
        if fail:
            raise RuntimeError("connection refused")

        class FakeConn:
            def cursor(self):
                return _FakeCursor(calls, rows)

            def commit(self):
                calls.append({"commit": True})

        yield FakeConn()

    return connect


class TestPostgresStore:
    def test_initialize_runs_ddl_and_closes_stale_pending(self) -> None:
        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        store.initialize(stale_after_seconds=600)
        sqls = [call["sql"] for call in calls if "sql" in call]
        assert any("CREATE TABLE IF NOT EXISTS confirmation_records" in s for s in sqls)
        # SPEC-033 R-1: pre-spec tables migrate in place at startup.
        assert any(
            "ADD COLUMN IF NOT EXISTS turn_index" in s for s in sqls
        )
        # SPEC-051 R-6: the browser-flow headline column migrates in place too.
        assert any(
            "ADD COLUMN IF NOT EXISTS flow_summary" in s for s in sqls
        )
        sweep = next(
            call
            for call in calls
            if "sql" in call and "status = 'expired'" in call["sql"]
        )
        # SPEC-031 review fix: the sweep is scoped to rows older than the
        # HITL TTL so a sibling replica's live park is never expired.
        assert "status = 'pending'" in sweep["sql"]
        assert "parked_at <= now() - make_interval" in sweep["sql"]
        assert sweep["params"] == {"stale_after_seconds": 600}

    def test_mark_resolved_only_touches_pending_rows(self) -> None:
        """Idempotent resolution at the SQL level: the UPDATE carries the
        ``status = 'pending'`` guard so a second writer finds no row."""
        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        store.mark_resolved("ses-1", "cf-1", "approved", "bob", "approve")
        update = next(call for call in calls if "sql" in call)
        assert "UPDATE confirmation_records" in update["sql"]
        assert "AND status = 'pending'" in update["sql"]

    def test_expire_stale_pending_sql_shape_and_returned_pairs(self) -> None:
        """SPEC-087 R-1: one claim-once UPDATE scoped to confirmation parks
        past the TTL, returning the reconciled pairs for logging; ``0``
        mirrors the startup sweep's disabled-bridge semantics."""
        calls: list[dict] = []
        rows = [("ses-1", "cf-1"), ("ses-2", "cf-2")]
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls, rows=rows)
        )
        reconciled = store.expire_stale_pending(600)
        assert reconciled == [
            {"session_id": "ses-1", "confirm_id": "cf-1"},
            {"session_id": "ses-2", "confirm_id": "cf-2"},
        ]
        update = next(call for call in calls if "sql" in call)
        assert "UPDATE confirmation_records" in update["sql"]
        assert "SET status = 'expired', decided_at = now()" in update["sql"]
        assert "WHERE status = 'pending'" in update["sql"]
        assert "AND park_kind = 'confirmation'" in update["sql"]
        assert "parked_at <= now() - make_interval" in update["sql"]
        assert "RETURNING session_id, confirm_id" in update["sql"]
        assert update["params"] == {"stale_after_seconds": 600}
        assert any(call.get("commit") for call in calls)

    def test_expire_stale_pending_clamps_negative_ttl(self) -> None:
        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        store.expire_stale_pending(-5)
        update = next(call for call in calls if "sql" in call)
        assert update["params"] == {"stale_after_seconds": 0}

    def test_save_parked_wraps_pending_calls_in_jsonb_and_bounds(self) -> None:
        from psycopg.types.json import Jsonb

        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        store.save_parked(_record("cf-1", turn_index=2))
        executed = [call for call in calls if "sql" in call]
        insert = executed[0]
        assert "ON CONFLICT (confirm_id) DO NOTHING" in insert["sql"]
        assert isinstance(insert["params"]["pending_calls"], Jsonb)
        # SPEC-033 R-1: the parking turn ordinal rides the insert.
        assert insert["params"]["turn_index"] == 2
        # SPEC-051 R-6: an absent flow headline inserts as SQL NULL — never a
        # bare dict, which psycopg3 cannot adapt to a JSONB column.
        assert insert["params"]["flow_summary"] is None
        assert any("OFFSET" in call["sql"] for call in executed[1:])
        assert any("status <> 'pending'" in call["sql"] for call in executed[1:])

    def test_save_parked_wraps_flow_summary_in_jsonb(self) -> None:
        """SPEC-051 R-6: a browser-flow headline is wrapped in ``Jsonb`` so
        psycopg3 adapts it to the JSONB column (a bare dict raises
        ``cannot adapt type 'dict'``)."""
        from psycopg.types.json import Jsonb

        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        summary = {
            "skill_id": "samples/password-reset",
            "origin": "http://admin.local",
            "title": "Reset User Password",
            "description": "Reset a user's password in the admin portal",
            "flow_intent": "Submit the password reset for the user.",
            "risk_class": "write",
        }
        store.save_parked(_record("cf-1", flow_summary=summary))
        insert = next(call for call in calls if "sql" in call)
        wrapped = insert["params"]["flow_summary"]
        assert isinstance(wrapped, Jsonb)
        assert wrapped.obj == summary

    def test_load_record_maps_row_to_record(self) -> None:
        calls: list[dict] = []
        summary = {
            "skill_id": "samples/password-reset",
            "origin": "http://admin.local",
            "title": "Reset User Password",
            "description": "Reset a user's password in the admin portal",
            "flow_intent": "Submit the password reset for the user.",
            "risk_class": "write",
        }
        row = (
            "cf-1",
            "ses-1",
            "alice",
            [{"tool_name": "k8s.restart_service"}],
            "tools:mutate",
            "approved",
            datetime(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc),
            "bob",
            "approve",
            datetime(2026, 8, 25, 10, 5, 0, tzinfo=timezone.utc),
            3,
            summary,
            "flow",
            "Submit the password reset for the user.",
            "confirmation",
            None,
            None,
            None,
            None,
            None,
        )
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls, rows=[row])
        )
        record = store.load_record("ses-1", "cf-1")
        assert record["confirm_id"] == "cf-1"
        assert record["parked_at"] == "2026-08-25T10:00:00Z"
        assert record["decided_at"] == "2026-08-25T10:05:00Z"
        assert record["status"] == "approved"
        assert record["turn_index"] == 3
        # SPEC-051 R-6: the browser-flow headline maps from the new column.
        assert record["flow_summary"] == summary
        # SPEC-054 R-1/R-4: the declared kind and the card message map from
        # their columns, so a replayed card states its own kind and top line.
        assert record["approval_kind"] == "flow"
        assert record["message"] == "Submit the password reset for the user."
        # SPEC-080 R-1: a confirmation row maps its park kind and carries no
        # clarification questions.
        assert record["park_kind"] == "confirmation"
        assert record["questions"] is None
        # SPEC-081 R-4: a browser-flow card carries no remediation-plan
        # correlation, so all four additive columns map to None.
        assert record["plan_id"] is None
        assert record["step_index"] is None
        assert record["step_count"] is None
        assert record["plan_summary"] is None

    def test_load_record_maps_legacy_row_without_turn_index(self) -> None:
        """SPEC-033 R-1 / SPEC-051 R-6 / SPEC-054 R-1/R-4: rows parked before
        the columns existed load with ``turn_index=None``, ``flow_summary=None``,
        ``approval_kind=None`` and ``message=None`` and keep the legacy
        newest-turn anchoring (render today's tool-level card, no message
        line — never a broken or empty artifact)."""
        calls: list[dict] = []
        row = (
            "cf-1",
            "ses-1",
            "alice",
            [{"tool_name": "k8s.restart_service"}],
            "tools:mutate",
            "pending",
            datetime(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc),
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        )
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls, rows=[row])
        )
        record = store.load_record("ses-1", "cf-1")
        assert record["turn_index"] is None
        assert record["flow_summary"] is None
        # SPEC-054 R-1/R-4: a pre-column row carries no declared kind and no
        # message, so the card renders today's tool-level framing (no message
        # line, never an empty artifact).
        assert record["approval_kind"] is None
        assert record["message"] is None
        # SPEC-080 R-1: a NULL park_kind (a row written before the column
        # existed) defaults to a confirmation, never None.
        assert record["park_kind"] == "confirmation"
        assert record["questions"] is None
        # SPEC-081 R-4: a row written before the plan columns existed maps all
        # four additive plan fields to None, rendering exactly as v0.62.x.
        assert record["plan_id"] is None
        assert record["step_index"] is None
        assert record["step_count"] is None
        assert record["plan_summary"] is None

    def test_load_record_maps_plan_step_columns(self) -> None:
        """SPEC-081 R-4: a parked remediation-plan step row maps its four
        additive plan-correlation columns, so the re-loaded card and the
        approver inbox render 'Step i of N — <summary>' from the durable
        record identically to the live agent-stream-event v15 frame."""
        calls: list[dict] = []
        row = (
            "cf-step",
            "ses-1",
            "alice",
            [{"tool_name": "k8s.restart_service"}],
            "tools:mutate",
            "pending",
            datetime(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc),
            None,
            None,
            None,
            4,
            None,
            "action",
            "Restart the checkout service.",
            "confirmation",
            None,
            "plan-1",
            2,
            3,
            "Restore checkout availability",
        )
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls, rows=[row])
        )
        record = store.load_record("ses-1", "cf-step")
        assert record["plan_id"] == "plan-1"
        assert record["step_index"] == 2
        assert record["step_count"] == 3
        assert record["plan_summary"] == "Restore checkout availability"
        # The plan correlation rides alongside the existing card projection.
        assert record["approval_kind"] == "action"
        assert record["park_kind"] == "confirmation"

    def test_load_record_returns_none_without_row(self) -> None:
        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        assert store.load_record("ses-1", "cf-1") is None

    def test_delete_session_reports_rows_removed(self) -> None:
        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls, rows=[("cf-1",)])
        )
        assert store.delete_session("ses-1") is True
        empty = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        assert empty.delete_session("ses-1") is False

    def test_load_inbox_split_queries_carry_pagination_params(self) -> None:
        """SPEC-036 R-2: the pending queue and the history page are
        separate statements; the page carries limit/offset and the
        retention window, and the total counts the same window."""
        calls: list[dict] = []
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect(calls)
        )
        assert store.load_pending_inbox() == []
        history, total = store.load_inbox_history(10, 20)
        assert history == []
        assert total == 0
        sqls = [call for call in calls if "sql" in call]
        pending_call = sqls[0]
        assert "status = 'pending'" in pending_call["sql"]
        assert pending_call["params"] == {"limit": INBOX_LIMIT}
        history_call = next(
            call
            for call in sqls
            if "LIMIT %(limit)s OFFSET %(offset)s" in call["sql"]
        )
        assert history_call["params"] == {
            "history_days": HISTORY_WINDOW_DAYS,
            "limit": 10,
            "offset": 20,
        }
        count_call = next(call for call in sqls if "COUNT(*)" in call["sql"])
        assert count_call["params"] == {"history_days": HISTORY_WINDOW_DAYS}

    def test_is_ready_false_on_connection_failure(self) -> None:
        store = PostgresConfirmationRecordStore(
            db_url="postgresql://fake", connect=_fake_connect([], fail=True)
        )
        assert store.is_ready() is False


# --- Factory ---


class TestFactory:
    def test_memory_backend_is_default(self, monkeypatch) -> None:
        monkeypatch.delenv("AGENT_STATE_STORE_BACKEND", raising=False)
        store = build_confirmation_record_store()
        assert store.backend_name == "memory"

    def test_postgres_without_db_url_raises(self, monkeypatch) -> None:
        monkeypatch.setenv("AGENT_STATE_STORE_BACKEND", "postgres")
        monkeypatch.delenv("AGENT_STATE_DB_URL", raising=False)
        with pytest.raises(ValueError):
            build_confirmation_record_store()

    def test_unknown_backend_raises(self, monkeypatch) -> None:
        monkeypatch.setenv("AGENT_STATE_STORE_BACKEND", "redis")
        with pytest.raises(ValueError):
            build_confirmation_record_store()

    def test_postgres_initialize_scopes_sweep_to_hitl_timeout(
        self, monkeypatch
    ) -> None:
        """The startup sweep TTL mirrors AGENT_HITL_CONFIRM_TIMEOUT."""
        monkeypatch.setenv("AGENT_STATE_STORE_BACKEND", "postgres")
        monkeypatch.setenv("AGENT_STATE_DB_URL", "postgresql://fake")
        monkeypatch.setenv("AGENT_HITL_CONFIRM_TIMEOUT", "900")
        captured: dict = {}

        def fake_initialize(self, stale_after_seconds: float = 0.0) -> None:
            captured["stale_after_seconds"] = stale_after_seconds

        monkeypatch.setattr(
            PostgresConfirmationRecordStore, "initialize", fake_initialize
        )
        store = build_confirmation_record_store()
        assert store.backend_name == "postgres"
        assert captured["stale_after_seconds"] == 900

    def test_postgres_initialize_falls_back_on_bad_timeout(
        self, monkeypatch
    ) -> None:
        monkeypatch.setenv("AGENT_STATE_STORE_BACKEND", "postgres")
        monkeypatch.setenv("AGENT_STATE_DB_URL", "postgresql://fake")
        monkeypatch.setenv("AGENT_HITL_CONFIRM_TIMEOUT", "not-a-number")
        captured: dict = {}

        def fake_initialize(self, stale_after_seconds: float = 0.0) -> None:
            captured["stale_after_seconds"] = stale_after_seconds

        monkeypatch.setattr(
            PostgresConfirmationRecordStore, "initialize", fake_initialize
        )
        build_confirmation_record_store()
        assert captured["stale_after_seconds"] == 600


# --- Routes: persistent cards and inbox (R-2/R-3) ---


def _client() -> TestClient:
    return TestClient(create_app())


def _seed_resolved(
    confirm_id: str,
    session_id: str,
    status: str,
    decider: str | None,
    decision: str | None,
) -> None:
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            confirm_id,
            session_id,
            "alice",
            [{"call_id": "call-1", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
        )
    )
    CONFIRMATION_RECORD_STORE.mark_resolved(
        session_id, confirm_id, status, decider, decision
    )


def test_confirm_already_resolved_returns_structured_409() -> None:
    """SPEC-031 R-4: the racing approver sees the outcome, not a 404."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    _seed_resolved("cf-done", session_id, "approved", "bob-approver", "approve")
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": session_id,
            "confirm_id": "cf-done",
            "decision": "approve",
        },
        headers={"X-User-ID": "carol-approver"},
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["reason"] == "already_resolved"
    assert detail["status"] == "approved"
    assert detail["decider_user_id"] == "bob-approver"
    assert detail["decision"] == "approve"
    assert detail["decided_at"] is not None


def test_confirm_persists_outcome_at_claim_time_before_stream_drains() -> None:
    """SPEC-031 review fix (M1): the durable outcome lands the moment the
    claim succeeds — racing approvers see the structured 409 while the
    winner's resumed turn still streams, never an opaque 404."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    pending = CONFIRMATION_REGISTRY.register(
        session_id, "alice", "reply-1", [], timeout=600.0
    )
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            pending.confirm_id,
            session_id,
            "alice",
            [{"call_id": "call-1", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
        )
    )

    # First approver claims; the StreamingResponse is returned but its
    # body never drained, so the resumed turn has not finished yet.
    asyncio.run(
        chat_confirm(
            AgentChatConfirmRequest(
                session_id=session_id,
                confirm_id=pending.confirm_id,
                decision="approve",
            ),
            x_user_id="bob-approver",
        )
    )
    record = CONFIRMATION_RECORD_STORE.load_record(session_id, pending.confirm_id)
    assert record["status"] == "approved"
    assert record["decider_user_id"] == "bob-approver"
    assert record["decision"] == "approve"

    # Second approver, still mid-stream of the winner: structured 409
    # carrying the winner's outcome instead of a bare 404.
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            chat_confirm(
                AgentChatConfirmRequest(
                    session_id=session_id,
                    confirm_id=pending.confirm_id,
                    decision="deny",
                ),
                x_user_id="carol-approver",
            )
        )
    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["reason"] == "already_resolved"
    assert detail["status"] == "approved"
    assert detail["decider_user_id"] == "bob-approver"
    assert detail["decision"] == "approve"
    # The loser's decision never overwrites the winner's outcome.
    record = CONFIRMATION_RECORD_STORE.load_record(session_id, pending.confirm_id)
    assert record["status"] == "approved"
    assert record["decider_user_id"] == "bob-approver"


def test_confirm_pending_record_without_registry_stays_404() -> None:
    """A durable pending record on a replica that lost its park keeps the
    404 posture — it cannot be resumed here and must not masquerade."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            "cf-parked-elsewhere",
            session_id,
            "alice",
            [{"call_id": "call-1", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
        )
    )
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": session_id,
            "confirm_id": "cf-parked-elsewhere",
            "decision": "approve",
        },
        headers={"X-User-ID": "alice"},
    )
    assert response.status_code == 404


# --- SPEC-087 R-2: lazy confirm-route reconciliation (410, not opaque 404) ---


def test_confirm_past_ttl_orphan_returns_410_and_expires_record() -> None:
    """A past-TTL pending record whose registry entry is gone answers the
    expired outcome and reconciles durably (claim-once, no decider)."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    now = datetime.now(timezone.utc)
    CONFIRMATION_RECORD_STORE.save_parked(
        _record("cf-orphan", session_id=session_id,
                parked_at=now - timedelta(seconds=601))
    )
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": session_id,
            "confirm_id": "cf-orphan",
            "decision": "approve",
        },
        headers={"X-User-ID": "bob-approver"},
    )
    assert response.status_code == 410
    assert response.json()["detail"] == "confirmation expired"
    record = CONFIRMATION_RECORD_STORE.load_record(session_id, "cf-orphan")
    assert record["status"] == "expired"
    assert record["decider_user_id"] is None
    assert record["decision"] is None
    assert record["decided_at"] is not None


def test_confirm_past_ttl_orphan_with_evicted_session_returns_410() -> None:
    """The SPEC-086 R-5 drive finding F-1: the live session was TTL-evicted
    but the durable record stayed pending — approving it now answers 410,
    not the opaque 404 'session not found'."""
    client = _client()
    now = datetime.now(timezone.utc)
    CONFIRMATION_RECORD_STORE.save_parked(
        _record("cf-orphan", session_id="ses-evicted",
                parked_at=now - timedelta(seconds=601))
    )
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": "ses-evicted",
            "confirm_id": "cf-orphan",
            "decision": "approve",
        },
        headers={"X-User-ID": "bob-approver"},
    )
    assert response.status_code == 410
    assert response.json()["detail"] == "confirmation expired"
    record = CONFIRMATION_RECORD_STORE.load_record("ses-evicted", "cf-orphan")
    assert record["status"] == "expired"
    assert record["decider_user_id"] is None


def test_confirm_unknown_session_unknown_confirm_stays_404() -> None:
    """Anti-enumeration: a genuinely unknown id keeps the 404 posture."""
    client = _client()
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": "no-such-session",
            "confirm_id": "no-such-confirm",
            "decision": "approve",
        },
        headers={"X-User-ID": "alice"},
    )
    assert response.status_code == 404


def test_confirm_within_ttl_orphan_with_evicted_session_stays_404() -> None:
    """The bounded restart window: a within-TTL record whose live session
    is gone keeps today's behavior (Non-Goals — within-TTL recovery)."""
    client = _client()
    CONFIRMATION_RECORD_STORE.save_parked(
        _record("cf-young", session_id="ses-evicted")
    )
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": "ses-evicted",
            "confirm_id": "cf-young",
            "decision": "approve",
        },
        headers={"X-User-ID": "bob-approver"},
    )
    assert response.status_code == 404
    assert (
        CONFIRMATION_RECORD_STORE.load_record("ses-evicted", "cf-young")["status"]
        == "pending"
    )


def test_confirm_orphan_race_with_inbox_sweep_yields_one_outcome() -> None:
    """R-1/R-2 race: the confirm reconciles first (410); the later inbox
    sweep never rewrites the outcome (claim-once, decided_at stable)."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    now = datetime.now(timezone.utc)
    CONFIRMATION_RECORD_STORE.save_parked(
        _record("cf-orphan", session_id=session_id,
                parked_at=now - timedelta(seconds=601))
    )
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": session_id,
            "confirm_id": "cf-orphan",
            "decision": "approve",
        },
        headers={"X-User-ID": "bob-approver"},
    )
    assert response.status_code == 410
    decided_at = CONFIRMATION_RECORD_STORE.load_record(
        session_id, "cf-orphan"
    )["decided_at"]
    inbox = client.get("/api/v2/confirmations", headers={"X-User-ID": "bob-approver"})
    assert inbox.status_code == 200
    record = CONFIRMATION_RECORD_STORE.load_record(session_id, "cf-orphan")
    assert record["status"] == "expired"
    assert record["decided_at"] == decided_at


def test_confirm_orphan_reconciliation_answers_409_when_racing_approve_wins(
    monkeypatch,
) -> None:
    """v0.69.1 review M-1: a racing within-TTL approve that wins the
    claim-once durable write in the reconciliation's claim→persist window
    must answer the truthful structured 409 already_resolved — never a
    false 410 expired over an approved record (mirrors the memory sweep's
    post-write guard)."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    now = datetime.now(timezone.utc)
    CONFIRMATION_RECORD_STORE.save_parked(
        _record("cf-orphan", session_id=session_id,
                parked_at=now - timedelta(seconds=601))
    )
    original = CONFIRMATION_RECORD_STORE.mark_resolved

    def racing_mark_resolved(sid, cid, status, decider, decision):
        if status == "expired":
            # The owning replica's within-TTL approve lands first; the
            # reconciliation's expired write then no-ops (claim-once).
            original(sid, cid, "approved", "bob-approver", "approve")
        original(sid, cid, status, decider, decision)

    monkeypatch.setattr(
        CONFIRMATION_RECORD_STORE, "mark_resolved", racing_mark_resolved
    )
    response = client.post(
        "/api/v2/chat/confirm",
        json={
            "session_id": session_id,
            "confirm_id": "cf-orphan",
            "decision": "approve",
        },
        headers={"X-User-ID": "bob-approver"},
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["reason"] == "already_resolved"
    assert detail["status"] == "approved"
    assert detail["decider_user_id"] == "bob-approver"
    assert detail["decision"] == "approve"
    record = CONFIRMATION_RECORD_STORE.load_record(session_id, "cf-orphan")
    assert record["status"] == "approved"
    assert record["decider_user_id"] == "bob-approver"


def test_inbox_load_reconciles_past_ttl_orphan_into_history() -> None:
    """SPEC-087 R-1 wiring: the inbox load sweeps the orphan out of the
    pending queue into history as expired; the within-TTL park stays."""
    client = _client()
    now = datetime.now(timezone.utc)
    CONFIRMATION_RECORD_STORE.save_parked(
        _record("cf-old", session_id="ses-evicted",
                parked_at=now - timedelta(seconds=601))
    )
    CONFIRMATION_RECORD_STORE.save_parked(_record("cf-young"))
    response = client.get(
        "/api/v2/confirmations", headers={"X-User-ID": "bob-approver"}
    )
    assert response.status_code == 200
    body = response.json()
    assert [row["confirm_id"] for row in body["confirmations"]] == ["cf-young"]
    expired = [row for row in body["history"] if row["confirm_id"] == "cf-old"]
    assert len(expired) == 1
    assert expired[0]["status"] == "expired"
    assert expired[0]["decider_user_id"] is None


def test_pending_confirmation_falls_back_to_durable_store() -> None:
    """SPEC-031 R-1: a replica without the registry park answers the tier
    bridge from the durable record."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            "cf-replica",
            session_id,
            "alice",
            [{"call_id": "call-1", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
        )
    )
    response = client.get(
        "/api/v2/chat/pending-confirmation",
        params={"session_id": session_id},
        headers={"X-User-ID": "bob-approver"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["confirm_id"] == "cf-replica"
    assert body["owner_user_id"] == "alice"
    assert body["action"] == "tools:mutate"
    assert body["pending_calls"][0]["tool_name"] == "k8s.restart_service"


def test_session_detail_carries_confirmation_cards() -> None:
    """SPEC-031 R-2: cards survive re-login on the owner transcript."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            "cf-first",
            session_id,
            "alice",
            [{"call_id": "call-1", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
        )
    )
    CONFIRMATION_RECORD_STORE.mark_resolved(
        session_id, "cf-first", "approved", "bob-approver", "approve"
    )
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            "cf-second",
            session_id,
            "alice",
            [{"call_id": "call-2", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
            turn_index=2,
        )
    )
    detail = client.get(
        f"/api/v2/sessions/{session_id}", headers={"X-User-ID": "alice"}
    )
    assert detail.status_code == 200
    cards = detail.json()["confirmations"]
    assert [card["confirm_id"] for card in cards] == ["cf-first", "cf-second"]
    assert cards[0]["status"] == "approved"
    assert cards[0]["decider_user_id"] == "bob-approver"
    assert cards[1]["status"] == "pending"
    # SPEC-033 R-2: the parking turn ordinal rides the session detail;
    # pre-spec records stay null.
    assert cards[1]["turn_index"] == 2
    assert cards[0]["turn_index"] is None


def test_session_detail_confirmations_empty_for_clean_session() -> None:
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    detail = client.get(
        f"/api/v2/sessions/{session_id}", headers={"X-User-ID": "alice"}
    )
    assert detail.json()["confirmations"] == []


def test_inbox_lists_pending_and_history_with_session_titles() -> None:
    """SPEC-031 R-3 / SPEC-036 R-3: cross-session discovery, metadata
    only, split into a complete pending queue and a paged history."""
    client = _client()
    first = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    second = client.post("/api/v2/sessions", headers={"X-User-ID": "carol"})
    first_id = first.json()["session_id"]
    second_id = second.json()["session_id"]
    _seed_resolved("cf-old", first_id, "approved", "bob-approver", "approve")
    CONFIRMATION_RECORD_STORE.save_parked(
        make_record(
            "cf-live",
            second_id,
            "carol",
            [{"call_id": "call-9", "tool_name": "k8s.restart_service"}],
            "tools:mutate",
        )
    )
    response = client.get(
        "/api/v2/confirmations", headers={"X-User-ID": "bob-approver"}
    )
    assert response.status_code == 200
    body = response.json()
    pending = body["confirmations"]
    history = body["history"]
    assert {item["confirm_id"] for item in pending} == {"cf-live"}
    assert {item["confirm_id"] for item in history} == {"cf-old"}
    assert body["history_total"] == 1
    # No transcript text leaks — metadata fields only.
    assert "transcript" not in pending[0]
    live = pending[0]
    assert live["owner_user_id"] == "carol"
    assert live["status"] == "pending"
    assert "session_title" in live
    assert "session_title" in history[0]


def test_inbox_history_pagination_params_page_the_results() -> None:
    """SPEC-036 R-3: history_limit/history_offset shift the page while
    the total counts the whole retention window."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    for index in range(5):
        _seed_resolved(
            f"cf-{index}", session_id, "approved", "bob-approver", "approve"
        )
    headers = {"X-User-ID": "bob-approver"}
    first = client.get(
        "/api/v2/confirmations?history_limit=2&history_offset=0",
        headers=headers,
    )
    second = client.get(
        "/api/v2/confirmations?history_limit=2&history_offset=2",
        headers=headers,
    )
    assert first.status_code == 200
    assert second.status_code == 200
    first_page = first.json()
    second_page = second.json()
    assert len(first_page["history"]) == 2
    assert len(second_page["history"]) == 2
    assert first_page["history_total"] == 5
    assert second_page["history_total"] == 5
    first_ids = {item["confirm_id"] for item in first_page["history"]}
    second_ids = {item["confirm_id"] for item in second_page["history"]}
    assert first_ids.isdisjoint(second_ids)
    assert first_page["confirmations"] == []


def test_delete_session_cascades_confirmation_records() -> None:
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    _seed_resolved("cf-gone", session_id, "denied", "bob-approver", "deny")
    deleted = client.delete(
        f"/api/v2/sessions/{session_id}", headers={"X-User-ID": "alice"}
    )
    assert deleted.status_code in (200, 204)
    assert CONFIRMATION_RECORD_STORE.load_for_session(session_id) == []
    inbox = client.get("/api/v2/confirmations", headers={"X-User-ID": "bob"})
    body = inbox.json()
    assert all(
        item["confirm_id"] != "cf-gone"
        for item in body["confirmations"] + body["history"]
    )


def test_delete_session_clears_multi_step_plan_cursor() -> None:
    """SPEC-081 R-6: a session delete is the operator's chat-abort.

    The route 409s while a step is parked, so this proves the defensive clear:
    a stale plan cursor left behind by an in-flight turn's tail is dropped, so a
    recreated session id can never resume an orphaned multi-step plan.
    """
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]
    # A dangling plan cursor with NO parked confirmation (delete is not 409'd).
    PLAN_REGISTRY.start(
        session_id, plan=SimpleNamespace(plan_id="plan-stale"), profile=None,
        goal="fix checkout", parked_step_index=1,
    )
    PLAN_REGISTRY.set_parked_step(session_id, 1, confirm_id="cf-stale")
    assert PLAN_REGISTRY.get(session_id) is not None

    deleted = client.delete(
        f"/api/v2/sessions/{session_id}", headers={"X-User-ID": "alice"}
    )
    assert deleted.status_code in (200, 204)
    assert PLAN_REGISTRY.get(session_id) is None
    PLAN_REGISTRY.clear(session_id)
