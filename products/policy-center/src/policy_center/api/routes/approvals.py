"""Approval API — create, look up, decide (SPEC-089 R-2).

Authentication splits by audience (R-5): create/look-up authenticate the
machine caller (the same bearer dependency as /policy/evaluate); decide
authenticates a human identity-broker JWT via JWKS — the machine token is
never accepted there.

Responses serialize exactly the ``approval.schema.json`` field set (the
client's pydantic model is ``extra="forbid"`` — any added field fails client
validation and denies the held call). Fail-closed error mapping: 401 before
any store access, 400 invalid body, 404 unknown id (never a fabricated
pending), 403 unauthorized decider, 409 truthful ``already_resolved`` on a
settled record, 503 degraded store/bundle — never an approval the caller
could mistake for granted.
"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from policy_center.core.config import PolicyCenterSettings, get_settings
from policy_center.core.metrics import record_bundle_error
from policy_center.core.observability import log_event
from policy_center.services import approvals, policy_engine
from policy_center.services.identity_auth import (
    IdentityContext,
    require_human_identity,
)
from policy_center.services.machine_auth import require_machine

LOGGER = logging.getLogger(__name__)

router = APIRouter()


class ApprovalTarget(BaseModel):
    """Optional resolved target — never carries secret values."""

    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    environment: Literal["snd", "prd"] | None = None
    cluster: str | None = None


class CreateApprovalRequest(BaseModel):
    """The create body the client's PolicyCenterApprovalProvider posts."""

    model_config = ConfigDict(extra="forbid")

    tool: str
    requested_by: str
    idempotency_key: str
    target: ApprovalTarget | None = None
    on_behalf_of: str | None = None
    reason: str | None = None
    policy_matched_rule: str | None = None


class DecisionRequest(BaseModel):
    """The approver's decision — the approver principal comes from the
    verified JWT, never from the body."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "deny"]
    reason: str | None = None


def _store(settings: PolicyCenterSettings) -> approvals.ApprovalStore:
    try:
        return approvals.get_approval_store(settings)
    except approvals.ApprovalStoreUnavailable as exc:
        LOGGER.error("approval store unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "approval_store_unavailable"},
        ) from exc


def _conflict(exc: approvals.ApprovalConflict) -> HTTPException:
    """The SPEC-087 already_resolved posture: the racing decider sees the
    winner's truthful outcome, never a false expired over an approved."""
    record = exc.record
    return HTTPException(
        status_code=409,
        detail={
            "reason": "already_resolved",
            "status": record["status"],
            "approver": record.get("approver"),
            "decided_at": record.get("decided_at"),
        },
    )


@router.post("/approvals")
def create_approval(
    body: CreateApprovalRequest,
    request: Request,
    caller: str = Depends(require_machine),
    settings: PolicyCenterSettings = Depends(get_settings),
) -> dict[str, object]:
    """Create-or-return the pending handle deduped on the idempotency key."""
    store = _store(settings)
    payload = body.model_dump(exclude_none=True)
    try:
        handle = approvals.create_approval(settings, store, payload)
    except approvals.ApprovalStoreUnavailable as exc:
        LOGGER.error("approval create failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "approval_store_unavailable"},
        ) from exc
    log_event(
        LOGGER,
        "policy_center_approval_created",
        caller=caller,
        approval_id=handle["approval_id"],
        status=handle["status"],
        tool=body.tool,
        requested_by=body.requested_by,
        policy_matched_rule=body.policy_matched_rule,
        request_id=request.headers.get("x-request-id"),
    )
    return handle


@router.get("/approvals")
def list_approvals(
    request: Request,
    history_limit: int = Query(default=10, ge=1, le=50),
    history_offset: int = Query(default=0, ge=0),
    identity: IdentityContext = Depends(require_human_identity),
    settings: PolicyCenterSettings = Depends(get_settings),
) -> dict[str, object]:
    """The approver's inbox (SPEC-090 R-1): pending always-complete,
    history paginated. Human-authenticated like decide — the machine token
    is never accepted. The expiry sweep runs before listing, so a past-TTL
    pending never shows as live (TTL stays the only expiry authority)."""
    store = _store(settings)
    try:
        inbox = approvals.list_inbox(store, history_limit, history_offset)
    except approvals.ApprovalStoreUnavailable as exc:
        LOGGER.error("approval inbox list failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "approval_store_unavailable"},
        ) from exc
    log_event(
        LOGGER,
        "policy_center_approvals_listed",
        approver=identity.username,
        pending_count=len(inbox["pending"]),  # type: ignore[arg-type]
        history_count=len(inbox["history"]),  # type: ignore[arg-type]
        history_total=inbox["history_total"],
        request_id=request.headers.get("x-request-id"),
    )
    return inbox


@router.get("/approvals/{approval_id}")
def get_approval(
    approval_id: str,
    caller: str = Depends(require_machine),
    settings: PolicyCenterSettings = Depends(get_settings),
) -> dict[str, object]:
    """Current handle or 404 — a past-TTL pending reports expired (lazily
    reconciled), never a stale pending."""
    store = _store(settings)
    try:
        return approvals.lookup_approval(store, approval_id)
    except approvals.ApprovalNotFound as exc:
        raise HTTPException(status_code=404, detail="approval not found") from exc
    except approvals.ApprovalStoreUnavailable as exc:
        LOGGER.error("approval lookup failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "approval_store_unavailable"},
        ) from exc


@router.post("/approvals/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    body: DecisionRequest,
    request: Request,
    identity: IdentityContext = Depends(require_human_identity),
    settings: PolicyCenterSettings = Depends(get_settings),
) -> dict[str, object]:
    """Record approved/denied with the verified approver, claim-once."""
    store = _store(settings)
    try:
        handle = approvals.decide_approval(
            settings, store, approval_id, identity, body.decision, body.reason
        )
    except approvals.ApprovalNotFound as exc:
        raise HTTPException(status_code=404, detail="approval not found") from exc
    except approvals.ApprovalConflict as exc:
        raise _conflict(exc) from exc
    except approvals.ApprovalForbidden as exc:
        log_event(
            LOGGER,
            "policy_center_approval_forbidden",
            approval_id=approval_id,
            approver=identity.username,
            reason=exc.reason,
            request_id=request.headers.get("x-request-id"),
        )
        raise HTTPException(
            status_code=403, detail={"reason": exc.reason}
        ) from exc
    except policy_engine.PolicyLoadError as exc:
        record_bundle_error("decide")
        LOGGER.error("approval decide unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "policy_bundle_unavailable"},
        ) from exc
    except approvals.ApprovalStoreUnavailable as exc:
        LOGGER.error("approval decide failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "approval_store_unavailable"},
        ) from exc
    log_event(
        LOGGER,
        "policy_center_approval_decided",
        approval_id=approval_id,
        status=handle["status"],
        approver=identity.username,
        requested_by=handle["requested_by"],
        request_id=request.headers.get("x-request-id"),
    )
    return handle