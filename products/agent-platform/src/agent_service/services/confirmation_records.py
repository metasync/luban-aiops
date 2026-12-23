"""Durable confirmation lifecycle records (SPEC-031 R-1).

Persists every parked kernel confirmation and its resolution so the
owner's transcript cards and the approver inbox survive re-login, pod
restarts, and replica boundaries. The in-memory
``ConfirmationRegistry`` stays the hot path for the single-flight
claim/resume machinery; this store is the source of truth for history
and restart recovery — the two never disagree on a resolved outcome.

Backends mirror the SPEC-017/025 posture: in-memory (code default,
dev/CI) and Postgres (deployed), selected by the same
``AGENT_STATE_STORE_BACKEND`` knob and sharing ``AGENT_STATE_DB_URL``.

Records are bounded (most recent ``PER_SESSION_CAP`` per session,
oldest evicted first) and live and die with their session. Inbox
history is bounded by a ``HISTORY_WINDOW_DAYS`` time window; resolved
rows older than the window are swept opportunistically on writes.

At startup the Postgres backend flips ``pending`` rows that already
exceeded the HITL confirmation TTL to ``expired``: a parked kernel reply
never survives its process (SPEC-020 posture) and a park past its TTL
answers no confirmation on any replica, so closing those rows is safe
across replicas; younger rows stay untouched so a live replica's park is
never expired by a sibling's startup. After a restart the record stays
visible — surfaced as an expired card rather than vanishing — but can
never be resumed. Failures never fail a turn: callers persist
best-effort and degrade to live-only cards.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol, runtime_checkable

LOGGER = logging.getLogger(__name__)

PER_SESSION_CAP = 50
HISTORY_WINDOW_DAYS = 30
INBOX_LIMIT = 100

# SPEC-080 R-1: ``answered`` is the clarification resolution status (a
# read-only park carries no approve/deny decision), so the durable-record
# status vocabulary spans both park kinds.
CONFIRMATION_STATUSES = frozenset(
    {"pending", "approved", "denied", "expired", "answered"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_record(
    confirm_id: str,
    session_id: str,
    owner_user_id: str,
    pending_calls: list[dict[str, Any]],
    action: str | None,
    turn_index: int | None = None,
    flow_summary: dict[str, Any] | None = None,
    approval_kind: str | None = None,
    message: str | None = None,
    park_kind: str = "confirmation",
    questions: list[dict[str, Any]] | None = None,
    plan_id: str | None = None,
    step_index: int | None = None,
    step_count: int | None = None,
    plan_summary: str | None = None,
) -> dict[str, Any]:
    """Shape the parked record written before the request frame flows."""
    return {
        "confirm_id": confirm_id,
        "session_id": session_id,
        "owner_user_id": owner_user_id,
        "pending_calls": list(pending_calls),
        "action": action,
        # SPEC-033 R-1: the parking turn ordinal (same convention as
        # SPEC-025 evidence turn_index) so seeded cards anchor under the
        # exchange that parked them. None for pre-spec records.
        "turn_index": turn_index,
        # SPEC-051 R-6: the card-level browser-flow headline (skill intent,
        # origin, risk_class) captured at park time so the approvals inbox
        # and session detail replay the same workflow framing after any
        # re-login. None for non-browser cards and pre-spec records.
        "flow_summary": flow_summary,
        # SPEC-054 R-1: the declared kind of the parked batch (flow/action) so
        # a replayed card states its own kind rather than inferring it; and
        # R-4: the top-line card message, persisted so every surface rendering
        # from this record shows the same message the live card did. Both None
        # for records that predate the columns.
        "approval_kind": approval_kind,
        "message": message,
        # SPEC-080 R-1: the park discriminator ("confirmation" | "clarification")
        # so the shared durable store tells a mutating approval card from a
        # read-only clarification card, and ``questions`` carries the projected
        # clarification batch so the owner's card survives re-login. A
        # clarification never enters the approver inbox (it has no approver);
        # existing rows default to "confirmation" via the column DEFAULT.
        "park_kind": park_kind,
        "questions": list(questions) if questions else None,
        # SPEC-081 R-4: the multi-step remediation-plan correlation captured at
        # park time so the approver inbox and the re-loaded owner transcript
        # render 'Step i of N — <summary>' identically to the live
        # agent-stream-event v15 frame (the flow_summary/approval_kind
        # precedent). All None for a single-proposal remediation, any
        # non-remediation confirmation, and records parked before the columns
        # existed. Display/correlation only — never a security input.
        "plan_id": plan_id,
        "step_index": step_index,
        "step_count": step_count,
        "plan_summary": plan_summary,
        "status": "pending",
        "parked_at": _utc_now_iso(),
        "decider_user_id": None,
        "decision": None,
        "decided_at": None,
    }


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class ConfirmationRecordStore(Protocol):
    """Public interface for confirmation record backends."""

    @property
    def backend_name(self) -> str: ...

    def save_parked(self, record: dict[str, Any]) -> None: ...

    def mark_resolved(
        self,
        session_id: str,
        confirm_id: str,
        status: str,
        decider_user_id: str | None,
        decision: str | None,
    ) -> None: ...

    def expire_stale_pending(
        self, stale_after_seconds: float
    ) -> list[dict[str, Any]]: ...

    def load_for_session(self, session_id: str) -> list[dict[str, Any]]: ...

    def load_record(
        self, session_id: str, confirm_id: str
    ) -> dict[str, Any] | None: ...

    def load_pending_for_session(self, session_id: str) -> dict[str, Any] | None: ...

    def load_pending_inbox(self) -> list[dict[str, Any]]: ...

    def load_inbox_history(
        self, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]: ...

    def delete_session(self, session_id: str) -> bool: ...

    def is_ready(self) -> bool: ...


# ---------------------------------------------------------------------------
# In-memory backend
# ---------------------------------------------------------------------------


class InMemoryConfirmationRecordStore:
    """In-memory confirmation records.

    Single-replica and non-persistent; suitable for development, CI, and
    as a fallback when Postgres is unreachable.
    """

    backend_name = "memory"

    def __init__(self) -> None:
        self._by_confirm_id: dict[str, dict[str, Any]] = {}

    def save_parked(self, record: dict[str, Any]) -> None:
        self._by_confirm_id[record["confirm_id"]] = dict(record)
        self._evict_over_cap(record["session_id"])

    def mark_resolved(
        self,
        session_id: str,
        confirm_id: str,
        status: str,
        decider_user_id: str | None,
        decision: str | None,
    ) -> None:
        record = self._by_confirm_id.get(confirm_id)
        if record is None or record["session_id"] != session_id:
            return
        # A confirmation resolves exactly once (SPEC-031 R-4): the
        # claim-time write owns the outcome, later writes are no-ops.
        if record["status"] != "pending":
            return
        record["status"] = status
        record["decider_user_id"] = decider_user_id
        record["decision"] = decision
        record["decided_at"] = _utc_now_iso()

    def expire_stale_pending(
        self, stale_after_seconds: float
    ) -> list[dict[str, Any]]:
        """Close pending confirmation parks past the HITL TTL (SPEC-087 R-1).

        TTL alone is the authority — no registry/session consultation — so
        the sweep is multi-replica-safe; the claim-once ``mark_resolved``
        keeps a racing approve/sweep to exactly one outcome. ``0`` closes
        every pending confirmation (bridging disabled: no live park can
        exist). Clarification rows are out of scope (SPEC-087 Non-Goals).
        Returns the reconciled (session_id, confirm_id) pairs for logging.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=max(stale_after_seconds, 0)
        )
        reconciled: list[dict[str, Any]] = []
        for record in list(self._by_confirm_id.values()):
            if record["status"] != "pending":
                continue
            if record.get("park_kind", "confirmation") != "confirmation":
                continue
            try:
                parked = datetime.fromisoformat(
                    str(record.get("parked_at") or "").replace("Z", "+00:00")
                )
            except ValueError:
                continue
            if parked > cutoff:
                continue
            self.mark_resolved(
                record["session_id"],
                record["confirm_id"],
                "expired",
                None,
                None,
            )
            if record["status"] == "expired":
                reconciled.append(
                    {
                        "session_id": record["session_id"],
                        "confirm_id": record["confirm_id"],
                    }
                )
        return reconciled

    def load_for_session(self, session_id: str) -> list[dict[str, Any]]:
        rows = [
            dict(record)
            for record in self._by_confirm_id.values()
            if record["session_id"] == session_id
        ]
        rows.sort(key=lambda record: record["parked_at"])
        return rows

    def load_record(
        self, session_id: str, confirm_id: str
    ) -> dict[str, Any] | None:
        record = self._by_confirm_id.get(confirm_id)
        if record is None or record["session_id"] != session_id:
            return None
        return dict(record)

    def load_pending_for_session(self, session_id: str) -> dict[str, Any] | None:
        rows = self.load_for_session(session_id)
        for record in reversed(rows):
            if record["status"] == "pending":
                return record
        return None

    def load_pending_inbox(self) -> list[dict[str, Any]]:
        rows = [
            dict(record)
            for record in self._by_confirm_id.values()
            if record["status"] == "pending"
            # SPEC-080 R-1: a clarification has no approver, so it never
            # enters the approver inbox — only confirmation cards do.
            and record.get("park_kind", "confirmation") == "confirmation"
        ]
        rows.sort(key=lambda record: record["parked_at"], reverse=True)
        return rows[:INBOX_LIMIT]

    def load_inbox_history(
        self, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        cutoff = datetime.now(timezone.utc) - timedelta(days=HISTORY_WINDOW_DAYS)
        rows = []
        for record in self._by_confirm_id.values():
            if record["status"] == "pending":
                continue
            # SPEC-080 R-1: inbox history is the approver's; a clarification
            # (no approver) is excluded, matching the Postgres WHERE filter.
            if record.get("park_kind", "confirmation") != "confirmation":
                continue
            decided = record.get("decided_at") or ""
            try:
                stamp = datetime.fromisoformat(decided.replace("Z", "+00:00"))
            except ValueError:
                continue
            if stamp < cutoff:
                continue
            rows.append(dict(record))
        # Newest first with a confirm_id tiebreak so paging is stable.
        rows.sort(
            key=lambda record: (record["parked_at"], record["confirm_id"]),
            reverse=True,
        )
        return rows[offset : offset + limit], len(rows)

    def delete_session(self, session_id: str) -> bool:
        doomed = [
            confirm_id
            for confirm_id, record in self._by_confirm_id.items()
            if record["session_id"] == session_id
        ]
        for confirm_id in doomed:
            del self._by_confirm_id[confirm_id]
        return bool(doomed)

    def is_ready(self) -> bool:
        return True

    def _evict_over_cap(self, session_id: str) -> None:
        rows = self.load_for_session(session_id)
        if len(rows) <= PER_SESSION_CAP:
            return
        for record in rows[: len(rows) - PER_SESSION_CAP]:
            self._by_confirm_id.pop(record["confirm_id"], None)


# ---------------------------------------------------------------------------
# Postgres backend
# ---------------------------------------------------------------------------


_CONFIRMATION_RECORDS_DDL = """
CREATE TABLE IF NOT EXISTS confirmation_records (
    confirm_id      TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    owner_user_id   TEXT NOT NULL,
    pending_calls   JSONB NOT NULL,
    action          TEXT,
    status          TEXT NOT NULL,
    parked_at       TIMESTAMPTZ NOT NULL,
    decider_user_id TEXT,
    decision        TEXT,
    decided_at      TIMESTAMPTZ,
    turn_index      INTEGER,
    flow_summary    JSONB,
    approval_kind   TEXT,
    message         TEXT,
    park_kind       TEXT NOT NULL DEFAULT 'confirmation',
    questions       JSONB
);
CREATE INDEX IF NOT EXISTS idx_confirmation_records_session
    ON confirmation_records (session_id, parked_at);
CREATE INDEX IF NOT EXISTS idx_confirmation_records_status
    ON confirmation_records (status, parked_at);
"""

# SPEC-033 R-1: clusters whose table predates the turn-anchoring column
# migrate in place at startup; pre-spec rows stay NULL and keep the
# legacy newest-turn anchoring.
_ADD_TURN_INDEX_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS turn_index INTEGER
"""

# SPEC-051 R-6: clusters whose table predates the flow-headline column
# migrate in place at startup; pre-spec rows stay NULL and render with
# the legacy tool-action framing (no flow headline).
_ADD_FLOW_SUMMARY_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS flow_summary JSONB
"""

# SPEC-054 R-1/R-4: clusters whose table predates the declared-kind and
# card-message columns migrate in place at startup; pre-spec rows stay NULL,
# render with today's tool-level framing (no declared kind) and no message
# line — never a broken or empty artifact.
_ADD_APPROVAL_KIND_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS approval_kind TEXT
"""

_ADD_MESSAGE_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS message TEXT
"""

# SPEC-080 R-1: clusters whose table predates the park-kind discriminator and
# the projected-clarification-questions column migrate in place at startup.
# ``park_kind`` defaults to 'confirmation' so every pre-spec row stays a
# confirmation card (never a broken or empty artifact); ``questions`` stays
# NULL for confirmations, which carry no clarification batch.
_ADD_PARK_KIND_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS park_kind TEXT NOT NULL DEFAULT 'confirmation'
"""

_ADD_QUESTIONS_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS questions JSONB
"""

# SPEC-081 R-4: clusters whose table predates the multi-step-plan correlation
# columns migrate in place at startup; pre-spec rows stay NULL and render
# exactly as v0.62.x (no 'Step i of N' line — never a broken or empty artifact).
_ADD_PLAN_ID_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS plan_id TEXT
"""

_ADD_STEP_INDEX_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS step_index INTEGER
"""

_ADD_STEP_COUNT_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS step_count INTEGER
"""

_ADD_PLAN_SUMMARY_COLUMN = """
ALTER TABLE confirmation_records
    ADD COLUMN IF NOT EXISTS plan_summary TEXT
"""

_INSERT_PARKED = """
INSERT INTO confirmation_records (
    confirm_id, session_id, owner_user_id, pending_calls, action,
    status, parked_at, turn_index, flow_summary, approval_kind, message,
    park_kind, questions, plan_id, step_index, step_count, plan_summary
)
VALUES (
    %(confirm_id)s, %(session_id)s, %(owner_user_id)s, %(pending_calls)s,
    %(action)s, 'pending', now(), %(turn_index)s, %(flow_summary)s,
    %(approval_kind)s, %(message)s, %(park_kind)s, %(questions)s,
    %(plan_id)s, %(step_index)s, %(step_count)s, %(plan_summary)s
)
ON CONFLICT (confirm_id) DO NOTHING
"""

_EVICT_OVER_CAP = """
DELETE FROM confirmation_records
 WHERE ctid IN (
     SELECT ctid FROM confirmation_records
      WHERE session_id = %(session_id)s
      ORDER BY parked_at DESC
      OFFSET %(cap)s
 )
"""

# Resolves exactly once (SPEC-031 R-4): the claim-time write owns the
# outcome; a later write (the resume's safety-net write, a racing expiry)
# finds no pending row and becomes a no-op.
_MARK_RESOLVED = """
UPDATE confirmation_records
   SET status = %(status)s,
       decider_user_id = %(decider_user_id)s,
       decision = %(decision)s,
       decided_at = now()
 WHERE session_id = %(session_id)s
   AND confirm_id = %(confirm_id)s
   AND status = 'pending'
"""

_LOAD_FOR_SESSION = """
SELECT confirm_id, session_id, owner_user_id, pending_calls, action,
       status, parked_at, decider_user_id, decision, decided_at,
       turn_index, flow_summary, approval_kind, message, park_kind, questions,
       plan_id, step_index, step_count, plan_summary
  FROM confirmation_records
 WHERE session_id = %(session_id)s
 ORDER BY parked_at ASC
"""

_LOAD_RECORD = """
SELECT confirm_id, session_id, owner_user_id, pending_calls, action,
       status, parked_at, decider_user_id, decision, decided_at,
       turn_index, flow_summary, approval_kind, message, park_kind, questions,
       plan_id, step_index, step_count, plan_summary
  FROM confirmation_records
 WHERE session_id = %(session_id)s
   AND confirm_id = %(confirm_id)s
"""

_LOAD_PENDING_FOR_SESSION = """
SELECT confirm_id, session_id, owner_user_id, pending_calls, action,
       status, parked_at, decider_user_id, decision, decided_at,
       turn_index, flow_summary, approval_kind, message, park_kind, questions,
       plan_id, step_index, step_count, plan_summary
  FROM confirmation_records
 WHERE session_id = %(session_id)s
   AND status = 'pending'
 ORDER BY parked_at DESC
 LIMIT 1
"""

# SPEC-036 R-2: the inbox splits into an always-complete pending queue
# (hiding parked work must stay impossible) and an offset-paginated
# history page with its total. Offset paging is safe here: the window is
# retention-bounded and the sweep only deletes rows aging out of it.
_LOAD_INBOX_PENDING = """
SELECT confirm_id, session_id, owner_user_id, pending_calls, action,
       status, parked_at, decider_user_id, decision, decided_at,
       turn_index, flow_summary, approval_kind, message, park_kind, questions,
       plan_id, step_index, step_count, plan_summary
  FROM confirmation_records
 WHERE status = 'pending'
   AND park_kind = 'confirmation'
 ORDER BY parked_at DESC
 LIMIT %(limit)s
"""

_LOAD_INBOX_HISTORY = """
SELECT confirm_id, session_id, owner_user_id, pending_calls, action,
       status, parked_at, decider_user_id, decision, decided_at,
       turn_index, flow_summary, approval_kind, message, park_kind, questions,
       plan_id, step_index, step_count, plan_summary
  FROM confirmation_records
 WHERE status <> 'pending'
   AND park_kind = 'confirmation'
   AND decided_at >= now() - make_interval(days => %(history_days)s)
 ORDER BY parked_at DESC, confirm_id DESC
 LIMIT %(limit)s OFFSET %(offset)s
"""

_COUNT_INBOX_HISTORY = """
SELECT COUNT(*)
  FROM confirmation_records
 WHERE status <> 'pending'
   AND park_kind = 'confirmation'
   AND decided_at >= now() - make_interval(days => %(history_days)s)
"""

_DELETE_SESSION = """
DELETE FROM confirmation_records
 WHERE session_id = %(session_id)s
RETURNING confirm_id
"""

# Bounded opportunistic sweep (SPEC-017 state-store pattern): reclaim
# resolved rows beyond the inbox history window; piggybacks on writes.
_SWEEP_OLD_RESOLVED = """
DELETE FROM confirmation_records
 WHERE ctid IN (
     SELECT ctid FROM confirmation_records
      WHERE status <> 'pending'
        AND decided_at <= now() - make_interval(days => %(history_days)s)
      LIMIT %(sweep_limit)s
 )
"""

# Startup sweep (SPEC-031): close pending rows that already exceeded the
# HITL confirmation TTL — such a park answers no confirmation on any
# replica (claim raises ConfirmationExpired), so expiring it here is safe
# across replicas. Younger rows stay pending: on a live replica they are
# still answerable, and a single replica's own orphaned parks age past
# the TTL before a later sweep closes them.
_CLOSE_STALE_PENDING = """
UPDATE confirmation_records
   SET status = 'expired', decided_at = now()
 WHERE status = 'pending'
   AND parked_at <= now() - make_interval(secs => %(stale_after_seconds)s)
"""

# Runtime sweep (SPEC-087 R-1): the same claim-once TTL closure as the
# startup sweep, scoped to confirmation parks (clarification reconciliation
# is a noted analog, out of scope) and returning the reconciled pairs for
# structured logging. Triggered on approver-inbox load; TTL alone is the
# authority, so no registry/session consultation and no background task.
_EXPIRE_STALE_PENDING_CONFIRMATIONS = """
UPDATE confirmation_records
   SET status = 'expired', decided_at = now()
 WHERE status = 'pending'
   AND park_kind = 'confirmation'
   AND parked_at <= now() - make_interval(secs => %(stale_after_seconds)s)
RETURNING session_id, confirm_id
"""

_SWEEP_LIMIT = 100

SyncConnectFactory = Callable[[], Iterator[Any]]


def _row_to_record(row: Any) -> dict[str, Any]:
    (
        confirm_id,
        session_id,
        owner_user_id,
        pending_calls,
        action,
        status,
        parked_at,
        decider_user_id,
        decision,
        decided_at,
        turn_index,
        flow_summary,
        approval_kind,
        message,
        park_kind,
        questions,
        plan_id,
        step_index,
        step_count,
        plan_summary,
    ) = row
    return {
        "confirm_id": confirm_id,
        "session_id": session_id,
        "owner_user_id": owner_user_id,
        "pending_calls": pending_calls or [],
        "action": action,
        "status": status,
        "parked_at": _iso(parked_at),
        "decider_user_id": decider_user_id,
        "decision": decision,
        "decided_at": _iso(decided_at),
        "turn_index": turn_index,
        "flow_summary": flow_summary,
        "approval_kind": approval_kind,
        "message": message,
        # SPEC-080 R-1: a NULL park_kind (a row written before the column
        # existed) is a confirmation; the projection defaults it so downstream
        # consumers never see None.
        "park_kind": park_kind or "confirmation",
        "questions": questions,
        # SPEC-081 R-4: the additive plan correlation; NULL for a
        # single-proposal / non-remediation card and for rows written before
        # the columns existed, which render exactly as v0.62.x.
        "plan_id": plan_id,
        "step_index": step_index,
        "step_count": step_count,
        "plan_summary": plan_summary,
    }


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    stamp = value.astimezone(timezone.utc) if value.tzinfo else value.replace(
        tzinfo=timezone.utc
    )
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


class PostgresConfirmationRecordStore:
    """Postgres-backed confirmation records (SPEC-031 R-1).

    Shares the SPEC-016 ``sessions`` database — one database for
    platform-owned agent session state. Connections are opened per
    operation and the ``connect`` factory is injectable so tests can
    substitute a fake driver.
    """

    backend_name = "postgres"

    def __init__(
        self,
        db_url: str,
        connect: SyncConnectFactory | None = None,
    ) -> None:
        self._db_url = db_url
        self._connect = connect or self._default_connect

    @contextmanager
    def _default_connect(self) -> Iterator[Any]:
        import psycopg

        conn = psycopg.connect(self._db_url, autocommit=False)
        try:
            yield conn
        finally:
            conn.close()

    def initialize(self, stale_after_seconds: float = 0.0) -> None:
        """Create the table and close pending rows that can no longer answer.

        ``stale_after_seconds`` is the HITL confirmation TTL: only rows
        parked longer ago than that are closed (they answer no
        confirmation on any replica, live or restarted). ``0`` closes
        every pending row — correct when bridging is disabled, since no
        live park can exist anywhere.
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_CONFIRMATION_RECORDS_DDL)
                cur.execute(_ADD_TURN_INDEX_COLUMN)
                cur.execute(_ADD_FLOW_SUMMARY_COLUMN)
                cur.execute(_ADD_APPROVAL_KIND_COLUMN)
                cur.execute(_ADD_MESSAGE_COLUMN)
                cur.execute(_ADD_PARK_KIND_COLUMN)
                cur.execute(_ADD_QUESTIONS_COLUMN)
                cur.execute(_ADD_PLAN_ID_COLUMN)
                cur.execute(_ADD_STEP_INDEX_COLUMN)
                cur.execute(_ADD_STEP_COUNT_COLUMN)
                cur.execute(_ADD_PLAN_SUMMARY_COLUMN)
                cur.execute(
                    _CLOSE_STALE_PENDING,
                    {"stale_after_seconds": max(stale_after_seconds, 0)},
                )
            conn.commit()

    def save_parked(self, record: dict[str, Any]) -> None:
        from psycopg.types.json import Jsonb

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _INSERT_PARKED,
                    {
                        "confirm_id": record["confirm_id"],
                        "session_id": record["session_id"],
                        "owner_user_id": record["owner_user_id"],
                        "pending_calls": Jsonb(record["pending_calls"]),
                        "action": record["action"],
                        "turn_index": record.get("turn_index"),
                        # psycopg cannot adapt a bare dict; wrap the flow
                        # headline as JSONB when present, else SQL NULL.
                        "flow_summary": (
                            Jsonb(record["flow_summary"])
                            if record.get("flow_summary") is not None
                            else None
                        ),
                        # SPEC-054 R-1/R-4: the declared kind and the card
                        # message are plain TEXT; None maps to SQL NULL, so a
                        # record parked before the columns existed stays valid.
                        "approval_kind": record.get("approval_kind"),
                        "message": record.get("message"),
                        # SPEC-080 R-1: the park discriminator is plain TEXT
                        # (never NULL — make_record defaults it to
                        # 'confirmation'); the projected clarification
                        # questions wrap as JSONB when present, else SQL NULL.
                        "park_kind": record.get("park_kind", "confirmation"),
                        "questions": (
                            Jsonb(record["questions"])
                            if record.get("questions") is not None
                            else None
                        ),
                        # SPEC-081 R-4: the plan correlation rides as plain
                        # TEXT/INTEGER columns; None maps to SQL NULL, so a
                        # record parked before the columns existed stays valid.
                        "plan_id": record.get("plan_id"),
                        "step_index": record.get("step_index"),
                        "step_count": record.get("step_count"),
                        "plan_summary": record.get("plan_summary"),
                    },
                )
                cur.execute(
                    _EVICT_OVER_CAP,
                    {"session_id": record["session_id"], "cap": PER_SESSION_CAP},
                )
                cur.execute(
                    _SWEEP_OLD_RESOLVED,
                    {
                        "history_days": HISTORY_WINDOW_DAYS,
                        "sweep_limit": _SWEEP_LIMIT,
                    },
                )
            conn.commit()

    def mark_resolved(
        self,
        session_id: str,
        confirm_id: str,
        status: str,
        decider_user_id: str | None,
        decision: str | None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _MARK_RESOLVED,
                    {
                        "session_id": session_id,
                        "confirm_id": confirm_id,
                        "status": status,
                        "decider_user_id": decider_user_id,
                        "decision": decision,
                    },
                )
            conn.commit()

    def expire_stale_pending(
        self, stale_after_seconds: float
    ) -> list[dict[str, Any]]:
        """Close pending confirmation parks past the HITL TTL (SPEC-087 R-1).

        One claim-once UPDATE (``status = 'pending'`` in the WHERE clause is
        the guard, same shape as ``_MARK_RESOLVED``); decider/decision stay
        NULL — the same shape the live expiry writes. ``0`` closes every
        pending confirmation, mirroring the startup sweep's disabled-bridge
        semantics.
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _EXPIRE_STALE_PENDING_CONFIRMATIONS,
                    {"stale_after_seconds": max(stale_after_seconds, 0)},
                )
                rows = cur.fetchall()
            conn.commit()
        return [
            {"session_id": row[0], "confirm_id": row[1]} for row in rows
        ]

    def load_for_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_LOAD_FOR_SESSION, {"session_id": session_id})
                rows = cur.fetchall()
            conn.commit()
        return [_row_to_record(row) for row in rows]

    def load_record(
        self, session_id: str, confirm_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _LOAD_RECORD,
                    {"session_id": session_id, "confirm_id": confirm_id},
                )
                row = cur.fetchone()
            conn.commit()
        return _row_to_record(row) if row is not None else None

    def load_pending_for_session(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _LOAD_PENDING_FOR_SESSION, {"session_id": session_id}
                )
                row = cur.fetchone()
            conn.commit()
        return _row_to_record(row) if row is not None else None

    def load_pending_inbox(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _LOAD_INBOX_PENDING, {"limit": INBOX_LIMIT}
                )
                rows = cur.fetchall()
            conn.commit()
        return [_row_to_record(row) for row in rows]

    def load_inbox_history(
        self, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _LOAD_INBOX_HISTORY,
                    {
                        "history_days": HISTORY_WINDOW_DAYS,
                        "limit": limit,
                        "offset": offset,
                    },
                )
                rows = cur.fetchall()
                cur.execute(
                    _COUNT_INBOX_HISTORY,
                    {"history_days": HISTORY_WINDOW_DAYS},
                )
                total_row = cur.fetchone()
            conn.commit()
        total = int(total_row[0]) if total_row is not None else 0
        return [_row_to_record(row) for row in rows], total

    def delete_session(self, session_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_DELETE_SESSION, {"session_id": session_id})
                rows = cur.fetchall()
            conn.commit()
        return bool(rows)

    def is_ready(self) -> bool:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    return cur.fetchone() is not None
        except Exception:
            return False


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def build_confirmation_record_store() -> ConfirmationRecordStore:
    """Create the confirmation record store from environment configuration.

    Reuses the SPEC-017/025 knobs (``AGENT_STATE_STORE_BACKEND`` /
    ``AGENT_STATE_DB_URL``) so the records share the state store's
    lifecycle and durability guarantees. Backend failures fail open: the
    service stays usable on an in-memory store.
    """
    backend = os.getenv("AGENT_STATE_STORE_BACKEND", "memory")

    if backend == "memory":
        return InMemoryConfirmationRecordStore()

    if backend == "postgres":
        db_url = os.getenv("AGENT_STATE_DB_URL", "").strip()
        if not db_url:
            raise ValueError(
                "AGENT_STATE_STORE_BACKEND=postgres requires "
                "AGENT_STATE_DB_URL to be set"
            )
        try:
            store = PostgresConfirmationRecordStore(db_url=db_url)
            # Startup sweep scope mirrors the registry TTL: a park past
            # its confirmation timeout answers nothing on any replica.
            try:
                stale_after_seconds = max(
                    int(os.getenv("AGENT_HITL_CONFIRM_TIMEOUT", "600")), 0
                )
            except ValueError:
                stale_after_seconds = 600
            store.initialize(stale_after_seconds=stale_after_seconds)
            LOGGER.info(
                "confirmation record store: Postgres backend initialized"
            )
            return store
        except Exception as exc:
            LOGGER.warning(
                "confirmation record store: Postgres unavailable (%s), "
                "falling back to in-memory",
                exc,
            )
            return InMemoryConfirmationRecordStore()

    raise ValueError(
        f"Unknown AGENT_STATE_STORE_BACKEND: {backend!r} "
        "(expected 'memory' or 'postgres')"
    )


# Module-level singleton — imported by runtime_kernel.py and the v2 routes.
CONFIRMATION_RECORD_STORE = build_confirmation_record_store()
