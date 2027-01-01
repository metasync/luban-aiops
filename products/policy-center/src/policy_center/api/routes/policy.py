"""Decision API — POST /policy/evaluate (SPEC-089 R-1).

The request model mirrors
``shared/shared-contracts/schemas/policy-center-evaluate-request.schema.json``
field-for-field with ``extra="forbid"`` (the client pins no-extra-fields), and
the response is the engine's ``policy-decision`` v2 object — including the
mirrored ``approval_tier``/``approval`` block the approver side consumes, which
contract tests pin so it is never "simplified away".
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from policy_center.core.config import PolicyCenterSettings, get_settings
from policy_center.core.metrics import record_bundle_error, record_decision
from policy_center.core.observability import log_event
from policy_center.services import policy_engine
from policy_center.services.machine_auth import require_machine

LOGGER = logging.getLogger(__name__)

router = APIRouter()


class EvaluateTarget(BaseModel):
    """Optional resolved target — never carries secret values."""

    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    environment: Literal["snd", "prd"] | None = None
    cluster: str | None = None


class EvaluateRequest(BaseModel):
    """policy-center-evaluate-request v1 (additionalProperties: false)."""

    model_config = ConfigDict(extra="forbid")

    action: str
    subject: str
    roles: list[str]
    principal_kind: Literal["human", "agent", "service"] | None = None
    # As-given agent identity: the SPEC-073 role name where the caller's
    # identity model has one, otherwise its agent identifier (luban-ci-mcp
    # sends agent:<name>). Matched against a rule's optional agent_roles_any.
    agent_role: str | None = None
    on_behalf_of: str | None = None
    environment: Literal["snd", "prd"] | None = None
    risk_tier: Literal[
        "read_only",
        "mutating_snd",
        "mutating_infra",
        "mutating_prod",
        "destructive",
    ] | None = None
    tool_name: str | None = None
    target: EvaluateTarget | None = None
    request: dict[str, Any] | None = Field(default=None)


@router.post("/policy/evaluate")
def evaluate(
    body: EvaluateRequest,
    request: Request,
    caller: str = Depends(require_machine),
    settings: PolicyCenterSettings = Depends(get_settings),
) -> dict[str, object]:
    """Evaluate the caller's namespaced action against the canonical bundle.

    Authentication runs first (401 before any evaluation); an unloadable
    bundle is a 503, never an allow. An unmatched (principal, action) is a
    deny-by-default decision with empty matched_rule_ids — a 200, because a
    deny is a successful decision, not a transport failure.
    """
    try:
        decision = policy_engine.evaluate_delegated(
            settings, body.roles, body.action, body.agent_role
        )
    except policy_engine.PolicyLoadError as exc:
        record_bundle_error("evaluate")
        LOGGER.error("policy evaluation unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "policy_bundle_unavailable"},
        ) from exc

    payload = decision.to_dict()
    payload["subject"] = body.subject
    record_decision(decision.decision)
    log_event(
        LOGGER,
        "policy_center_decision_served",
        caller=caller,
        subject=body.subject,
        action=body.action,
        decision=decision.decision,
        matched_rule_ids=decision.matched_rule_ids,
        agent_role=body.agent_role,
        tool_name=body.tool_name,
        request_id=request.headers.get("x-request-id"),
    )
    return payload