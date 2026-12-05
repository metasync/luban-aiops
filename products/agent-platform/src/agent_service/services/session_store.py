"""Session store with pluggable backends (SPEC-006, SPEC-016).

Provides a Protocol-based interface so the service layer can work with an
in-memory store (dev/CI), a Redis-backed store (legacy deployments), or a
Postgres-backed store (deployed, SPEC-016). Backend selection is driven by
the ``SESSION_STORE_BACKEND`` env var.
"""

from __future__ import annotations

import json
import logging
from copy import deepcopy
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from agent_service.core.metrics import (
    record_session_store_backend,
    record_session_store_error,
    record_session_store_fallback,
)
from agent_service.schemas.api import SessionRecord
from agent_service.services.delegated_identity import VerifiedHuman, session_birth_fields
from agent_service.services.plan_exports import merge_plan_exports, validate_plan_export

LOGGER = logging.getLogger(__name__)

DEFAULT_SESSION_TTL_SECONDS = 3600.0
DEFAULT_SESSION_MAX_ENTRIES = 1000
DEFAULT_SESSION_REDIS_HOST = "127.0.0.1"
DEFAULT_SESSION_REDIS_PORT = 6379
DEFAULT_SESSION_REDIS_DB = 1
REDIS_PING_TIMEOUT_SECONDS = 3.0

_SESSION_KEY_PREFIX = "session:"
_USER_SESSIONS_KEY_PREFIX = "user_sessions:"


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class SessionStore(Protocol):
    """Public interface for session storage backends.

    SPEC-056 R-1: ``session_type`` is a **birth property** — the create path is
    its only writer, so the Protocol deliberately exposes no setter for it. A
    session's type is never promoted, demoted or converted in place, and the
    SPEC-055 declare-target path (the one place an operator re-scopes a live
    session) writes the authoring-trace target row and never this field.
    """

    @property
    def backend_name(self) -> str: ...

    def create_session(
        self,
        user_id: str | None,
        session_id: str | None = None,
        session_type: str = "operation",
        *,
        requester: VerifiedHuman | None = None,
    ) -> SessionRecord: ...

    def get_session(self, session_id: str) -> SessionRecord | None: ...

    def list_sessions_by_user(
        self, user_id: str, session_type: str | None = None
    ) -> list[SessionRecord]:
        """The caller's sessions, optionally scoped to one ``session_type``.

        SPEC-056 R-2/R-4: the filter is **additive and optional** — omitted
        returns every row exactly as before, so a caller that does not send it
        sees legacy behavior. Ownership scoping is unchanged, which is what
        keeps the anti-enumeration posture intact. The Postgres backend
        additionally takes a server-side ``limit`` (its own cap), applied there
        rather than here so the other backends keep returning everything and
        let the service layer sort before capping.
        """
        ...

    def save_plan_export(self, session: SessionRecord, snapshot: dict) -> bool:
        """Append bounded history only if the exact session birth still exists."""
        ...

    def load_plan_exports(self, session: SessionRecord) -> list[dict]: ...

    def delete_session(self, session_id: str) -> bool: ...

    def touch_session(self, session_id: str) -> None:
        """Mark the session active now (SPEC-022 R-1 workspace ordering)."""
        ...

    def set_session_title(self, session_id: str, title: str) -> None:
        """Record the session title once; an existing title is never rewritten."""
        ...

    def update_session_title(self, session_id: str, title: str) -> None:
        """Overwrite the title (SPEC-039 R-7 owner rename).

        Unlike ``set_session_title`` this rewrites an existing title;
        ownership is asserted by the caller before reaching the store.
        """
        ...

    def set_session_model(self, session_id: str, model: str) -> None:
        """Pin the model that resolved for the turn (SPEC-024 R-3, Q-4).

        Overwrites on every resolved turn so the newest selection wins;
        best-effort bookkeeping — a store failure never fails the turn.
        """
        ...

    def is_ready(self) -> bool: ...

    def server_version(self) -> str | None:
        """Backend server/product version for the platform inventory (v0.23.4).

        Informational only — ``None`` when unknown or unreachable; a
        failure here must never affect readiness or request handling.
        """
        ...

    def __len__(self) -> int: ...


# ---------------------------------------------------------------------------
# In-memory backend
# ---------------------------------------------------------------------------


class InMemorySessionStore:
    """In-memory session store with TTL and max-entry eviction.

    Single-replica and non-persistent; suitable for development, CI, and
    as a fallback when Redis is unreachable.
    """

    backend_name = "memory"

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        max_entries: int = DEFAULT_SESSION_MAX_ENTRIES,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._sessions: dict[str, SessionRecord] = {}
        self._last_accessed: dict[str, float] = {}

    def _purge_expired(self, now: float) -> None:
        expired = [
            session_id
            for session_id, accessed_at in self._last_accessed.items()
            if now - accessed_at > self.ttl_seconds
        ]
        for session_id in expired:
            self._sessions.pop(session_id, None)
            self._last_accessed.pop(session_id, None)

    def _evict_oldest(self) -> None:
        while len(self._sessions) > self.max_entries:
            oldest_id = min(self._last_accessed, key=self._last_accessed.get)
            self._sessions.pop(oldest_id, None)
            self._last_accessed.pop(oldest_id, None)

    def create_session(
        self,
        user_id: str | None,
        session_id: str | None = None,
        session_type: str = "operation",
        *,
        requester: VerifiedHuman | None = None,
    ) -> SessionRecord:
        now = time.monotonic()
        self._purge_expired(now)
        record = SessionRecord(
            session_id=session_id or f"ses-{uuid4()}",
            user_id=user_id,
            created_at=datetime.now(timezone.utc),
            last_active_at=datetime.now(timezone.utc),
            session_type=session_type,
            **session_birth_fields(requester, user_id),
        )
        record = self._sessions.setdefault(record.session_id, record)
        self._last_accessed[record.session_id] = now
        self._evict_oldest()
        return record

    def get_session(self, session_id: str) -> SessionRecord | None:
        now = time.monotonic()
        self._purge_expired(now)
        record = self._sessions.get(session_id)
        if record is not None:
            self._last_accessed[session_id] = now
        return record

    def list_sessions_by_user(
        self, user_id: str, session_type: str | None = None
    ) -> list[SessionRecord]:
        now = time.monotonic()
        self._purge_expired(now)
        return [
            record
            for record in self._sessions.values()
            if record.user_id == user_id
            and (session_type is None or record.session_type == session_type)
        ]

    def save_plan_export(self, session: SessionRecord, snapshot: dict) -> bool:
        self._purge_expired(time.monotonic())
        current = self._sessions.get(session.session_id)
        if current is None or (current.created_at, current.user_id) != (session.created_at, session.user_id):
            return False
        current.plan_exports = merge_plan_exports(current.plan_exports, snapshot)
        return True

    def load_plan_exports(self, session: SessionRecord) -> list[dict]:
        self._purge_expired(time.monotonic())
        current = self._sessions.get(session.session_id)
        if current is None or (current.created_at, current.user_id) != (session.created_at, session.user_id):
            return []
        return deepcopy(current.plan_exports)

    def delete_session(self, session_id: str) -> bool:
        record = self._sessions.pop(session_id, None)
        self._last_accessed.pop(session_id, None)
        return record is not None

    def touch_session(self, session_id: str) -> None:
        record = self._sessions.get(session_id)
        if record is not None:
            record.last_active_at = datetime.now(timezone.utc)

    def set_session_title(self, session_id: str, title: str) -> None:
        record = self._sessions.get(session_id)
        if record is not None and record.title is None:
            record.title = title

    def update_session_title(self, session_id: str, title: str) -> None:
        record = self._sessions.get(session_id)
        if record is not None:
            record.title = title

    def set_session_model(self, session_id: str, model: str) -> None:
        record = self._sessions.get(session_id)
        if record is not None:
            record.model = model

    def is_ready(self) -> bool:
        return True

    def server_version(self) -> str | None:
        # No server behind an in-memory store.
        return None

    def __len__(self) -> int:
        return len(self._sessions)


# ---------------------------------------------------------------------------
# Redis backend
# ---------------------------------------------------------------------------


class RedisSessionStore:
    """Redis-backed session store.

    Sessions are stored as JSON blobs keyed by ``session:{session_id}``
    with Redis-native ``EXPIRE`` for TTL.  User-scoped listing uses a
    sorted set ``user_sessions:{user_id}`` scored by ``created_at`` epoch.

    Titles live in a dedicated ``session:title:{session_id}`` key minted
    with ``SET ... NX`` (SPEC-022 R-1 set-once contract): the blob
    read-modify-write path in ``touch_session`` can never clobber a
    minted title, and two concurrent first turns cannot both win.
    """

    backend_name = "redis"

    def __init__(
        self,
        client: "redis.Redis",  # type: ignore[name-defined]  # noqa: F821
        ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
    ) -> None:
        self._client = client
        self.ttl_seconds = int(ttl_seconds)

    def _session_key(self, session_id: str) -> str:
        return f"{_SESSION_KEY_PREFIX}{session_id}"

    def _title_key(self, session_id: str) -> str:
        return f"{_SESSION_KEY_PREFIX}title:{session_id}"

    def _user_key(self, user_id: str) -> str:
        return f"{_USER_SESSIONS_KEY_PREFIX}{user_id}"

    def _serialize(self, record: SessionRecord) -> str:
        payload = record.model_dump(mode="json")
        payload["plan_exports"] = record.plan_exports
        return json.dumps(payload)

    def _deserialize(self, raw: bytes | str) -> SessionRecord | None:
        try:
            return SessionRecord.model_validate_json(raw)
        except Exception:
            return None

    def create_session(
        self,
        user_id: str | None,
        session_id: str | None = None,
        session_type: str = "operation",
        *,
        requester: VerifiedHuman | None = None,
    ) -> SessionRecord:
        record = SessionRecord(
            session_id=session_id or f"ses-{uuid4()}",
            user_id=user_id,
            created_at=datetime.now(timezone.utc),
            last_active_at=datetime.now(timezone.utc),
            session_type=session_type,
            **session_birth_fields(requester, user_id),
        )
        key = self._session_key(record.session_id)
        try:
            if not self._client.set(key, self._serialize(record), nx=True, ex=self.ttl_seconds):
                existing = self.get_session(record.session_id)
                if existing is None:
                    raise RuntimeError("session create conflict unavailable")
                return existing
            if user_id:
                self._client.zadd(
                    self._user_key(user_id),
                    {record.session_id: record.created_at.timestamp()},
                )
        except Exception:
            record_session_store_error("create")
            raise
        return record

    def get_session(self, session_id: str) -> SessionRecord | None:
        key = self._session_key(session_id)
        try:
            raw = self._client.get(key)
            if raw is None:
                return None
            record = self._deserialize(raw)
            if record is not None:
                # Refresh TTL on access.
                self._client.expire(key, self.ttl_seconds)
                self._overlay_title(record)
            return record
        except Exception:
            record_session_store_error("get")
            raise

    def _overlay_title(self, record: SessionRecord) -> None:
        """Merge the atomically-minted title key into the record.

        The blob itself never carries the title, so ``touch_session``'s
        rewrite cannot erase it.
        """
        title_key = self._title_key(record.session_id)
        raw_title = self._client.get(title_key)
        if raw_title is None:
            return
        record.title = (
            raw_title.decode() if isinstance(raw_title, bytes) else raw_title
        )
        self._client.expire(title_key, self.ttl_seconds)

    def list_sessions_by_user(
        self, user_id: str, session_type: str | None = None
    ) -> list[SessionRecord]:
        try:
            session_ids = self._client.zrangebyscore(
                self._user_key(user_id), "-inf", "+inf"
            )
            results: list[SessionRecord] = []
            for sid_bytes in session_ids:
                sid = sid_bytes if isinstance(sid_bytes, str) else sid_bytes.decode()
                record = self.get_session(sid)
                if record is None:
                    continue
                # SPEC-056 R-2: the scope is applied on the deserialized record,
                # so a blob written before the field existed reads back as the
                # Pydantic default (``operation``) and is never dropped.
                if session_type is not None and record.session_type != session_type:
                    continue
                results.append(record)
            return results
        except Exception:
            record_session_store_error("list")
            raise

    def save_plan_export(self, session: SessionRecord, snapshot: dict) -> bool:
        from redis.exceptions import WatchError

        safe = validate_plan_export(snapshot)
        key = self._session_key(session.session_id)
        # Bounded optimistic retries handle unrelated bookkeeping, but never
        # retry a write against a new session birth or recreate a missing key.
        for _ in range(3):
            try:
                with self._client.pipeline() as pipe:
                    pipe.watch(key)
                    raw = pipe.get(key)
                    current = self._deserialize(raw) if raw is not None else None
                    if current is None or (current.created_at, current.user_id) != (session.created_at, session.user_id):
                        return False
                    current.plan_exports = merge_plan_exports(current.plan_exports, safe)
                    pipe.multi()
                    pipe.set(key, self._serialize(current), xx=True, keepttl=True)
                    result = pipe.execute()
                    return bool(result[0])
            except WatchError:
                continue
        raise RuntimeError("plan export store busy")

    def load_plan_exports(self, session: SessionRecord) -> list[dict]:
        raw = self._client.get(self._session_key(session.session_id))
        current = self._deserialize(raw) if raw is not None else None
        if current is None or (current.created_at, current.user_id) != (session.created_at, session.user_id):
            return []
        return deepcopy(current.plan_exports)

    def delete_session(self, session_id: str) -> bool:
        key = self._session_key(session_id)
        try:
            raw = self._client.get(key)
            if raw is None:
                return False
            record = self._deserialize(raw)
            deleted = self._client.delete(key)
            self._client.delete(self._title_key(session_id))
            if record and record.user_id:
                self._client.zrem(self._user_key(record.user_id), session_id)
            return bool(deleted)
        except Exception:
            record_session_store_error("delete")
            raise

    def _update_blob(self, session_id: str, field: str, value: Any) -> None:
        # SPEC-070: a delayed bookkeeping writer must not resurrect or rebind
        # a session that expired or was recreated after its read.
        from redis.exceptions import WatchError

        key = self._session_key(session_id)
        try:
            with self._client.pipeline() as pipe:
                pipe.watch(key)
                raw = pipe.get(key)
                record = self._deserialize(raw) if raw is not None else None
                if record is None:
                    return
                setattr(record, field, value)
                pipe.multi()
                pipe.set(key, self._serialize(record), ex=self.ttl_seconds)
                pipe.execute()
        except WatchError:
            return  # Best-effort bookkeeping, never retry against a new birth.

    def touch_session(self, session_id: str) -> None:
        # The blob never carries the title (it lives in the NX-minted
        # title key), so this read-modify-write can only race on
        # last_active_at, where a lost update is harmless.
        try:
            self._update_blob(session_id, "last_active_at", datetime.now(timezone.utc))
        except Exception:
            record_session_store_error("touch")
            raise

    def set_session_title(self, session_id: str, title: str) -> None:
        try:
            if self._client.get(self._session_key(session_id)) is None:
                return
            # Atomic set-once: NX never overwrites a minted title, and
            # concurrent first turns cannot both win.
            self._client.set(
                self._title_key(session_id),
                title,
                nx=True,
                ex=self.ttl_seconds,
            )
        except Exception:
            record_session_store_error("set_title")
            raise

    def update_session_title(self, session_id: str, title: str) -> None:
        try:
            if self._client.get(self._session_key(session_id)) is None:
                return
            # SPEC-039 R-7: the owner rename overwrites the minted (or
            # previously renamed) title unconditionally.
            self._client.set(
                self._title_key(session_id),
                title,
                ex=self.ttl_seconds,
            )
        except Exception:
            record_session_store_error("update_title")
            raise

    def set_session_model(self, session_id: str, model: str) -> None:
        # The pinned model rides the serialized blob (pydantic default
        # keeps legacy blobs readable); newest resolved selection wins.
        try:
            self._update_blob(session_id, "model", model)
        except Exception:
            record_session_store_error("set_model")
            raise

    def is_ready(self) -> bool:
        try:
            return bool(self._client.ping())
        except Exception:
            return False

    def server_version(self) -> str | None:
        try:
            info = self._client.info("server")
            value = info.get("redis_version")
            return str(value) if value else None
        except Exception:
            return None

    def __len__(self) -> int:
        # Count session keys only (exclude user sorted sets and the
        # session:title:* keys that carry minted titles).
        try:
            keys = self._client.keys(f"{_SESSION_KEY_PREFIX}*")
            return len(
                [
                    key
                    for key in keys
                    if not (
                        key if isinstance(key, str) else key.decode()
                    ).startswith(f"{_SESSION_KEY_PREFIX}title:")
                ]
            )
        except Exception:
            return 0


# ---------------------------------------------------------------------------
# Postgres backend (SPEC-016)
# ---------------------------------------------------------------------------


_SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id       TEXT PRIMARY KEY,
    user_id          TEXT,
    created_at       TIMESTAMPTZ NOT NULL,
    last_accessed_at TIMESTAMPTZ NOT NULL,
    title            TEXT,
    last_active_at   TIMESTAMPTZ,
    model            TEXT,
    session_type     TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user
    ON sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_accessed
    ON sessions (last_accessed_at);
-- SPEC-022 R-1: deployments bootstrapped before the workspace columns
-- existed gain them idempotently (fail-open semantics unchanged).
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS title TEXT;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMPTZ;
-- SPEC-024 R-3: pinned model id per session (Q-4 affinity home).
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS model TEXT;
-- SPEC-056 R-1: the birth-entry discriminator (Chat = operation, Studio =
-- development). Nullable and additive exactly like title/last_active_at/model
-- above: the default is carried by the Pydantic model, not by the DB, and
-- leaving legacy rows NULL is what gives the OQ-2 inference below an
-- idempotency handle. New rows are never NULL — the INSERT sets the column.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS session_type TEXT;
-- SPEC-056 OQ-2: classify every legacy row once. A session that already holds
-- a declared authoring-trace target is development work (defaulting it to
-- operation would mis-file it into the shift-summary picker R-4 exists to
-- protect); everything else is operational. NULL-keyed, so a re-run finds no
-- row to touch. Ordering: the authoring-trace store is built before this one
-- (session_service imports it first), so in practice the table is present and
-- the inference is exact rather than conservative.
--
-- The guard is a DO block with dynamic EXECUTE, and the indirection is
-- load-bearing rather than stylistic: ``to_regclass('authoring_trace_target')``
-- sitting in a plain UPDATE's WHERE clause does **not** protect the statement,
-- because PostgreSQL resolves the relation inside the ``IN (SELECT ... FROM
-- authoring_trace_target)`` subquery at parse-analysis time, before any
-- predicate is evaluated. A cluster whose SPEC-055 authoring-trace DDL had not
-- run would therefore abort the whole schema bootstrap with "relation
-- authoring_trace_target does not exist" instead of skipping the inference --
-- a hard startup failure in exactly the situation the guard exists for.
-- Deferring the text into EXECUTE moves that resolution inside the IF, which is
-- what makes the guard real.
DO $$
BEGIN
    IF to_regclass('authoring_trace_target') IS NOT NULL THEN
        EXECUTE $q$
            UPDATE sessions SET session_type = 'development'
             WHERE session_type IS NULL
               AND session_id IN (SELECT session_id FROM authoring_trace_target)
        $q$;
    END IF;
END
$$;
UPDATE sessions SET session_type = 'operation' WHERE session_type IS NULL;
-- SPEC-070: no identity backfill; legacy rows remain unbound.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS requester_namespace TEXT;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS requester_sub TEXT;
-- SPEC-081: historical export only, never loaded into the execution cursor.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS plan_exports JSONB NOT NULL DEFAULT '[]'::jsonb;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid='sessions'::regclass AND conname='sessions_requester_pair') THEN
        ALTER TABLE sessions ADD CONSTRAINT sessions_requester_pair CHECK (
            (requester_namespace IS NULL AND requester_sub IS NULL) OR
            (requester_namespace IS NOT NULL AND requester_sub IS NOT NULL
             AND length(requester_namespace) BETWEEN 1 AND 256
             AND length(requester_sub) BETWEEN 1 AND 256)
        );
    END IF;
END
$$;
"""

_NOT_EXPIRED = (
    "last_accessed_at > now() - make_interval(secs => %(ttl_seconds)s)"
)

# Conflict-safe insert: reclaim a row whose idle TTL has lapsed but has not
# been swept yet, and no-op against a live conflicting row. The no-op case
# keeps create_named_session's post-create re-read authoritative (foreign
# owner surfaces as 404 instead of a UniqueViolation 500).
#
# SPEC-056 R-1 / plan §6: ``session_type = EXCLUDED.session_type`` belongs in
# the reclaim branch because reclaiming an *expired* row is a fresh creation —
# the old session is gone — so it is born with the new caller's type. A **live**
# conflicting row (the SPEC-015 R-3 idempotent re-triage of a named session)
# keeps its birth type, because the WHERE guard makes the whole DO UPDATE a
# no-op. That guard is the immutability boundary: no code path rewrites the type
# of a session that still exists.
_INSERT_SESSION = """
INSERT INTO sessions (session_id, user_id, created_at, last_accessed_at,
                      session_type, requester_namespace, requester_sub)
VALUES (%(session_id)s, %(user_id)s, %(created_at)s, %(created_at)s,
        %(session_type)s, %(requester_namespace)s, %(requester_sub)s)
ON CONFLICT (session_id) DO UPDATE
   SET user_id = EXCLUDED.user_id,
       created_at = EXCLUDED.created_at,
       last_accessed_at = EXCLUDED.last_accessed_at,
       session_type = EXCLUDED.session_type,
       requester_namespace = EXCLUDED.requester_namespace,
       requester_sub = EXCLUDED.requester_sub,
       plan_exports = '[]'::jsonb
 WHERE sessions.last_accessed_at <= now() - make_interval(secs => %(ttl_seconds)s)
"""

# Idle-TTL refresh folded into the read (one statement, one round trip).
_GET_SESSION = f"""
UPDATE sessions
   SET last_accessed_at = now()
 WHERE session_id = %(session_id)s AND {_NOT_EXPIRED}
RETURNING session_id, user_id, created_at, title, last_active_at, model,
          session_type, requester_namespace, requester_sub
"""

# SPEC-056 R-2/R-4: the optional ``session_type`` scope rides the same query as
# a NULL-tolerant predicate, so an omitted filter is byte-for-byte the legacy
# behavior and a supplied one narrows server-side — which is what makes the
# shift-summary picker's scope uncoercible from the client. COALESCE means a
# NULL row (impossible after the OQ-2 backfill, but harmless if one appeared)
# reads as ``operation``, matching the row mappers, so pre-SPEC-056 work is
# never falsely excluded from operational listings.
_LIST_USER_SESSIONS = f"""
SELECT session_id, user_id, created_at, title, last_active_at, model,
       session_type, requester_namespace, requester_sub
  FROM sessions
 WHERE user_id = %(user_id)s AND {_NOT_EXPIRED}
   AND (%(session_type)s::text IS NULL
        OR COALESCE(session_type, 'operation') = %(session_type)s::text)
 ORDER BY COALESCE(last_active_at, created_at) DESC
 LIMIT %(limit)s
"""

_LOAD_PLAN_EXPORTS = f"""
SELECT plan_exports FROM sessions
 WHERE session_id = %(session_id)s AND created_at = %(created_at)s
   AND user_id IS NOT DISTINCT FROM %(user_id)s AND {_NOT_EXPIRED}
"""

_SAVE_PLAN_EXPORTS = f"""
UPDATE sessions SET plan_exports = %(plan_exports)s::jsonb
 WHERE session_id = %(session_id)s AND created_at = %(created_at)s
   AND user_id IS NOT DISTINCT FROM %(user_id)s AND {_NOT_EXPIRED}
RETURNING session_id
"""

_DELETE_SESSION = """
DELETE FROM sessions
 WHERE session_id = %(session_id)s
RETURNING session_id
"""

# SPEC-022 R-1: workspace bookkeeping. The title is minted once server-side
# (first user turn) and never rewritten, hence the ``title IS NULL`` guard.
_TOUCH_SESSION = f"""
UPDATE sessions
   SET last_active_at = now()
 WHERE session_id = %(session_id)s AND {_NOT_EXPIRED}
"""

_SET_SESSION_TITLE = f"""
UPDATE sessions
   SET title = %(title)s
 WHERE session_id = %(session_id)s AND {_NOT_EXPIRED} AND title IS NULL
"""

# SPEC-039 R-7: the owner rename rewrites any existing title (minted or
# previously renamed); ownership is asserted by the caller, not here.
_UPDATE_SESSION_TITLE = f"""
UPDATE sessions
   SET title = %(title)s
 WHERE session_id = %(session_id)s AND {_NOT_EXPIRED}
"""

# SPEC-024 R-3: the pinned model follows the newest resolved selection
# (unlike the set-once title), so no IS NULL guard.
_SET_SESSION_MODEL = f"""
UPDATE sessions
   SET model = %(model)s
 WHERE session_id = %(session_id)s AND {_NOT_EXPIRED}
"""

_COUNT_SESSIONS = f"""
SELECT COUNT(*) FROM sessions WHERE {_NOT_EXPIRED}
"""

# Bounded opportunistic sweep (SPEC-016 R-1): reclaim expired rows without a
# long-running sweeper; runs piggyback on writes.
_SWEEP_EXPIRED = """
DELETE FROM sessions
 WHERE ctid IN (
     SELECT ctid FROM sessions
      WHERE last_accessed_at <= now() - make_interval(secs => %(ttl_seconds)s)
      LIMIT %(sweep_limit)s
 )
"""

_SWEEP_LIMIT = 100

SyncConnectFactory = Callable[[], Iterator[Any]]


class PostgresSessionStore:
    """Postgres-backed session store (SPEC-016 R-1).

    Semantics mirror the Redis backend: idle TTL refreshed on read, expired
    rows invisible to every query. Connections are opened per operation
    (session traffic is low-volume); the ``connect`` factory is injectable
    so tests can substitute a fake driver.
    """

    backend_name = "postgres"

    def __init__(
        self,
        db_url: str,
        ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        connect: SyncConnectFactory | None = None,
    ) -> None:
        self._db_url = db_url
        self.ttl_seconds = ttl_seconds
        self._connect = connect or self._default_connect

    @contextmanager
    def _default_connect(self) -> Iterator[Any]:
        import psycopg

        conn = psycopg.connect(self._db_url, autocommit=False)
        try:
            yield conn
        finally:
            conn.close()

    def _ttl_params(self) -> dict[str, Any]:
        return {"ttl_seconds": self.ttl_seconds}

    def initialize(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_SESSIONS_DDL)
            conn.commit()

    def create_session(
        self,
        user_id: str | None,
        session_id: str | None = None,
        session_type: str = "operation",
        *,
        requester: VerifiedHuman | None = None,
    ) -> SessionRecord:
        record = SessionRecord(
            session_id=session_id or f"ses-{uuid4()}",
            user_id=user_id,
            created_at=datetime.now(timezone.utc),
            session_type=session_type,
            **session_birth_fields(requester, user_id),
        )
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _INSERT_SESSION,
                        {
                            "session_id": record.session_id,
                            "user_id": record.user_id,
                            "created_at": record.created_at,
                            "session_type": record.session_type,
                            "requester_namespace": record.requester_namespace,
                            "requester_sub": record.requester_sub,
                            **self._ttl_params(),
                        },
                    )
                    cur.execute(
                        _SWEEP_EXPIRED,
                        {
                            **self._ttl_params(),
                            "sweep_limit": _SWEEP_LIMIT,
                        },
                    )
                conn.commit()
        except Exception:
            record_session_store_error("create")
            raise
        return record

    def get_session(self, session_id: str) -> SessionRecord | None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _GET_SESSION,
                        {
                            "session_id": session_id,
                            **self._ttl_params(),
                        },
                    )
                    row = cur.fetchone()
                conn.commit()
        except Exception:
            record_session_store_error("get")
            raise
        if row is None:
            return None
        return SessionRecord(
            session_id=row[0],
            user_id=row[1],
            created_at=row[2],
            title=row[3],
            last_active_at=row[4],
            model=row[5],
            # SPEC-056 R-1: defensive default so a NULL read — impossible once
            # the OQ-2 backfill has run, but harmless if one ever appeared —
            # degrades to ``operation`` rather than erroring.
            session_type=row[6] or "operation",
            requester_namespace=row[7],
            requester_sub=row[8],
        )

    def list_sessions_by_user(
        self, user_id: str, limit: int = 50, session_type: str | None = None
    ) -> list[SessionRecord]:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _LIST_USER_SESSIONS,
                        {
                            "user_id": user_id,
                            "limit": limit,
                            "session_type": session_type,
                            **self._ttl_params(),
                        },
                    )
                    rows = cur.fetchall()
                conn.commit()
        except Exception:
            record_session_store_error("list")
            raise
        return [
            SessionRecord(
                session_id=row[0],
                user_id=row[1],
                created_at=row[2],
                title=row[3],
                last_active_at=row[4],
                model=row[5],
                # Same defensive default as the single-row mapper above.
                session_type=row[6] or "operation",
                requester_namespace=row[7],
                requester_sub=row[8],
            )
            for row in rows
        ]

    def _export_params(self, session: SessionRecord) -> dict:
        return {"session_id": session.session_id, "created_at": session.created_at,
                "user_id": session.user_id, **self._ttl_params()}

    def save_plan_export(self, session: SessionRecord, snapshot: dict) -> bool:
        safe = validate_plan_export(snapshot)
        params = self._export_params(session)
        with self._connect() as conn:
            with conn.cursor() as cur:
                # Serialize concurrent writers; the predicate fences delete,
                # idle expiry, and named-session rebirth without an upsert.
                cur.execute(_LOAD_PLAN_EXPORTS + " FOR UPDATE", params)
                row = cur.fetchone()
                if row is None:
                    return False
                params["plan_exports"] = json.dumps(merge_plan_exports(row[0], safe))
                cur.execute(_SAVE_PLAN_EXPORTS, params)
                saved = cur.fetchone() is not None
            conn.commit()
        return saved

    def load_plan_exports(self, session: SessionRecord) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_LOAD_PLAN_EXPORTS, self._export_params(session))
                row = cur.fetchone()
            conn.commit()
        return deepcopy(row[0]) if row is not None else []

    def delete_session(self, session_id: str) -> bool:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _DELETE_SESSION, {"session_id": session_id}
                    )
                    row = cur.fetchone()
                conn.commit()
        except Exception:
            record_session_store_error("delete")
            raise
        return row is not None

    def touch_session(self, session_id: str) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _TOUCH_SESSION,
                        {"session_id": session_id, **self._ttl_params()},
                    )
                conn.commit()
        except Exception:
            record_session_store_error("touch")
            raise

    def set_session_title(self, session_id: str, title: str) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _SET_SESSION_TITLE,
                        {
                            "session_id": session_id,
                            "title": title,
                            **self._ttl_params(),
                        },
                    )
                conn.commit()
        except Exception:
            record_session_store_error("set_title")
            raise

    def update_session_title(self, session_id: str, title: str) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _UPDATE_SESSION_TITLE,
                        {
                            "session_id": session_id,
                            "title": title,
                            **self._ttl_params(),
                        },
                    )
                conn.commit()
        except Exception:
            record_session_store_error("update_title")
            raise

    def set_session_model(self, session_id: str, model: str) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _SET_SESSION_MODEL,
                        {
                            "session_id": session_id,
                            "model": model,
                            **self._ttl_params(),
                        },
                    )
                conn.commit()
        except Exception:
            record_session_store_error("set_model")
            raise

    def is_ready(self) -> bool:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    return cur.fetchone() is not None
        except Exception:
            return False

    def server_version(self) -> str | None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT current_setting('server_version')")
                    row = cur.fetchone()
            value = row[0] if row else None
            return str(value) if value else None
        except Exception:
            return None

    def __len__(self) -> int:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(_COUNT_SESSIONS, self._ttl_params())
                    row = cur.fetchone()
                conn.commit()
        except Exception:
            return 0
        return int(row[0]) if row else 0


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def _env_float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _env_str(name: str, default: str) -> str:
    return os.getenv(name, default)


def _build_memory_store(ttl: float) -> InMemorySessionStore:
    store = InMemorySessionStore(
        ttl_seconds=ttl,
        max_entries=_env_int("SESSION_MAX_ENTRIES", DEFAULT_SESSION_MAX_ENTRIES),
    )
    record_session_store_backend("memory")
    return store


def _build_postgres_store(db_url: str, ttl: float) -> PostgresSessionStore:
    """Construct and initialize the Postgres backend (SPEC-016 R-2).

    Raises on an unreachable database so the factory can apply the
    fail-open in-memory fallback.
    """
    store = PostgresSessionStore(db_url=db_url, ttl_seconds=ttl)
    store.initialize()
    record_session_store_backend("postgres")
    LOGGER.info("session store: Postgres backend initialized")
    return store


def build_session_store() -> SessionStore:
    """Create the session store based on environment configuration.

    Reads:
        SESSION_STORE_BACKEND: ``memory`` | ``redis`` | ``postgres``
            (default ``memory``; unknown values fail startup, SPEC-016 R-2)
        SESSION_TTL_SECONDS: TTL for all backends (default 3600)
        SESSION_MAX_ENTRIES: max entries for in-memory backend (default 1000)
        SESSION_REDIS_HOST: Redis host (default ``127.0.0.1``)
        SESSION_REDIS_PORT: Redis port (default ``6379``)
        SESSION_REDIS_DB: Redis DB number (default ``1``)
        SESSION_DB_URL: Postgres DSN (required for ``postgres``)

    Backend failures fail open: the service stays usable on an in-memory
    fallback and records ``session_store_fallbacks_total``.
    """
    backend = _env_str("SESSION_STORE_BACKEND", "memory")
    ttl = _env_float("SESSION_TTL_SECONDS", DEFAULT_SESSION_TTL_SECONDS)

    if backend == "memory":
        return _build_memory_store(ttl)

    if backend == "postgres":
        db_url = os.getenv("SESSION_DB_URL", "").strip()
        if not db_url:
            raise ValueError(
                "SESSION_STORE_BACKEND=postgres requires SESSION_DB_URL to be set"
            )
        try:
            return _build_postgres_store(db_url, ttl)
        except Exception as exc:
            LOGGER.warning(
                "session store: Postgres unavailable (%s), falling back to in-memory",
                exc,
            )
            record_session_store_fallback()
            return _build_memory_store(ttl)

    if backend != "redis":
        raise ValueError(
            f"Unknown SESSION_STORE_BACKEND: {backend!r} "
            "(expected 'memory', 'redis', or 'postgres')"
        )

    # Redis backend — attempt connection with timeout.
    try:
        import redis

        client = redis.Redis(
            host=_env_str("SESSION_REDIS_HOST", DEFAULT_SESSION_REDIS_HOST),
            port=_env_int("SESSION_REDIS_PORT", DEFAULT_SESSION_REDIS_PORT),
            db=_env_int("SESSION_REDIS_DB", DEFAULT_SESSION_REDIS_DB),
            socket_timeout=REDIS_PING_TIMEOUT_SECONDS,
            socket_connect_timeout=REDIS_PING_TIMEOUT_SECONDS,
            decode_responses=False,
        )
        client.ping()
        store = RedisSessionStore(client=client, ttl_seconds=ttl)
        record_session_store_backend("redis")
        LOGGER.info(
            "session store: Redis backend connected",
            extra={
                "host": _env_str("SESSION_REDIS_HOST", DEFAULT_SESSION_REDIS_HOST),
                "port": _env_int("SESSION_REDIS_PORT", DEFAULT_SESSION_REDIS_PORT),
                "db": _env_int("SESSION_REDIS_DB", DEFAULT_SESSION_REDIS_DB),
            },
        )
        return store
    except Exception as exc:
        LOGGER.warning(
            "session store: Redis unreachable (%s), falling back to in-memory",
            exc,
        )
        record_session_store_fallback()
        return _build_memory_store(ttl)


# Module-level singleton — imported by session_service.py.
SESSION_STORE = build_session_store()
