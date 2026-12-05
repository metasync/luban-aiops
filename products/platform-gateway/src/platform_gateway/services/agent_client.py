"""Single HTTP client for the platform-owned agent-service contract (v2).

Replaces the dual-backend abstraction (transitional + native) with a direct
binding to the /api/v2/ surface defined in shared/shared-contracts.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from platform_gateway.core.config import PlatformGatewaySettings


def _headers(
    request_id: str,
    user_id: str,
    bearer_token: str | None = None,
) -> dict[str, str]:
    headers = {
        "x-request-id": request_id,
        "X-User-ID": user_id,
    }
    if bearer_token:
        # Forward the delegated token (SPEC-008 R-4) so agent-platform can
        # present a least-privilege credential on its loopback tool calls.
        headers["Authorization"] = f"Bearer {bearer_token}"
    return headers


async def create_session(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    skill_target: str | None = None,
    session_type: str = "operation",
    *,
    delegated_token: str | None = None,
) -> dict:
    """Create a session, optionally declaring its skill target (SPEC-055 R-4).

    No body at all unless there is something to declare: the agent route's
    body is optional, and posting an empty object would only make the
    historical call shape a special case for no benefit. ``session_type``
    (SPEC-056 R-1) rides the body only when it is not the ``operation``
    default, so a body-less Chat create keeps its historical shape exactly
    while a Studio ``development`` create carries the discriminator.
    """
    payload: dict[str, str] = {}
    if skill_target:
        payload["skill_target"] = skill_target
    if session_type and session_type != "operation":
        payload["session_type"] = session_type
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/sessions",
            headers=_headers(request_id, user_id, delegated_token),
            json=payload or None,
        )
    response.raise_for_status()
    return response.json()


async def get_session(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
    execution: str | None = None,
    execution_cursor: str | None = None,
    page_size: int | None = None,
) -> dict:
    """Fetch the owner session detail (SPEC-022 R-1).

    SPEC-063 R-5a: the optional recovery paging params (``execution`` filter,
    opaque ``execution_cursor``, ``page_size``) forward verbatim as upstream
    query params so the portal pages the bounded owner recovery window through
    the existing session detail rather than a worker API. Omitted, the call
    shape is byte-identical to before and the agent returns the un-enriched
    detail. Ownership stays the agent's to enforce against ``user_id`` (the
    token-derived identity): an execution id is never an identity and never
    widens the read.
    """
    params = {
        name: value
        for name, value in (
            ("execution", execution),
            ("execution_cursor", execution_cursor),
            ("page_size", page_size),
        )
        if value is not None
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}",
            headers=_headers(request_id, user_id),
            params=params or None,
        )
    response.raise_for_status()
    return response.json()


async def list_sessions(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    session_type: str | None = None,
) -> dict:
    """The caller's workspace session list (SPEC-022 R-1).

    ``session_type`` (SPEC-056 R-2) is forwarded verbatim as an optional
    upstream query param; omitted, the agent returns every session exactly as
    before, so the historical no-filter call shape is preserved.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/sessions",
            headers=_headers(request_id, user_id),
            params={"session_type": session_type} if session_type else None,
        )
    response.raise_for_status()
    return response.json()


async def list_models(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
) -> dict:
    """Credential-gated model catalog discovery (SPEC-024 R-2)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/models",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def feature_flags(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
) -> dict:
    """Authenticated feature-flag inventory pass-through (SPEC-072 R-5).

    Mirrors ``list_models``: forwards the caller identity to agent-service
    ``GET /api/v2/runtime/flags``. The upstream payload is discovery-safe by
    construction (names + booleans, never a secret value).
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/runtime/flags",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def delete_session(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
) -> dict:
    """Owner-only session delete; upstream 404/409 pass through (SPEC-022 R-1)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.delete(
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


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
    # SPEC-078 R-1: a remediation-intent turn composes the delivered bounded
    # read-only fan-out *then* one executor staging turn, so it rides the longer
    # ``remediate_response_timeout_seconds`` budget (the staging leg's own knob)
    # rather than the plain-chat one — no new knob (plan rollout). A normal turn
    # keeps the chat budget and a byte-identical payload.
    budget = (
        settings.remediate_response_timeout_seconds
        if remediation_intent
        else settings.chat_response_timeout_seconds
    )
    timeout = httpx.Timeout(budget, connect=5.0)
    payload: dict[str, object] = {"message": message}
    if session_id:
        payload["session_id"] = session_id
    # SPEC-022 R-2: modality rides the payload as metadata only.
    payload["input_modality"] = input_modality
    # SPEC-024 R-3: per-turn model selection relays verbatim; the runtime
    # validates it against the credential-gated catalog (fail-closed 422).
    if model:
        payload["model"] = model
    # SPEC-078 R-1: forward the coupled intent flag verbatim only when set, so a
    # turn without it keeps a byte-identical payload and runs the unscoped
    # single-agent path unchanged. agent-service re-checks the profile (known +
    # stageable) fail-closed; no ``agent_role`` crosses the wire (SPEC-073 R-3).
    if remediation_intent:
        payload["remediation_intent"] = True
        payload["remediation_profile"] = remediation_profile
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/chat",
            json=payload,
            headers=_headers(request_id, user_id, delegated_token),
        )
    response.raise_for_status()
    return response.json()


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
    """Proxy the operator-invoked bounded diagnosis (SPEC-076 R-7).

    Mirrors ``chat`` but targets ``POST /api/v2/diagnose`` and uses the longer
    ``diagnose_response_timeout_seconds`` budget: a bounded fan-out runs up to
    ``AGENT_ORCHESTRATION_MAX_STEPS`` member read turns plus a synthesis. The
    delegated token is forwarded so the whole orchestration rides the *one*
    broker exchange (R-3); no ``agent_role`` crosses the wire (SPEC-073 R-3).
    """
    timeout = httpx.Timeout(settings.diagnose_response_timeout_seconds, connect=5.0)
    payload: dict[str, str] = {"profile": profile, "goal": goal}
    if session_id:
        payload["session_id"] = session_id
    if model:
        payload["model"] = model
    if incident_id:
        payload["incident_id"] = incident_id
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/diagnose",
            json=payload,
            headers=_headers(request_id, user_id, delegated_token),
        )
    response.raise_for_status()
    return response.json()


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

    Mirrors ``diagnose`` but targets ``POST /api/v2/remediate`` and uses the
    dedicated ``remediate_response_timeout_seconds`` budget (R-7 / OQ-7, code
    default 300s): one ``read_only=False`` executor turn against a real provider
    is shorter than a full fan-out but still a live model call, so it must not
    ReadTimeout. The request-carried ``diagnosis`` (OQ-2) is forwarded verbatim —
    the bridge does not re-run the bounded fan-out. The delegated token rides the
    staging turn (the one broker exchange); no ``agent_role`` crosses the wire
    (SPEC-073 R-3), and the route dispatches nothing — the proposed mutation parks
    on the existing HITL card for a distinct-human approver.
    """
    timeout = httpx.Timeout(settings.remediate_response_timeout_seconds, connect=5.0)
    payload: dict[str, str] = {
        "profile": profile,
        "goal": goal,
        "diagnosis": diagnosis,
    }
    if session_id:
        payload["session_id"] = session_id
    if model:
        payload["model"] = model
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/remediate",
            json=payload,
            headers=_headers(request_id, user_id, delegated_token),
        )
    response.raise_for_status()
    return response.json()


async def open_chat_stream(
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
) -> AsyncIterator[str]:
    """Open the chat stream and return an SSE line iterator.

    The upstream status is checked eagerly, before any frame is yielded, so
    the caller can map 4xx (unknown session, parked conflict) and outages
    to HTTP responses instead of answering 200 with an empty SSE stream.
    Raises ``httpx.HTTPStatusError`` on upstream 4xx/5xx and
    ``httpx.HTTPError`` on transport failure.
    """
    timeout = httpx.Timeout(connect=5.0, read=None, write=None, pool=None)
    params: dict[str, str] = {"message": message}
    if session_id:
        params["session_id"] = session_id
    # SPEC-023 R-4: modality rides the query as metadata only, matching
    # the POST /api/v2/chat payload convention (SPEC-022 R-2).
    params["input_modality"] = input_modality
    # SPEC-024 R-3: model selection rides the query, mirroring the POST
    # payload convention; upstream fail-closed 422 passes through.
    if model:
        params["model"] = model
    # SPEC-078 R-1: the coupled intent flag rides the query, mirroring the POST
    # payload convention, and only when set — so a turn without it keeps a
    # byte-identical query and streams the unscoped path unchanged. The upstream
    # fail-closed 422 (unknown or diagnosis-only profile) passes through eagerly,
    # before any frame is yielded; no ``agent_role`` crosses the wire (SPEC-073).
    if remediation_intent:
        params["remediation_intent"] = "true"
        if remediation_profile:
            params["remediation_profile"] = remediation_profile
    client = httpx.AsyncClient(timeout=timeout)
    try:
        request = client.build_request(
            "GET",
            f"{settings.agent_service_url}/api/v2/chat/stream",
            params=params,
            headers=_headers(request_id, user_id, delegated_token),
        )
        response = await client.send(request, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise
    if response.status_code >= 400:
        # Read the body to release the connection, then surface the status.
        # Cleanup is finally-guarded so a failed error-body read cannot leak
        # the response or client.
        try:
            await response.aread()
        finally:
            await response.aclose()
            await client.aclose()
        response.raise_for_status()

    async def _iter() -> AsyncIterator[str]:
        try:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    yield line + "\n\n"
        finally:
            await response.aclose()
            await client.aclose()

    return _iter()


async def open_chat_confirm_stream(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    session_id: str,
    confirm_id: str,
    decision: str,
    delegated_token: str | None = None,
    recipient_warning_acknowledged: bool = False,
) -> AsyncIterator[str]:
    """Open the confirm stream and return an SSE line iterator (SPEC-020 R-3).

    The upstream status is checked eagerly, before any frame is yielded, so
    the caller can map 4xx (unknown/expired/parked) and outages to HTTP
    responses instead of corrupting an already-open SSE stream. Raises
    ``httpx.HTTPStatusError`` on upstream 4xx/5xx and ``httpx.HTTPError``
    on transport failure.
    """
    timeout = httpx.Timeout(connect=5.0, read=None, write=None, pool=None)
    payload = {
        "session_id": session_id,
        "confirm_id": confirm_id,
        "decision": decision,
    }
    if recipient_warning_acknowledged:
        payload["recipient_warning_acknowledged"] = True
    client = httpx.AsyncClient(timeout=timeout)
    try:
        request = client.build_request(
            "POST",
            f"{settings.agent_service_url}/api/v2/chat/confirm",
            json=payload,
            headers=_headers(request_id, user_id, delegated_token),
        )
        response = await client.send(request, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise
    if response.status_code >= 400:
        # Read the body to release the connection, then surface the status.
        # Cleanup is finally-guarded so a failed error-body read cannot leak
        # the response or client.
        try:
            await response.aread()
        finally:
            await response.aclose()
            await client.aclose()
        response.raise_for_status()

    async def _iter() -> AsyncIterator[str]:
        try:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    yield line + "\n\n"
        finally:
            await response.aclose()
            await client.aclose()

    return _iter()


async def open_clarification_answer_stream(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    session_id: str,
    clarification_id: str,
    answers: list[dict],
    delegated_token: str | None = None,
) -> AsyncIterator[str]:
    """Open the clarification-answer stream and return an SSE iterator (SPEC-080 R-4).

    The sibling to ``open_chat_confirm_stream`` for the read-only clarification
    park kind: POSTs the owner's answers to agent-service
    ``/api/v2/sessions/{id}/clarification/answer`` and streams the resumed SAME
    turn. The upstream status is checked eagerly, before any frame is yielded, so
    the caller can map 4xx (unknown/expired/parked, an answer that fails
    validation, a mis-routed confirmation park) and outages to HTTP responses
    instead of corrupting an already-open SSE stream. Raises
    ``httpx.HTTPStatusError`` on upstream 4xx/5xx and ``httpx.HTTPError`` on
    transport failure.
    """
    timeout = httpx.Timeout(connect=5.0, read=None, write=None, pool=None)
    payload = {
        "clarification_id": clarification_id,
        "answers": answers,
    }
    client = httpx.AsyncClient(timeout=timeout)
    try:
        request = client.build_request(
            "POST",
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}"
            "/clarification/answer",
            json=payload,
            headers=_headers(request_id, user_id, delegated_token),
        )
        response = await client.send(request, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise
    if response.status_code >= 400:
        # Read the body to release the connection, then surface the status.
        # Cleanup is finally-guarded so a failed error-body read cannot leak
        # the response or client.
        try:
            await response.aread()
        finally:
            await response.aclose()
            await client.aclose()
        response.raise_for_status()

    async def _iter() -> AsyncIterator[str]:
        try:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    yield line + "\n\n"
        finally:
            await response.aclose()
            await client.aclose()

    return _iter()


async def fetch_pending_confirmation(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    session_id: str,
) -> dict | None:
    """Parked-confirmation metadata for the approval bridge (SPEC-030 R-3).

    Returns the parked batch's policy action and owner username, or
    ``None`` when the session has no pending confirmation (upstream 404).
    Transport failures and upstream 5xx raise so the confirm bridge can
    fail closed instead of bypassing tier enforcement.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/chat/pending-confirmation",
            params={"session_id": session_id},
            headers=_headers(request_id, user_id),
        )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


async def fetch_approvals_inbox(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    history_limit: int = 10,
    history_offset: int = 0,
) -> dict:
    """Cross-session confirmation inbox (SPEC-031 R-3).

    Authorization is enforced by the gateway route (`approvals:list`);
    agent-service serves the durable records. Transport failures and
    upstream 5xx raise so the route answers 502 rather than an empty
    inbox that would hide parked work. SPEC-036 R-4: history pagination
    params forward as query params; the pending queue is never paginated.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/confirmations",
            headers=_headers(request_id, user_id),
            params={
                "history_limit": history_limit,
                "history_offset": history_offset,
            },
        )
    response.raise_for_status()
    return response.json()


async def create_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    payload: dict,
    foreign_coverage: str,
) -> dict:
    """Create an operations document (SPEC-039 R-1).

    ``foreign_coverage`` carries the gateway-computed ``approvals:list``
    capability as the trusted internal ``X-Foreign-Coverage`` header; the
    agent layer fails closed on any value other than ``allowed``. The
    timeout is generous because an opt-in prose pass makes one model call.
    """
    timeout = httpx.Timeout(60.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/documents",
            headers={
                **_headers(request_id, user_id),
                "X-Foreign-Coverage": foreign_coverage,
            },
            json=payload,
        )
    response.raise_for_status()
    return response.json()


async def list_documents(
    settings: PlatformGatewaySettings,
    request_id: str,
    user_id: str,
    scope: str,
) -> dict:
    """List documents (SPEC-039 R-2): ``mine`` includes drafts, ``published`` does not."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/documents",
            headers=_headers(request_id, user_id),
            params={"scope": scope},
        )
    response.raise_for_status()
    return response.json()


async def fetch_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    document_id: str,
    user_id: str,
) -> dict:
    """Fetch one document; upstream 404 (unknown/foreign draft) passes through."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/documents/{document_id}",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def publish_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    document_id: str,
    user_id: str,
) -> dict:
    """One-way owner publish; upstream 404/409 pass through (SPEC-039 R-1)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/documents/{document_id}/publish",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def delete_document(
    settings: PlatformGatewaySettings,
    request_id: str,
    document_id: str,
    user_id: str,
) -> dict:
    """Owner-only document delete; upstream 404 passes through (SPEC-039 R-1)."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.delete(
            f"{settings.agent_service_url}/api/v2/documents/{document_id}",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def update_session_title(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
    title: str,
) -> dict:
    """Owner session rename (SPEC-039 R-7); upstream 400/404 pass through."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.patch(
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}/title",
            headers=_headers(request_id, user_id),
            json={"title": title},
        )
    response.raise_for_status()
    return response.json()


async def declare_skill_target(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
    target: str,
) -> dict:
    """Declare a session's skill-development target (SPEC-055 R-4).

    One store write, no model call and no validation round-trip, so the
    house timeout applies rather than the draft's generous one. Upstream
    404 answers foreign/unknown sessions; upstream 422 means the target
    has no normalizable origin and could never be corroborated. The
    response reports the target *in force*, not an echo of the request —
    the first declaration wins.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}/skill-target",
            headers=_headers(request_id, user_id),
            json={"target": target},
        )
    response.raise_for_status()
    return response.json()


async def graduate_session_skill(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
) -> dict:
    """Graduate a session's authoring trace into an executable-flow draft.

    SPEC-055 R-4. The timeout is the draft's generous one rather than the
    declaration's house one, because graduation makes a skills-hub
    validation round-trip — unlike a declaration, it *does* have a
    validation leg. Upstream 404 answers foreign/unknown sessions;
    upstream 409 is the agent's deterministic blast-radius refusal (an
    over-budget trace, an origin that drifted from the declared target, an
    unverified step, an unresolved credential hole, a discarded trace or no
    trace at all); 502/503 mean the validation leg failed and no draft is
    returned.
    """
    timeout = httpx.Timeout(60.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}/skill-graduate",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def plan_export_request(
    settings: PlatformGatewaySettings, request_id: str, session_id: str,
    user_id: str, plan_id: str | None = None,
) -> dict:
    from urllib.parse import quote

    path = f"/api/v2/sessions/{quote(session_id, safe='')}/plans"
    if plan_id is not None:
        path += f"/{quote(plan_id, safe='')}/skill-draft"
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0)) as client:
        response = await client.request(
            "GET" if plan_id is None else "POST", settings.agent_service_url + path,
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def create_skill_draft(
    settings: PlatformGatewaySettings,
    request_id: str,
    session_id: str,
    user_id: str,
) -> dict:
    """Generate a validated skill draft from one session (SPEC-044 R-1).

    The timeout is generous because the agent layer makes one bounded
    model call plus a skills-hub validation round-trip (and a bounded
    regeneration on rejection). Upstream 404 answers foreign/unknown
    sessions; 502/503 mean the draft failed validation legs and is
    never returned.
    """
    timeout = httpx.Timeout(60.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/sessions/{session_id}/skill-draft",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def create_incident_skill_draft(
    settings: PlatformGatewaySettings,
    request_id: str,
    incident_id: str,
    user_id: str,
) -> dict:
    """Generate a validated skill draft from one incident (SPEC-045 R-1).

    Same generous timeout as the session sibling: one bounded model call
    plus a skills-hub validation round-trip (and a bounded regeneration
    on rejection). Upstream 404 answers unknown incident ids, 409 means
    the incident has no validated triage report; 502/503 mean the draft
    failed validation legs and is never returned.
    """
    timeout = httpx.Timeout(60.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{settings.agent_service_url}/api/v2/incidents/{incident_id}/skill-draft",
            headers=_headers(request_id, user_id),
        )
    response.raise_for_status()
    return response.json()


async def runtime_metadata(settings: PlatformGatewaySettings) -> dict:
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/runtime",
        )
    response.raise_for_status()
    return response.json()


async def health(settings: PlatformGatewaySettings) -> dict:
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(
            f"{settings.agent_service_url}/api/v2/health",
        )
    response.raise_for_status()
    return response.json()
