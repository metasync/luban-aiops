"""Policy-center approval inbox proxy routes (SPEC-090 R-3).

The operator surface for the tenth product's approvals: a distinct portal
view from the SPEC-031 confirmation inbox, so it gets its own honest route
namespace (``/api/v1/policy-approvals``) and its own bundle actions
(``policy_approvals:list`` / ``policy_approvals:decide``). The caller's own
human ``Authorization`` bearer is forwarded unchanged — policy-center stays
the sole verifier of the decider (ratified OQ-3), so a decision is
attributable to the real human end to end.

Posture mirrors the SPEC-031 approvals-inbox proxy: upstream 4xx passes
through verbatim (including the decision 409 ``already_resolved`` detail and
the 403 denial reason), transport failures and upstream 5xx map to 502 so an
outage can never masquerade as an empty inbox, and an unconfigured
policy-center is a clean 503.
"""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel

from platform_gateway.core.config import PlatformGatewaySettings, get_settings
from platform_gateway.core.observability import log_event
from platform_gateway.core.request_context import resolve_request_id
from platform_gateway.services import policy_center_client
from platform_gateway.services.gateway_service import (
    enforce_policy,
    resolve_request_identity,
)
from platform_gateway.services.policy_engine import (
    ACTION_POLICY_APPROVALS_DECIDE,
    ACTION_POLICY_APPROVALS_LIST,
)

router = APIRouter()
LOGGER = logging.getLogger(__name__)


class DecisionRequest(BaseModel):
    """The decider's verdict, mirrored from the policy-center decide body."""

    decision: Literal["approve", "deny"]
    reason: str | None = None


def _bearer(request: Request) -> str:
    """The caller's own Authorization header, forwarded unchanged (OQ-3)."""
    return request.headers.get("authorization", "")


@router.get("/api/v1/policy-approvals/inbox")
async def policy_approvals_inbox_route(
    request: Request,
    history_limit: int = Query(default=10, ge=1, le=50),
    history_offset: int = Query(default=0, ge=0),
    x_request_id: str | None = Header(default=None),
    settings: PlatformGatewaySettings = Depends(get_settings),
) -> dict:
    """The approver's policy-center inbox (SPEC-090 R-1/R-3).

    ``policy_approvals:list`` is granted to the tier_2 decider roles by the
    bundle; everyone else gets the standard audited policy 403. The pending
    queue stays always-complete; history pagination forwards verbatim.
    """
    request_id = resolve_request_id(x_request_id)
    identity = await resolve_request_identity(settings, request, request_id)
    enforce_policy(settings, identity, ACTION_POLICY_APPROVALS_LIST, request_id)
    inbox = await policy_center_client.fetch_inbox(
        settings, request_id, _bearer(request), history_limit, history_offset
    )
    pending = inbox.get("pending", [])
    history = inbox.get("history", [])
    log_event(
        LOGGER,
        "policy_approvals_inbox_listed",
        request_id=request_id,
        pending_count=len(pending),
        history_count=len(history),
        history_total=inbox.get("history_total", 0),
        user_id=identity.username,  # type: ignore[union-attr]
        authenticated=identity.subject != "dev",  # type: ignore[union-attr]
        roles=identity.roles,  # type: ignore[union-attr]
    )
    return inbox


@router.post("/api/v1/policy-approvals/{approval_id}/decision")
async def policy_approvals_decide_route(
    approval_id: str,
    body: DecisionRequest,
    request: Request,
    x_request_id: str | None = Header(default=None),
    settings: PlatformGatewaySettings = Depends(get_settings),
) -> dict:
    """Proxy a decision to policy-center (SPEC-090 R-1/R-3).

    ``policy_approvals:decide`` gates the hop as defense-in-depth; policy-
    center re-verifies the decider (roles + self-approval) and owns the
    409 already-resolved race outcome, which passes through verbatim.
    """
    request_id = resolve_request_id(x_request_id)
    identity = await resolve_request_identity(settings, request, request_id)
    enforce_policy(settings, identity, ACTION_POLICY_APPROVALS_DECIDE, request_id)
    result = await policy_center_client.submit_decision(
        settings, request_id, _bearer(request), approval_id, body.decision, body.reason
    )
    log_event(
        LOGGER,
        "policy_approval_decision_proxied",
        request_id=request_id,
        approval_id=approval_id,
        decision=body.decision,
        status=result.get("status"),
        user_id=identity.username,  # type: ignore[union-attr]
        authenticated=identity.subject != "dev",  # type: ignore[union-attr]
        roles=identity.roles,  # type: ignore[union-attr]
    )
    return result
