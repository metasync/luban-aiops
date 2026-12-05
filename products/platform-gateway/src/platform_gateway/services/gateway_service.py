from __future__ import annotations

import json
import logging
import platform
from collections.abc import AsyncIterator

import fastapi
import httpx
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import StreamingResponse

from platform_gateway.core.config import PlatformGatewaySettings
from platform_gateway.core.metrics import (
    record_policy_decision,
    record_token_verification,
)
from platform_gateway.metadata import SERVICE_NAME, SERVICE_VERSION
from platform_gateway.schemas.api import IdentityContext
from platform_gateway.services import agent_client
from platform_gateway.services.audit_emitter import build_audit_event, emit_audit_event
from platform_gateway.services.policy_engine import (
    ACTION_REMEDIATE_STAGE,
    PolicyDecision,
    PolicyLoadError,
    bundle_metadata,
    evaluate,
    load_bundle,
)
from platform_gateway.services.token_verifier import TokenVerificationError, verify_token

LOGGER = logging.getLogger(__name__)


def _service_headers(request_id: str) -> dict[str, str]:
    return {"x-request-id": request_id}


def live_status(settings: PlatformGatewaySettings) -> dict[str, str]:
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
    }


def _gateway_tech() -> dict[str, str]:
    # v0.23.4: tech-stack versions underneath the gateway component, for
    # the portal's Settings inventory; the gateway's own version follows
    # the platform version and is already reported as ``version``.
    return {
        "python_version": platform.python_version(),
        "fastapi_version": fastapi.__version__,
    }


async def ready_status(settings: PlatformGatewaySettings) -> dict[str, object]:
    """Readiness: the policy bundle must load and the agent service must respond."""
    try:
        rules = load_bundle(settings)
        agent_health = await agent_client.health(settings)
        return {
            "status": "ok",
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "agent_service": agent_health,
            "policy_rules": len(rules),
            # SPEC-048 R-1: bundle fingerprint on the readiness surface.
            "policy_bundle_sha256": bundle_metadata(settings)["sha256"],
            **_gateway_tech(),
        }
    except httpx.HTTPError as exc:
        return {
            "status": "degraded",
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "agent_service_error": str(exc),
            **_gateway_tech(),
        }
    except PolicyLoadError as exc:
        return {
            "status": "degraded",
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "policy_error": str(exc),
            **_gateway_tech(),
        }


async def runtime_status(settings: PlatformGatewaySettings) -> dict[str, object]:
    payload = dict(await agent_client.runtime_metadata(settings))
    # The platform version rides the runtime surface so probes and the
    # portal's Settings inventory can read it without another endpoint.
    payload["version"] = SERVICE_VERSION
    return payload


async def _identity_leg(
    settings: PlatformGatewaySettings,
    request_id: str,
    method: str,
    path: str,
    payload: dict | None = None,
) -> dict:
    """One identity-service leg under the house proxy error model.

    The identity service's own 4xx postures (invalid or expired code,
    bad refresh token) pass through with their status and detail; 5xx
    and transport failures become a structured 502 — the sign-in
    surface never answers a raw 500 when a leg races a rollout.
    """
    headers = _service_headers(request_id)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.request(
                method,
                f"{settings.identity_service_url}{path}",
                headers=headers,
                json=payload,
            )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code < 500:
            detail = "identity service rejected the request"
            try:
                body = exc.response.json()
                if isinstance(body.get("detail"), str):
                    detail = body["detail"]
            except (ValueError, AttributeError):
                pass
            raise HTTPException(
                status_code=exc.response.status_code, detail=detail
            ) from None
        raise HTTPException(
            status_code=502,
            detail="identity service unavailable — retry the sign-in",
        ) from None
    except httpx.HTTPError:
        raise HTTPException(
            status_code=502,
            detail="identity service unreachable — retry the sign-in",
        ) from None
    return response.json()


async def fetch_login_url(settings: PlatformGatewaySettings, request_id: str) -> dict:
    return await _identity_leg(
        settings, request_id, "GET", "/api/v1/auth/login-url"
    )


async def start_login(settings: PlatformGatewaySettings, request_id: str) -> dict:
    return await _identity_leg(
        settings, request_id, "GET", "/api/v1/auth/login"
    )


async def complete_login(
    settings: PlatformGatewaySettings,
    request_id: str,
    payload: dict,
) -> dict:
    return await _identity_leg(
        settings, request_id, "POST", "/api/v1/auth/callback", payload
    )


async def build_logout_url(
    settings: PlatformGatewaySettings,
    request_id: str,
    payload: dict,
) -> dict:
    return await _identity_leg(
        settings, request_id, "POST", "/api/v1/auth/logout-url", payload
    )


async def refresh_token(
    settings: PlatformGatewaySettings,
    request_id: str,
    payload: dict,
) -> dict:
    return await _identity_leg(
        settings, request_id, "POST", "/api/v1/auth/refresh", payload
    )


async def normalize_identity(
    settings: PlatformGatewaySettings,
    request: Request,
    request_id: str,
) -> dict:
    headers = _service_headers(request_id)
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            f"{settings.identity_service_url}/api/v1/identity/normalize",
            json=await request.json(),
            headers=headers,
        )
    response.raise_for_status()
    return response.json()


async def resolve_request_identity(
    settings: PlatformGatewaySettings,
    request: Request,
    request_id: str,
) -> IdentityContext | None:
    """Resolve identity via local JWT verification.

    - If a bearer token is present, verify it locally (no network call).
    - If auth is required and no valid token, raise 401.
    - If auth is optional and no token, return a synthetic dev identity.
    """
    authorization = request.headers.get("authorization")

    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            record_token_verification("invalid")
            raise HTTPException(status_code=401, detail="malformed authorization header")
        try:
            identity = verify_token(settings, token)
            record_token_verification("valid")
            LOGGER.info(
                "identity verified locally",
                extra={
                    "request_id": request_id,
                    "sub": identity.subject,
                    "username": identity.username,
                    "roles": identity.roles,
                    "authenticated": True,
                    "synthetic": False,
                },
            )
            return identity
        except TokenVerificationError as exc:
            record_token_verification(
                "expired" if exc.detail == "token expired" else "invalid"
            )
            raise HTTPException(status_code=401, detail=exc.detail) from exc

    # No token present.
    record_token_verification("missing")
    if settings.require_auth:
        raise HTTPException(status_code=401, detail="authentication required")

    # Synthetic dev identity (R-4).
    synthetic = IdentityContext(
        subject="dev",
        username=settings.dev_user,
        roles=["developer"],
        groups=[],
    )
    LOGGER.info(
        "using synthetic dev identity",
        extra={
            "request_id": request_id,
            "username": synthetic.username,
            "authenticated": False,
            "synthetic": True,
        },
    )
    return synthetic


def enforce_policy(
    settings: PlatformGatewaySettings,
    identity: IdentityContext,
    action: str,
    request_id: str,
    agent_role: str | None = None,
) -> None:
    """Evaluate the action against the policy bundle; raise 403 on deny (R-3/R-4).

    Verified and synthetic identities take the identical path — the developer
    role is granted access by policy, never by bypass.

    SPEC-074: ``agent_role`` is the optional agent-role axis forwarded to
    ``evaluate()``. It defaults to ``None`` and **no deployed route passes a
    non-``None`` value**: SPEC-073 R-3 keeps the bound role off every wire field,
    so even with the SPEC-076 phase-5 in-process producer the axis stays
    ready-but-inert — it goes live only via the phase-6 wire contract or the
    ``FU-076-c`` in-process evaluation point. A reachability guard test enforces
    the zero-offender invariant.
    """
    decision = evaluate(settings, identity.roles, action, agent_role)
    record_policy_decision(action, decision.decision)
    log_extra = {
        "request_id": request_id,
        "subject": identity.subject,
        "roles": identity.roles,
        "action": action,
        "decision": decision.decision,
        "matched_rule_ids": decision.matched_rule_ids,
    }
    if decision.decision == "deny":
        LOGGER.warning("policy decision", extra=log_extra)
        _emit_policy_decision(settings, identity, action, request_id, decision)
        raise HTTPException(
            status_code=403,
            detail={
                "detail": "action denied by policy",
                "action": action,
                "reason": decision.reason,
            },
        )
    LOGGER.info("policy decision", extra=log_extra)
    _emit_policy_decision(settings, identity, action, request_id, decision)


def _emit_policy_decision(
    settings: PlatformGatewaySettings,
    identity: IdentityContext,
    action: str,
    request_id: str,
    decision: PolicyDecision,
) -> None:
    """Mirror every policy decision to the durable audit trail (SPEC-013 R-3)."""
    emit_audit_event(
        settings,
        build_audit_event(
            "policy_decision",
            request_id,
            decision.decision,
            subject=identity.subject,
            username=identity.username,
            actor=identity.actor,
            roles=identity.roles,
            details={
                "action": action,
                "decision": decision.decision,
                "reason": decision.reason,
                "matched_rule_ids": decision.matched_rule_ids,
            },
        ),
    )


async def create_session(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    skill_target: str | None = None,
    session_type: str = "operation",
    *,
    delegated_token: str | None = None,
) -> dict:
    """Proxy a session create, optionally declaring its skill target (R-4).

    Carries the house mapping like every other proxy here. It previously had
    none, which was harmless while the agent layer could only answer this
    route 201 — but a declared skill target adds a refusal the gateway's own
    body contract cannot catch (a well-formed, in-bounds target with no
    normalizable origin), and letting that surface as an unhandled upstream
    error would answer the operator 500 for what is a 422 they can act on.

    ``session_type`` (SPEC-056 R-1) is relayed to the agent create path; the
    development-session dual-gate itself is enforced at the route, the policy
    boundary, before this proxy is ever reached (R-6 / plan §4).
    """
    try:
        return await agent_client.create_session(
            settings, request_id, user_id, skill_target, session_type,
            **({"delegated_token": delegated_token} if delegated_token else {}),
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail=_upstream_detail(
                    exc, "agent service rejected the session create"
                ),
            ) from exc
        raise HTTPException(
            status_code=502,
            detail=_upstream_detail(exc, "agent service session create failed"),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def get_session(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
    execution: str | None = None,
    execution_cursor: str | None = None,
    page_size: int | None = None,
) -> dict:
    """Proxy a session detail fetch (SPEC-022 R-1).

    Upstream 4xx (unknown/foreign session) passes through unchanged so
    the anti-enumeration 404 reaches the caller; transport failures and
    upstream 5xx map to 502 — the same posture as the delete proxy.

    SPEC-063 R-5a: the optional recovery paging params forward verbatim so
    the portal pages the bounded owner recovery window through this existing
    owner-checked detail. The gateway adds no identity of its own — ``user_id``
    is the token-derived caller, and a foreign session answers the same 404
    whether or not an execution id rides the query.
    """
    try:
        return await agent_client.get_session(
            settings,
            request_id,
            session_id,
            user_id,
            execution=execution,
            execution_cursor=execution_cursor,
            page_size=page_size,
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the session fetch",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service session fetch failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def list_sessions(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    session_type: str | None = None,
) -> dict:
    """Proxy the caller's workspace session list (SPEC-022 R-1).

    ``session_type`` (SPEC-056 R-2) is an optional additive scope forwarded
    upstream verbatim; omitted, every session is returned exactly as before.
    Same posture as the get/delete proxies: upstream 4xx passes through
    unchanged; transport failures and upstream 5xx map to 502.
    """
    try:
        return await agent_client.list_sessions(
            settings, request_id, user_id, session_type
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the session list",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service session list failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def approvals_inbox(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    history_limit: int = 10,
    history_offset: int = 0,
) -> dict:
    """Proxy the approver's cross-session confirmation inbox (SPEC-031 R-3).

    Same posture as the session-list proxy: upstream 4xx passes through
    unchanged; transport failures and upstream 5xx map to 502 so an
    outage can never masquerade as an empty inbox. SPEC-036 R-4: the
    history pagination params forward verbatim.
    """
    try:
        return await agent_client.fetch_approvals_inbox(
            settings, request_id, user_id, history_limit, history_offset
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the approvals inbox",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service approvals inbox failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def list_models(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
) -> dict:
    """Proxy model catalog discovery (SPEC-024 R-2).

    Same posture as the session-list proxy: upstream 4xx passes through
    unchanged; transport failures and upstream 5xx map to 502.
    """
    try:
        return await agent_client.list_models(settings, request_id, user_id)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the model list",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service model list failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def feature_flags(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
) -> dict:
    """Proxy the feature-flag inventory (SPEC-072 R-5).

    Same posture as the model-list proxy: upstream 4xx passes through
    unchanged; transport failures and upstream 5xx map to 502.
    """
    try:
        return await agent_client.feature_flags(settings, request_id, user_id)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the feature flags",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service feature flags failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def delete_session(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
) -> dict:
    """Proxy an owner-only session delete (SPEC-022 R-1).

    Upstream 4xx (unknown/foreign session, parked confirmation) passes
    through unchanged; transport failures and upstream 5xx map to 502 —
    the same posture as the confirm proxy.
    """
    try:
        return await agent_client.delete_session(
            settings, request_id, session_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the session delete",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service session delete failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def update_session_title(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
    title: str,
) -> dict:
    """Proxy an owner session rename (SPEC-039 R-7).

    Upstream 4xx (blank/overlong title, unknown/foreign session) passes
    through unchanged; transport failures and upstream 5xx map to 502.
    """
    try:
        return await agent_client.update_session_title(
            settings, request_id, session_id, user_id, title
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the session rename",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service session rename failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def declare_skill_target(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
    target: str,
) -> dict:
    """Proxy a skill-development target declaration (SPEC-055 R-4).

    Upstream 4xx passes through with the agent's structured detail,
    because the two refusals an operator can actually hit are both
    agent-layer judgements worth reading verbatim: 404 (foreign or
    unknown session, the anti-enumeration posture) and 422 (a target
    with no normalizable origin, which could never be corroborated
    against the session's captured steps). Every 5xx maps to 502 —
    unlike the draft proxy there is no 502/503 passthrough here, since
    a declaration reaches no downstream validation leg that could be
    unconfigured or unreachable.
    """
    try:
        return await agent_client.declare_skill_target(
            settings, request_id, session_id, user_id, target
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail=_upstream_detail(
                    exc, "agent service rejected the skill target"
                ),
            ) from exc
        raise HTTPException(
            status_code=502,
            detail=_upstream_detail(exc, "agent service skill target failed"),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def graduate_session_skill(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
) -> dict:
    """Proxy a session's skill graduation (SPEC-055 R-4).

    The draft proxy's mapping, not the declaration's: upstream 4xx passes
    through with the agent's structured detail — and here the 4xx an
    operator is most likely to hit is a **409**, the agent's deterministic
    blast-radius refusal, whose detail names every guard the trace failed
    and the steps responsible, which is the whole point of surfacing it
    verbatim. Upstream 502/503 pass through too, because unlike a
    declaration a graduation *does* have a validation leg that can be
    unconfigured or unreachable, and an unvalidated draft is never returned;
    any other 5xx and transport failures map to 502.
    """
    try:
        return await agent_client.graduate_session_skill(
            settings, request_id, session_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail=_upstream_detail(
                    exc, "agent service refused the skill graduation"
                ),
            ) from exc
        raise HTTPException(
            status_code=status if status in (502, 503) else 502,
            detail=_upstream_detail(exc, "agent service skill graduation failed"),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def plan_export_request(
    settings: PlatformGatewaySettings, request_id: str, session_id: str,
    user_id: str, plan_id: str | None = None,
) -> dict:
    try:
        return await agent_client.plan_export_request(settings, request_id, session_id, user_id, plan_id)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise HTTPException(
            status_code=status if 400 <= status < 500 or status in (502, 503) else 502,
            detail=_upstream_detail(exc, "agent service rejected the plan export"),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="agent service unavailable") from exc


async def create_skill_draft(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
) -> dict:
    """Proxy a skill-draft generation (SPEC-044 R-1/R-2).

    Upstream 4xx (unknown/foreign session) passes through with the
    agent's structured detail; upstream 502/503 (validation legs
    unreachable/not configured — an unvalidated draft is never
    returned) pass through verbatim; other 5xx and transport failures
    map to 502. The response is passed through verbatim; the gateway
    holds no draft state.
    """
    try:
        return await agent_client.create_skill_draft(
            settings, request_id, session_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail=_upstream_detail(
                    exc, "agent service rejected the skill draft"
                ),
            ) from exc
        raise HTTPException(
            status_code=status if status in (502, 503) else 502,
            detail=_upstream_detail(exc, "agent service skill draft failed"),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def create_incident_skill_draft(
    settings: PlatformGatewaySettings,
    request_id: str,
    incident_id: str,
    user_id: str,
) -> dict:
    """Proxy an incident-anchored skill-draft generation (SPEC-045 R-2).

    House mapping, identical to the session sibling: upstream 4xx
    (unknown incident id, the deterministic 409 triage gate) passes
    through with the agent's structured detail; upstream 502/503
    (validation legs unreachable/not configured — an unvalidated draft
    is never returned) pass through verbatim; other 5xx and transport
    failures map to 502. The response is passed through verbatim; the
    gateway holds no draft state.
    """
    try:
        return await agent_client.create_incident_skill_draft(
            settings, request_id, incident_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail=_upstream_detail(
                    exc, "agent service rejected the incident skill draft"
                ),
            ) from exc
        raise HTTPException(
            status_code=status if status in (502, 503) else 502,
            detail=_upstream_detail(
                exc, "agent service incident skill draft failed"
            ),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


def _upstream_detail(exc: httpx.HTTPStatusError, fallback: str) -> object:
    """The agent's structured detail when present, else the fallback.

    SPEC-043: incident-report creation answers carry the agent's
    structured detail (unknown incident id, not-configured note) so
    surfaces can render the refusal verbatim.
    """
    try:
        payload = exc.response.json()
    except (ValueError, httpx.HTTPError):
        return fallback
    detail = payload.get("detail") if isinstance(payload, dict) else None
    return detail if isinstance(detail, str) and detail else fallback


async def create_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    payload: dict,
    foreign_coverage: str,
) -> dict:
    """Proxy a document create (SPEC-039 R-1, SPEC-043 R-3).

    ``foreign_coverage`` forwards the gateway-computed ``approvals:list``
    capability to the agent as a trusted internal header. Upstream 4xx
    (validation, foreign-session denial, unknown incident id) passes
    through with the agent's structured detail; upstream 502/503
    (transport vs dependency-not-configured) pass through verbatim so
    the creation-time posture reaches the caller; other 5xx and
    transport failures map to 502.
    """
    try:
        return await agent_client.create_document(
            settings, request_id, user_id, payload, foreign_coverage
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail=_upstream_detail(
                    exc, "agent service rejected the document create"
                ),
            ) from exc
        raise HTTPException(
            status_code=status if status in (502, 503) else 502,
            detail=_upstream_detail(exc, "agent service document create failed"),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def list_documents(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    scope: str,
) -> dict:
    """Proxy the document list (SPEC-039 R-2); same posture as the other proxies."""
    try:
        return await agent_client.list_documents(
            settings, request_id, user_id, scope
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the document list",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service document list failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def fetch_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    document_id: str,
    user_id: str,
) -> dict:
    """Proxy a document fetch (SPEC-039 R-2).

    The anti-enumeration 404 for unknown/foreign drafts passes through
    unchanged; transport failures and upstream 5xx map to 502.
    """
    try:
        return await agent_client.fetch_document(
            settings, request_id, document_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the document fetch",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service document fetch failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def publish_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    document_id: str,
    user_id: str,
) -> dict:
    """Proxy the one-way owner publish (SPEC-039 R-1); 4xx passes through."""
    try:
        return await agent_client.publish_document(
            settings, request_id, document_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the document publish",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service document publish failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def delete_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    document_id: str,
    user_id: str,
) -> dict:
    """Proxy the owner-only document delete (SPEC-039 R-1); 4xx passes through."""
    try:
        return await agent_client.delete_document(
            settings, request_id, document_id, user_id
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the document delete",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service document delete failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc


async def chat(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    message: str,
    session_id: str | None,
    delegated_token: str | None = None,
    input_modality: str = "text",
    model: str | None = None,
    remediation_intent: bool = False,
    remediation_profile: str | None = None,
) -> dict:
    """Proxy the non-streaming chat turn to agent-service.

    The upstream status is relayed under the house proxy error model (mirroring
    ``_identity_leg`` and the streaming sibling ``chat_stream``): agent-service's
    own 4xx — an unknown session, a parked confirmation conflict, an unknown
    model — passes through with its status and detail, while 5xx and transport
    failures become a structured 502. The chat surface never answers a raw 500
    when the upstream leg fails closed or races a rollout.

    SPEC-078 R-1: when ``remediation_intent`` is set the coupled flag relays
    verbatim and the turn drives the diagnose→propose→stage composition upstream
    over the staging budget; the fail-closed 4xx (an unknown or diagnosis-only
    profile) passes through under the same error model. The route — not here —
    gates the widening on the reused ``remediate:stage`` action.
    """
    try:
        return await agent_client.chat(
            settings,
            request_id,
            user_id,
            message,
            session_id,
            delegated_token,
            input_modality,
            model,
            remediation_intent,
            remediation_profile,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code < 500:
            detail = "agent service rejected the chat turn"
            try:
                body = exc.response.json()
                if isinstance(body.get("detail"), str):
                    detail = body["detail"]
            except (ValueError, AttributeError):
                pass
            raise HTTPException(
                status_code=exc.response.status_code, detail=detail
            ) from None
        raise HTTPException(
            status_code=502,
            detail="agent service unavailable — retry the chat turn",
        ) from None
    except httpx.HTTPError:
        raise HTTPException(
            status_code=502,
            detail="agent service unreachable — retry the chat turn",
        ) from None


async def diagnose(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    profile: str,
    goal: str,
    session_id: str | None,
    delegated_token: str | None = None,
    model: str | None = None,
    incident_id: str | None = None,
) -> dict:
    """Proxy an operator-invoked bounded read-only diagnosis (SPEC-076 R-7).

    The upstream status is relayed under the house proxy error model (mirroring
    ``_identity_leg``): agent-service's own 4xx — the fail-closed guard, an
    unknown profile or session — passes through with its status and detail,
    while 5xx and transport failures become a structured 502. The diagnose
    surface never answers a raw 500 when the upstream leg fails closed or races
    a rollout.
    """
    try:
        return await agent_client.diagnose(
            settings,
            request_id,
            user_id,
            profile,
            goal,
            session_id,
            delegated_token,
            model,
            incident_id,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code < 500:
            detail = "agent service rejected the diagnosis"
            try:
                body = exc.response.json()
                if isinstance(body.get("detail"), str):
                    detail = body["detail"]
            except (ValueError, AttributeError):
                pass
            raise HTTPException(
                status_code=exc.response.status_code, detail=detail
            ) from None
        raise HTTPException(
            status_code=502,
            detail="agent service unavailable — retry the diagnosis",
        ) from None
    except httpx.HTTPError:
        raise HTTPException(
            status_code=502,
            detail="agent service unreachable — retry the diagnosis",
        ) from None


async def remediate(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    profile: str,
    goal: str,
    diagnosis: str,
    session_id: str | None,
    delegated_token: str | None = None,
    model: str | None = None,
) -> dict:
    """Proxy the operator-initiated diagnose→act staging trigger (SPEC-077 R-1).

    The upstream status is relayed under the house proxy error model (mirroring
    ``_identity_leg``): agent-service's own 4xx — notably the R-2 fail-closed
    guard that refuses a diagnosis-only profile before any staging turn opens —
    passes through with its status and detail, while 5xx and transport failures
    become a structured 502. The trigger surface never answers a raw 500 when
    the upstream leg fails closed or races a rollout.
    """
    try:
        return await agent_client.remediate(
            settings,
            request_id,
            user_id,
            profile,
            goal,
            diagnosis,
            session_id,
            delegated_token,
            model,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code < 500:
            detail = "agent service rejected the remediation trigger"
            try:
                body = exc.response.json()
                if isinstance(body.get("detail"), str):
                    detail = body["detail"]
            except (ValueError, AttributeError):
                pass
            raise HTTPException(
                status_code=exc.response.status_code, detail=detail
            ) from None
        raise HTTPException(
            status_code=502,
            detail="agent service unavailable — retry the remediation",
        ) from None
    except httpx.HTTPError:
        raise HTTPException(
            status_code=502,
            detail="agent service unreachable — retry the remediation",
        ) from None


async def chat_stream(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    message: str,
    session_id: str | None,
    delegated_token: str | None = None,
    input_modality: str = "text",
    model: str | None = None,
    remediation_intent: bool = False,
    remediation_profile: str | None = None,
) -> StreamingResponse:
    """Proxy the chat stream to agent-service.

    The upstream status is checked before the SSE response opens: 4xx
    (unknown session, parked conflict, unknown model) passes through
    unchanged and transport failures or upstream 5xx map to 502, so
    failures surface as HTTP statuses instead of a 200 with an empty
    stream. The tee audits ``chat_completed`` — enriched with the serving
    model from the ``message_end`` frame — only once the turn actually
    completes (SPEC-024 R-4).

    SPEC-078 R-1: when ``remediation_intent`` is set the coupled flag relays
    verbatim onto the SSE query and the upstream drives the conversational
    diagnose→propose→stage composition; its fail-closed 422 (an unknown or
    diagnosis-only profile) surfaces as an HTTP status before any frame is
    yielded. The route — not here — gates the widening on ``remediate:stage``.
    """
    try:
        upstream = await agent_client.open_chat_stream(
            settings,
            request_id,
            identity.username,
            message,
            session_id,
            delegated_token,
            input_modality,
            model,
            remediation_intent,
            remediation_profile,
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            raise HTTPException(
                status_code=status,
                detail="agent service rejected the chat stream",
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service chat stream failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc

    audited = False
    saw_delta = False
    parked = False
    last_frame_session: str | None = None

    async def _stream() -> AsyncIterator[str]:
        nonlocal audited, saw_delta, parked, last_frame_session
        async for chunk in upstream:
            if not audited:
                frame = _extract_message_end(chunk)
                if frame is not None:
                    audited = True
                    _emit_stream_chat_completed(
                        settings, request_id, identity,
                        session_id, input_modality, frame,
                    )
            kind = _frame_type(chunk)
            if kind == "message_delta":
                saw_delta = True
            elif kind in ("confirmation_request", "clarification_request"):
                # SPEC-080 R-3: a parked clarification, like a parked
                # confirmation, ends the stream with no message_end — the turn
                # is not complete, so it stays unattributed until it resumes.
                parked = True
            frame_session = _frame_session_id(chunk)
            if frame_session is not None:
                last_frame_session = frame_session
            yield chunk
        # Normal stream end without a message_end frame (the kernel may
        # close right after the last delta, legacy parity): a turn that
        # produced text still completed, so attribute it with the
        # requested model — resolution is request > pinned > default and
        # unknown ids already failed closed before the stream opened.
        # Parked turns (confirmation_request, no completion yet) and
        # empty streams stay unattributed (SPEC-024 R-4).
        if not audited and saw_delta and not parked:
            _emit_stream_chat_completed(
                settings, request_id, identity,
                last_frame_session or session_id, input_modality, None,
                fallback_model=model,
            )

    return StreamingResponse(_stream(), media_type="text/event-stream")


async def chat_confirm(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    session_id: str,
    confirm_id: str,
    decision: str,
    delegated_token: str | None = None,
    recipient_warning_acknowledged: bool = False,
) -> StreamingResponse:
    """Proxy a parked-confirmation decision to agent-service (SPEC-020 R-3).

    SPEC-030 R-3: before proxying, the bridge evaluates the parked
    batch's policy action against the bundle and enforces the matched
    approval tier (decider role, self-approval); blocked attempts get a
    structured 403, are audited, and leave the parked call parked.
    Upstream 4xx (unknown/expired confirmation, parked session) passes
    through unchanged; transport failures and upstream 5xx map to 502.
    The ``confirmation_decided`` audit event is emitted when the matching
    ``confirmation_result`` frame flows through, so only decisions the
    kernel actually applied reach the durable trail.
    """
    try:
        parked = await agent_client.fetch_pending_confirmation(
            settings, request_id, identity.username, session_id
        )
    except httpx.HTTPError as exc:
        # Fail closed: without the parked state the tier cannot be
        # checked, and bypassing enforcement would run a mutating batch
        # under a weaker guarantee than the bundle promises.
        raise HTTPException(
            status_code=502, detail="approval check unavailable"
        ) from exc
    if decision == "approve" and parked and parked.get("confirm_id") == confirm_id:
        from platform_gateway.services.policy_engine import ACTION_SECRETS_DELIVER

        if any(call.get("tool_name") == "secrets.deliver" for call in parked.get("pending_calls", [])):
            enforce_policy(settings, identity, ACTION_SECRETS_DELIVER, request_id)
    approval_context = _enforce_approval_tier(
        settings, request_id, identity, session_id, confirm_id,
        decision, parked,
    )
    try:
        upstream = await agent_client.open_chat_confirm_stream(
            settings,
            request_id,
            identity.username,
            session_id,
            confirm_id,
            decision,
            delegated_token,
            **({"recipient_warning_acknowledged": True} if recipient_warning_acknowledged else {}),
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            # Pass client errors through unchanged (unknown/expired
            # confirmation, parked session) so operators can tell them
            # apart from an upstream outage. SPEC-031 R-4: a structured
            # upstream body (e.g. already_resolved with the decider and
            # outcome) rides through untouched so the portal can render
            # the resolution instead of an opaque error.
            raise HTTPException(
                status_code=status,
                detail=_upstream_error_detail(
                    exc.response, "agent service rejected the confirmation"
                ),
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service confirm failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc

    audited = False

    async def _stream() -> AsyncIterator[str]:
        nonlocal audited
        async for chunk in upstream:
            if not audited:
                frame = _extract_confirmation_result(chunk)
                if frame is not None and frame.get("confirm_id") == confirm_id:
                    audited = True
                    _emit_confirmation_decided(
                        settings, request_id, identity,
                        session_id, confirm_id, decision, frame,
                        approval_context,
                        _plan_correlation(parked, confirm_id),
                    )
            yield chunk

    return StreamingResponse(_stream(), media_type="text/event-stream")


def _plan_correlation(parked: dict | None, confirm_id: str) -> dict:
    """Audit metadata from the exact trusted park, never request-supplied authority."""
    if not parked or parked.get("confirm_id") != confirm_id or not parked.get("plan_id"):
        return {}
    return {key: parked[key] for key in ("plan_id", "step_index", "step_count", "stage")
            if parked.get(key) is not None}


async def answer_clarification(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    session_id: str,
    clarification_id: str,
    answers: list[dict],
    delegated_token: str | None = None,
    model: str | None = None,
) -> StreamingResponse:
    """Proxy an owner's clarification answer to agent-service (SPEC-080 R-4).

    The sibling to ``chat_confirm`` for the read-only clarification park kind —
    but with NO approval-tier bridge: the session OWNER answers in-line (OQ-5),
    so there is no approver, no distinct-human routing, and no self-approval
    concern to enforce (a clarification carries no authority and admits no
    action). The route gates admission on the existing ``chat`` action (no new
    policy action). SPEC-081 plan-review continuation additionally rechecks
    remediate:stage from trusted park metadata before relaying the answer.
    This still grants no execution approval; the mutation parks separately.

    Upstream 4xx (unknown/expired/parked, an answer that fails validation, a
    mis-routed confirmation park, a structured ``already_resolved`` race) passes
    through unchanged so the portal can render it; transport failures and
    upstream 5xx map to 502. The resumed turn's ``chat_completed`` audit rides
    the tee when its ``message_end`` frame flows through (R-8: no new
    ``event_type`` — the parking/resuming turn stays bracketed by
    ``chat_started`` / ``chat_completed``); a turn that re-parks
    (``clarification_request`` / ``confirmation_request``) or produces no
    completion stays unattributed, exactly as the chat stream tee does.
    """
    # SPEC-081 R-1: a synthetic plan review can widen into staging. Read the
    # trusted park, never a client action hint, and recheck the current identity.
    # This is staging admission, not an approval-tier or execution grant.
    try:
        pending = await agent_client.fetch_pending_confirmation(
            settings, request_id, identity.username, session_id
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="plan review check unavailable") from exc
    abort_only = (
        len(answers) == 1
        and answers[0].get("selected") == ["Abort"]
        and not (answers[0].get("other") or "").strip()
    )
    if (pending and pending.get("confirm_id") == clarification_id
            and pending.get("action") == ACTION_REMEDIATE_STAGE and not abort_only):
        enforce_policy(settings, identity, ACTION_REMEDIATE_STAGE, request_id)
    try:
        upstream = await agent_client.open_clarification_answer_stream(
            settings,
            request_id,
            identity.username,
            session_id,
            clarification_id,
            answers,
            delegated_token,
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if 400 <= status < 500:
            # Pass client errors through unchanged (unknown/expired/parked,
            # validation, mis-routed kind). SPEC-031 R-4: a structured upstream
            # body (already_resolved with the decider and outcome) rides through
            # untouched so the portal can render the resolution.
            raise HTTPException(
                status_code=status,
                detail=_upstream_error_detail(
                    exc.response,
                    "agent service rejected the clarification answer",
                ),
            ) from exc
        raise HTTPException(
            status_code=502, detail="agent service clarification answer failed"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="agent service unavailable"
        ) from exc

    audited = False
    saw_delta = False
    parked = False
    last_frame_session: str | None = None

    async def _stream() -> AsyncIterator[str]:
        nonlocal audited, saw_delta, parked, last_frame_session
        async for chunk in upstream:
            if not audited:
                frame = _extract_message_end(chunk)
                if frame is not None:
                    audited = True
                    _emit_stream_chat_completed(
                        settings, request_id, identity,
                        session_id, "text", frame,
                    )
            kind = _frame_type(chunk)
            if kind == "message_delta":
                saw_delta = True
            elif kind in ("confirmation_request", "clarification_request"):
                # SPEC-080 R-8: a re-park ends the stream with no message_end —
                # the turn is not complete, so it stays unattributed until it
                # resumes, exactly as the chat stream tee treats a park.
                parked = True
            frame_session = _frame_session_id(chunk)
            if frame_session is not None:
                last_frame_session = frame_session
            yield chunk
        if not audited and saw_delta and not parked:
            _emit_stream_chat_completed(
                settings, request_id, identity,
                last_frame_session or session_id, "text", None,
                fallback_model=model,
            )

    return StreamingResponse(_stream(), media_type="text/event-stream")


def _upstream_error_detail(response: httpx.Response, fallback: str) -> object:
    """Preserve a structured upstream error body on passthrough (SPEC-031 R-4).

    The agent-service already_resolved response carries the decider and
    outcome in its ``detail``; relaying it keeps the race observable.
    Anything unparsable degrades to the fallback string.
    """
    try:
        body = response.json()
    except ValueError:
        return fallback
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, (str, dict, list)):
        return detail
    return fallback


def _enforce_approval_tier(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    session_id: str,
    confirm_id: str,
    decision: str,
    parked: dict | None,
) -> dict | None:
    """Enforce the matched approval tier before proxying (SPEC-030 R-3).

    Evaluates the parked batch's bridged action against the bundle. On
    ``require_approval`` an approve needs a designated decider role, and
    the requester cannot approve their own call when the effective
    self-approval rule is false (the tier_2 default); the decider check
    applies to approvals only, so any ``chat:confirm`` holder may still
    deny a parked call to cancel it. Blocked attempts are audited and
    answered with a structured 403; the parked call stays parked.
    Returns the matched approval context (rule id + tier) so the decided
    audit tee can enrich it, or ``None`` when the batch carries no
    approval requirement (no parked state, no bridged action, or an
    allow/deny evaluation).
    """
    if parked is None or decision != "approve":
        return None
    action = parked.get("action")
    if not isinstance(action, str) or not action:
        return None
    result = evaluate(settings, identity.roles, action)
    if result.decision != "require_approval" or result.approval is None:
        return None
    approval = result.approval
    context = {
        "approval_rule_id": (
            result.matched_rule_ids[0] if result.matched_rule_ids else None
        ),
        "approval_tier": approval.tier,
        **_plan_correlation(parked, confirm_id),
    }
    roles = identity.roles or []
    if not set(roles) & set(approval.decided_by_roles):
        _emit_confirmation_blocked(
            settings, request_id, identity, session_id, confirm_id,
            "not_a_designated_approver", context,
        )
        raise HTTPException(
            status_code=403,
            detail={
                "action": action,
                "reason": "not_a_designated_approver",
                "requirement": "require_approval",
                "approval_tier": approval.tier,
            },
        )
    # agent-platform parks the requester's username (its X-User-ID), so
    # the self-approval comparison runs on usernames, not subjects.
    owner_user_id = parked.get("owner_user_id")
    if (
        not approval.effective_self_approval()
        and identity.username
        and owner_user_id == identity.username
    ):
        _emit_confirmation_blocked(
            settings, request_id, identity, session_id, confirm_id,
            "self_approval", context,
        )
        raise HTTPException(
            status_code=403,
            detail={
                "action": action,
                "reason": "self_approval",
                "requirement": "require_approval",
                "approval_tier": approval.tier,
            },
        )
    return context


def _emit_confirmation_blocked(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    session_id: str,
    confirm_id: str,
    reason: str,
    approval_context: dict,
) -> None:
    """Audit a tier-blocked approval attempt (SPEC-030 R-3/R-5).

    The parked call stays parked (nothing was decided), so the blocked
    attempt rides the same ``confirmation_decided`` event type with a
    deny outcome and the block reason in details.
    """
    emit_audit_event(
        settings,
        build_audit_event(
            "confirmation_decided",
            request_id,
            "deny",
            subject=identity.subject,
            username=identity.username,
            actor=identity.actor,
            roles=identity.roles,
            session_id=session_id,
            details={
                "session_id": session_id,
                "confirm_id": confirm_id,
                "decision": "approve",
                "blocked": True,
                "blocked_reason": reason,
                **{key: approval_context[key] for key in ("plan_id", "step_index", "step_count", "stage")
                   if key in approval_context},
                "approval_rule_id": approval_context.get("approval_rule_id"),
                "approval_tier": approval_context.get("approval_tier"),
            },
        ),
    )


def _extract_confirmation_result(chunk: str) -> dict | None:
    """Parse an SSE chunk into a confirmation_result frame, or None."""
    if not chunk.startswith("data: "):
        return None
    try:
        frame = json.loads(chunk.removeprefix("data: ").strip())
    except ValueError:
        return None
    if isinstance(frame, dict) and frame.get("type") == "confirmation_result":
        return frame
    return None


def _extract_message_end(chunk: str) -> dict | None:
    """Parse an SSE chunk into a message_end frame, or None (SPEC-024 R-4)."""
    if not chunk.startswith("data: "):
        return None
    try:
        frame = json.loads(chunk.removeprefix("data: ").strip())
    except ValueError:
        return None
    if isinstance(frame, dict) and frame.get("type") == "message_end":
        return frame
    return None


def _frame_type(chunk: str) -> str | None:
    """Best-effort frame type of an SSE chunk (SPEC-024 R-4 fallback gate)."""
    if not chunk.startswith("data: "):
        return None
    try:
        frame = json.loads(chunk.removeprefix("data: ").strip())
    except ValueError:
        return None
    if isinstance(frame, dict):
        kind = frame.get("type")
        return kind if isinstance(kind, str) else None
    return None


def _frame_session_id(chunk: str) -> str | None:
    """Best-effort session id of an SSE chunk (SPEC-024 R-4 attribution)."""
    if not chunk.startswith("data: "):
        return None
    try:
        frame = json.loads(chunk.removeprefix("data: ").strip())
    except ValueError:
        return None
    if isinstance(frame, dict):
        sid = frame.get("session_id")
        return str(sid) if isinstance(sid, str) and sid else None
    return None


def _emit_stream_chat_completed(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    session_id: str | None,
    input_modality: str,
    frame: dict | None,
    fallback_model: str | None = None,
) -> None:
    """Audit the completed streamed turn with its serving model (SPEC-024 R-4).

    Emitted from the tee when the ``message_end`` frame flows through; a
    stream that closes without one (known kernel edge) still completes the
    turn, so the requested model rides as the fallback attribution.
    """
    frame = frame or {}
    serving_model = frame.get("model")
    if not isinstance(serving_model, str):
        serving_model = fallback_model
    emit_audit_event(
        settings,
        build_audit_event(
            "chat_completed",
            request_id,
            "success",
            details={
                "input_modality": input_modality,
                "model": (
                    serving_model if isinstance(serving_model, str) else None
                ),
            },
            subject=identity.subject,
            username=identity.username,
            actor=identity.actor,
            roles=identity.roles,
            session_id=str(frame.get("session_id") or session_id or ""),
        ),
    )


def _emit_confirmation_decided(
    settings: PlatformGatewaySettings,
    request_id: str,
    identity: IdentityContext,
    session_id: str,
    confirm_id: str,
    decision: str,
    frame: dict,
    approval_context: dict | None = None,
    plan_correlation: dict | None = None,
) -> None:
    """Record the applied decision in the durable audit trail (SPEC-020 R-3).

    SPEC-030 R-5: when the batch matched a ``require_approval`` rule,
    the matched rule id and tier enrich the event (empty for
    non-approval confirmations).
    """
    tool_names = [
        str(call.get("tool_name") or "")
        for call in frame.get("pending_calls") or []
        if isinstance(call, dict)
    ]
    details: dict = {
        "session_id": session_id,
        "confirm_id": confirm_id,
        "decision": decision,
        "tool_names": tool_names,
    }
    if plan_correlation:
        details.update(plan_correlation)
    if approval_context:
        details["approval_rule_id"] = approval_context.get("approval_rule_id")
        details["approval_tier"] = approval_context.get("approval_tier")
    emit_audit_event(
        settings,
        build_audit_event(
            "confirmation_decided",
            request_id,
            "allow" if decision == "approve" else "deny",
            subject=identity.subject,
            username=identity.username,
            actor=identity.actor,
            roles=identity.roles,
            session_id=session_id,
            details=details,
        ),
    )
