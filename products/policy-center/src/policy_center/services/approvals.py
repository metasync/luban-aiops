"""Approval store and lifecycle (SPEC-089 R-2).

The approval resource is distinct from an execution/operation — nothing is
executed by this service; only ``approved`` lets the caller proceed, so the
client's Article-IV ``Operation`` lifecycle is untouched.

Lifecycle hardening reuses the SPEC-087-hardened patterns (the
``confirmation_records`` precedent):

* **create-dedupe** on the ``idempotency_key`` unique constraint —
  insert-or-return, race included: a repeated held call returns the *same*
  approval, never a re-creation;
* **claim-once decide** — a conditional update guarded on
  ``status = 'pending'`` (and ``expires_at > now()``: the TTL is the authority,
  a past-TTL pending can never be granted);
* **TTL-as-authority expiry** — a past-``expires_at`` pending reports
  ``expired`` via lazy reconciliation on every read plus an opportunistic
  sweep, using the same claim-once guard so a racing approve/sweep resolves to
  exactly one outcome;
* **truthful structured conflict** — a settled record answers
  ``already_resolved`` with its real outcome (never a false ``expired`` over
  an ``approved``).

Unlike agent-platform's fail-open record store, a Postgres failure here is
**fail-closed** (``ApprovalStoreUnavailable`` → 503): silently falling back to
an in-memory store would hide approvals across replicas and could lose a
granted outcome, so the caller denies instead.

Decide authorization (SPEC-030 tier semantics reused): the winning rule is
resolved from the loaded canonical bundle by ``policy_matched_rule``; its
``decided_by_roles`` gate the approver and its ``allow_self_approval`` / tier
default gate self-approval. An unresolvable rule fails closed — the decide is
rejected, never admitted without a known approval requirement.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from importlib import resources
from typing import Any, Protocol, runtime_checkable

from policy_center.core.config import PolicyCenterSettings
from policy_center.core.metrics import record_approval_event
from policy_center.services import policy_engine
from policy_center.services.identity_auth import IdentityContext

LOGGER = logging.getLogger(__name__)

APPROVAL_STATUSES = frozenset({"pending", "approved", "denied", "expired"})
DECISIONS = frozenset({"approve", "deny"})

# The approval.schema.json field set — responses carry nothing beyond it (the
# client's pydantic model is extra="forbid").
_OPTIONAL_FIELDS = (
    "target",
    "idempotency_key",
    "on_behalf_of",
    "reason",
    "approver",
    "policy_matched_rule",
    "expires_at",
    "decided_at",
)


class ApprovalNotFound(Exception):
    """The approval id is unknown (404 — never a fabricated pending)."""


class ApprovalConflict(Exception):
    """The approval is already settled; carries the truthful record (409)."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.record = record
        super().__init__(f"approval already {record['status']}")


class ApprovalForbidden(Exception):
    """The decider is not authorized for this approval (403)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class ApprovalStoreUnavailable(Exception):
    """The durable store cannot serve the request (503 — fail-closed)."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _newest_first(record: dict[str, Any]) -> tuple[str, str]:
    """Deterministic newest-first ordering (ISO strings sort lexicographically)."""
    return (record["created_at"], record["approval_id"])


def serialize(record: dict[str, Any]) -> dict[str, Any]:
    """Project a record onto exactly the approval.schema.json field set."""
    payload: dict[str, Any] = {
        "approval_id": record["approval_id"],
        "status": record["status"],
        "tool": record["tool"],
        "requested_by": record["requested_by"],
        "created_at": record["created_at"],
    }
    for name in _OPTIONAL_FIELDS:
        value = record.get(name)
        if value is None:
            continue
        if name == "target" and isinstance(value, dict):
            value = {k: v for k, v in value.items() if v is not None}
            if not value:
                continue
        payload[name] = value
    return payload


def new_record(payload: dict[str, Any], ttl_seconds: int) -> dict[str, Any]:
    """Shape the pending record a create writes (before dedupe reconciliation)."""
    now = _utc_now()
    return {
        "approval_id": f"apr-{uuid.uuid4().hex}",
        "status": "pending",
        "tool": payload["tool"],
        "target": payload.get("target"),
        "idempotency_key": payload["idempotency_key"],
        "requested_by": payload["requested_by"],
        "on_behalf_of": payload.get("on_behalf_of"),
        "reason": payload.get("reason"),
        "approver": None,
        "policy_matched_rule": payload.get("policy_matched_rule"),
        "created_at": _iso(now),
        "expires_at": _iso(now + timedelta(seconds=ttl_seconds)),
        "decided_at": None,
    }


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class ApprovalStore(Protocol):
    """Public interface for approval backends."""

    @property
    def backend_name(self) -> str: ...

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert-or-return on the idempotency_key unique constraint."""
        ...

    def get(self, approval_id: str) -> dict[str, Any] | None: ...

    def claim_decision(
        self,
        approval_id: str,
        *,
        status: str,
        approver: str,
        reason: str | None,
    ) -> dict[str, Any] | None:
        """Claim-once decide: only a pending, unexpired row is writable."""
        ...

    def claim_expired(self, approval_id: str) -> dict[str, Any] | None:
        """Claim-once expiry: only a pending, past-expires_at row closes."""
        ...

    def expire_stale_pending(self) -> list[str]:
        """Sweep every past-TTL pending row; returns reconciled ids."""
        ...

    def list_pending(self) -> list[dict[str, Any]]:
        """Every live pending record, newest-first (SPEC-090 R-2)."""
        ...

    def list_history(self, limit: int, offset: int) -> list[dict[str, Any]]:
        """One page of settled records (approved/denied/expired), newest-first."""
        ...

    def count_history(self) -> int:
        """Total settled records across all pages (honest history_total)."""
        ...

    def is_ready(self) -> bool: ...


# ---------------------------------------------------------------------------
# In-memory backend
# ---------------------------------------------------------------------------


class InMemoryApprovalStore:
    """In-memory approvals — single-replica, non-persistent (tests/dev).

    A lock makes the claim-once guards atomic, mirroring the Postgres
    conditional updates' semantics exactly.
    """

    backend_name = "memory"

    def __init__(self) -> None:
        self._by_id: dict[str, dict[str, Any]] = {}
        self._by_key: dict[str, str] = {}
        self._lock = threading.Lock()

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            existing_id = self._by_key.get(record["idempotency_key"])
            if existing_id is not None:
                return dict(self._by_id[existing_id])
            self._by_id[record["approval_id"]] = dict(record)
            self._by_key[record["idempotency_key"]] = record["approval_id"]
            return dict(record)

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._by_id.get(approval_id)
            return dict(record) if record is not None else None

    def claim_decision(
        self,
        approval_id: str,
        *,
        status: str,
        approver: str,
        reason: str | None,
    ) -> dict[str, Any] | None:
        with self._lock:
            record = self._by_id.get(approval_id)
            if record is None or record["status"] != "pending":
                return None
            if _parse_iso(record["expires_at"]) <= _utc_now():
                return None
            record["status"] = status
            record["approver"] = approver
            if reason is not None:
                record["reason"] = reason
            record["decided_at"] = _iso(_utc_now())
            return dict(record)

    def claim_expired(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._by_id.get(approval_id)
            if record is None or record["status"] != "pending":
                return None
            if _parse_iso(record["expires_at"]) > _utc_now():
                return None
            record["status"] = "expired"
            record["decided_at"] = _iso(_utc_now())
            if record["reason"] is None:
                record["reason"] = "approval expired"
            return dict(record)

    def expire_stale_pending(self) -> list[str]:
        with self._lock:
            stale = [
                approval_id
                for approval_id, record in self._by_id.items()
                if record["status"] == "pending"
                and _parse_iso(record["expires_at"]) <= _utc_now()
            ]
        reconciled: list[str] = []
        for approval_id in stale:
            if self.claim_expired(approval_id) is not None:
                reconciled.append(approval_id)
        return reconciled

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            records = [
                dict(record)
                for record in self._by_id.values()
                if record["status"] == "pending"
                and _parse_iso(record["expires_at"]) > _utc_now()
            ]
        return sorted(records, key=_newest_first, reverse=True)

    def list_history(self, limit: int, offset: int) -> list[dict[str, Any]]:
        with self._lock:
            records = [
                dict(record)
                for record in self._by_id.values()
                if record["status"] != "pending"
            ]
        return sorted(records, key=_newest_first, reverse=True)[
            offset : offset + limit
        ]

    def count_history(self) -> int:
        with self._lock:
            return sum(
                1 for record in self._by_id.values() if record["status"] != "pending"
            )

    def is_ready(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# Postgres backend
# ---------------------------------------------------------------------------

_COLUMNS = (
    "approval_id, idempotency_key, status, tool, target, requested_by, "
    "on_behalf_of, reason, approver, policy_matched_rule, "
    "created_at, expires_at, decided_at"
)

_INSERT_APPROVAL = f"""
INSERT INTO policy_center_approvals ({_COLUMNS})
VALUES (
    %(approval_id)s, %(idempotency_key)s, %(status)s, %(tool)s, %(target)s,
    %(requested_by)s, %(on_behalf_of)s, %(reason)s, %(approver)s,
    %(policy_matched_rule)s, %(created_at)s, %(expires_at)s, %(decided_at)s
)
ON CONFLICT (idempotency_key) DO NOTHING
"""

_LOAD_BY_KEY = f"""
SELECT {_COLUMNS} FROM policy_center_approvals
 WHERE idempotency_key = %(idempotency_key)s
"""

_LOAD_BY_ID = f"""
SELECT {_COLUMNS} FROM policy_center_approvals
 WHERE approval_id = %(approval_id)s
"""

# Claim-once decide (the SPEC-087 _MARK_RESOLVED shape): the WHERE guard owns
# the outcome — a settled row is never overwritten, and the TTL guard means a
# past-expires_at pending can never be granted even if no sweep has run yet.
_CLAIM_DECISION = f"""
UPDATE policy_center_approvals
   SET status = %(status)s,
       approver = %(approver)s,
       reason = COALESCE(%(reason)s, reason),
       decided_at = now()
 WHERE approval_id = %(approval_id)s
   AND status = 'pending'
   AND expires_at > now()
RETURNING {_COLUMNS}
"""

# Claim-once expiry — the same guard inverted on the TTL, so a racing approve
# and expiry resolve to exactly one outcome (never a false expired over an
# approved).
_CLAIM_EXPIRED = f"""
UPDATE policy_center_approvals
   SET status = 'expired',
       decided_at = now(),
       reason = COALESCE(reason, 'approval expired')
 WHERE approval_id = %(approval_id)s
   AND status = 'pending'
   AND expires_at <= now()
RETURNING {_COLUMNS}
"""

_EXPIRE_STALE_PENDING = f"""
UPDATE policy_center_approvals
   SET status = 'expired',
       decided_at = now(),
       reason = COALESCE(reason, 'approval expired')
 WHERE status = 'pending'
   AND expires_at <= now()
RETURNING approval_id
"""

# SPEC-090 R-2 list queries — the TTL guard keeps the pending queue truthful
# even if a sweep has not run yet; ordering matches the in-memory backend
# (created_at newest-first, approval_id as the deterministic tie-break).
_LIST_PENDING = f"""
SELECT {_COLUMNS} FROM policy_center_approvals
 WHERE status = 'pending'
   AND expires_at > now()
 ORDER BY created_at DESC, approval_id DESC
"""

_LIST_HISTORY = f"""
SELECT {_COLUMNS} FROM policy_center_approvals
 WHERE status <> 'pending'
 ORDER BY created_at DESC, approval_id DESC
 LIMIT %(limit)s OFFSET %(offset)s
"""

_COUNT_HISTORY = """
SELECT count(*) FROM policy_center_approvals
 WHERE status <> 'pending'
"""

SyncConnectFactory = Callable[[], Iterator[Any]]


def _row_to_record(row: Any) -> dict[str, Any]:
    (
        approval_id,
        idempotency_key,
        status,
        tool,
        target,
        requested_by,
        on_behalf_of,
        reason,
        approver,
        policy_matched_rule,
        created_at,
        expires_at,
        decided_at,
    ) = row
    return {
        "approval_id": approval_id,
        "idempotency_key": idempotency_key,
        "status": status,
        "tool": tool,
        "target": target,
        "requested_by": requested_by,
        "on_behalf_of": on_behalf_of,
        "reason": reason,
        "approver": approver,
        "policy_matched_rule": policy_matched_rule,
        "created_at": _db_iso(created_at),
        "expires_at": _db_iso(expires_at),
        "decided_at": _db_iso(decided_at),
    }


def _db_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    stamp = value.astimezone(timezone.utc) if value.tzinfo else value.replace(
        tzinfo=timezone.utc
    )
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


class PostgresApprovalStore:
    """Postgres-backed approvals — policy-center's own database (OQ-2).

    Connections are opened per operation and the ``connect`` factory is
    injectable so tests can substitute a fake driver (the house pattern).
    Every driver failure surfaces as ApprovalStoreUnavailable — fail-closed,
    never a silent in-memory fallback.
    """

    backend_name = "postgres"

    def __init__(
        self, db_url: str, connect: SyncConnectFactory | None = None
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

    def initialize(self) -> None:
        """Apply the additive migration and sweep past-TTL pending rows."""
        ddl = (
            resources.files("policy_center")
            .joinpath("contracts", "policy-center-approvals-v1.sql")
            .read_text()
        )
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(ddl)
                    cur.execute(_EXPIRE_STALE_PENDING)
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _INSERT_APPROVAL,
                        {
                            **{
                                name: record.get(name)
                                for name in (
                                    "approval_id", "idempotency_key", "status",
                                    "tool", "requested_by", "on_behalf_of",
                                    "reason", "approver", "policy_matched_rule",
                                    "created_at", "expires_at", "decided_at",
                                )
                            },
                            "target": (
                                Jsonb(record["target"])
                                if record.get("target") is not None
                                else None
                            ),
                        },
                    )
                    # Insert-or-return: the unique constraint resolves the
                    # race — whoever lost the insert reads the winner's row.
                    cur.execute(
                        _LOAD_BY_KEY,
                        {"idempotency_key": record["idempotency_key"]},
                    )
                    row = cur.fetchone()
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc
        if row is None:  # pragma: no cover — the insert-or-read is atomic
            raise ApprovalStoreUnavailable("approval create returned no row")
        return _row_to_record(row)

    def get(self, approval_id: str) -> dict[str, Any] | None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(_LOAD_BY_ID, {"approval_id": approval_id})
                    row = cur.fetchone()
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc
        return _row_to_record(row) if row is not None else None

    def claim_decision(
        self,
        approval_id: str,
        *,
        status: str,
        approver: str,
        reason: str | None,
    ) -> dict[str, Any] | None:
        return self._claim(
            _CLAIM_DECISION,
            {
                "approval_id": approval_id,
                "status": status,
                "approver": approver,
                "reason": reason,
            },
        )

    def claim_expired(self, approval_id: str) -> dict[str, Any] | None:
        return self._claim(_CLAIM_EXPIRED, {"approval_id": approval_id})

    def _claim(self, sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    row = cur.fetchone()
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc
        return _row_to_record(row) if row is not None else None

    def expire_stale_pending(self) -> list[str]:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(_EXPIRE_STALE_PENDING)
                    rows = cur.fetchall()
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc
        return [row[0] for row in rows]

    def list_pending(self) -> list[dict[str, Any]]:
        return self._list(_LIST_PENDING, None)

    def list_history(self, limit: int, offset: int) -> list[dict[str, Any]]:
        return self._list(_LIST_HISTORY, {"limit": limit, "offset": offset})

    def _list(self, sql: str, params: dict[str, Any] | None) -> list[dict[str, Any]]:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc
        return [_row_to_record(row) for row in rows]

    def count_history(self) -> int:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(_COUNT_HISTORY)
                    row = cur.fetchone()
                conn.commit()
        except Exception as exc:
            raise ApprovalStoreUnavailable(str(exc)) from exc
        return int(row[0]) if row is not None else 0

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

_store_singleton: ApprovalStore | None = None
_store_key: tuple[str, str] | None = None


def get_approval_store(settings: PolicyCenterSettings) -> ApprovalStore:
    """Build (once) the configured store. Postgres failure raises — fail-closed."""
    global _store_singleton, _store_key
    key = (settings.store_backend, settings.db_url)
    if _store_singleton is None or _store_key != key:
        if settings.store_backend == "postgres":
            store = PostgresApprovalStore(db_url=settings.db_url)
            store.initialize()
        else:
            store = InMemoryApprovalStore()
        _store_singleton, _store_key = store, key
    return _store_singleton


def reset_approval_store() -> None:
    """Reset module state (for tests)."""
    global _store_singleton, _store_key
    _store_singleton = None
    _store_key = None


# ---------------------------------------------------------------------------
# Lifecycle orchestration
# ---------------------------------------------------------------------------


def _reconcile(store: ApprovalStore, record: dict[str, Any]) -> dict[str, Any]:
    """Lazy TTL reconciliation — expiry is never hidden behind a stale pending.

    The claim-once expiry guard keeps a racing approve authoritative: if the
    claim finds no past-TTL pending row, the stored truth is re-read.
    """
    if record["status"] != "pending":
        return record
    if _parse_iso(record["expires_at"]) > _utc_now():
        return record
    closed = store.claim_expired(record["approval_id"])
    if closed is not None:
        record_approval_event("expired")
        return closed
    current = store.get(record["approval_id"])
    return current if current is not None else record


def create_approval(
    settings: PolicyCenterSettings, store: ApprovalStore, payload: dict[str, Any]
) -> dict[str, Any]:
    """Create-or-return the pending handle deduped on the idempotency key."""
    candidate = new_record(payload, settings.approval_ttl_seconds)
    stored = store.create(candidate)
    if stored["approval_id"] != candidate["approval_id"]:
        record_approval_event("dedupe")
    else:
        record_approval_event("create")
    return serialize(_reconcile(store, stored))


def lookup_approval(store: ApprovalStore, approval_id: str) -> dict[str, Any]:
    """Current handle or ApprovalNotFound — never a fabricated pending."""
    record = store.get(approval_id)
    if record is None:
        raise ApprovalNotFound(approval_id)
    return serialize(_reconcile(store, record))


def list_inbox(
    store: ApprovalStore, history_limit: int = 10, history_offset: int = 0
) -> dict[str, Any]:
    """The approver's inbox envelope (SPEC-090 R-1).

    The expiry sweep runs first so the queue is truthful — a past-TTL
    pending is settled to expired before listing, never shown as live.
    Pending is always-complete; history is the requested page with an
    honest total (the SPEC-036 R-4 posture).
    """
    store.expire_stale_pending()
    return {
        "pending": [serialize(record) for record in store.list_pending()],
        "history": [
            serialize(record)
            for record in store.list_history(history_limit, history_offset)
        ],
        "history_total": store.count_history(),
    }


def _approval_spec_for_rule(
    settings: PolicyCenterSettings, rule_id: str | None
) -> policy_engine.ApprovalSpec | None:
    """Resolve the winning rule's approval block from the loaded bundle.

    Raises PolicyLoadError when the bundle is unavailable (the route answers
    503 — a decide never proceeds without the policy authority).
    """
    if not rule_id:
        return None
    policy_engine.load_bundle(settings)
    for rule in policy_engine._bundle or []:
        if rule.id == rule_id and rule.enabled and rule.approval is not None:
            return rule.approval
    return None


def decide_approval(
    settings: PolicyCenterSettings,
    store: ApprovalStore,
    approval_id: str,
    identity: IdentityContext,
    decision: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Record approved/denied with the approver principal, claim-once.

    Authorization gates run BEFORE the claim so a rejected decider never
    consumes it; a lost claim answers the truthful settled record.
    """
    record = store.get(approval_id)
    if record is None:
        raise ApprovalNotFound(approval_id)
    record = _reconcile(store, record)
    if record["status"] != "pending":
        raise ApprovalConflict(record)

    spec = _approval_spec_for_rule(settings, record.get("policy_matched_rule"))
    if spec is None:
        # Fail-closed: no resolvable approval requirement, no decide.
        raise ApprovalForbidden("approval_rule_unavailable")
    if not set(identity.roles) & set(spec.decided_by_roles):
        raise ApprovalForbidden("approver_role_required")
    decider_principals = {identity.subject, identity.username}
    requester_principals = {record["requested_by"]}
    if record.get("on_behalf_of"):
        requester_principals.add(record["on_behalf_of"])
    if decider_principals & requester_principals and not spec.effective_self_approval():
        raise ApprovalForbidden("self_approval_forbidden")

    status = "approved" if decision == "approve" else "denied"
    approver = identity.username or identity.subject
    claimed = store.claim_decision(
        approval_id, status=status, approver=approver, reason=reason
    )
    if claimed is None:
        # The claim lost to a racing decide or the TTL — answer the truth.
        current = store.get(approval_id)
        if current is None:
            raise ApprovalNotFound(approval_id)
        raise ApprovalConflict(current)
    record_approval_event(status)
    return serialize(claimed)