"""policy-center approval inbox proxy client (SPEC-090 R-3).

The operator surface for the tenth product's approvals. Unlike the
tool-gateway/skills-hub proxies — which redeem a broker-mediated delegated
token — this client forwards the caller's *own* human ``Authorization``
bearer unchanged (ratified OQ-3). policy-center stays the sole verifier of
the decider's identity and authority (``require_human_identity`` on decide,
JWKS-verified); the gateway never mints a machine credential for this hop,
so an approval decision is attributable to the real human end to end.

Error mapping follows the approvals-inbox precedent: 503 when policy-center
is not configured, 502 on transport failure or upstream 5xx, and 4xx passed
through *verbatim* — including the decision 409 ``already_resolved`` detail
and the 403 denial reason — so the portal can render the winner's truthful
outcome rather than a generic outage.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from platform_gateway.core.config import PlatformGatewaySettings

LOGGER = logging.getLogger(__name__)

PROXY_TIMEOUT_SECONDS = 10.0
INBOX_PATH = "/approvals"


def _base_url(settings: PlatformGatewaySettings) -> str:
    if not settings.policy_center_url:
        raise HTTPException(
            status_code=503, detail="policy center not configured"
        )
    return settings.policy_center_url.rstrip("/")


def _headers(request_id: str, bearer: str) -> dict[str, str]:
    """Forward the caller's human bearer unchanged plus the request id."""
    return {"authorization": bearer, "x-request-id": request_id}


def _raise_upstream(response: httpx.Response) -> None:
    """Translate a non-2xx upstream response into a gateway HTTPException.

    4xx detail passes through verbatim (the 409 already_resolved body and
    the 403 denial reason are truthful outcomes the portal must render);
    only transport failures and upstream 5xx warrant the 502 outage mapping.
    """
    detail: object = "policy center request failed"
    try:
        payload = response.json()
        if isinstance(payload, dict) and payload.get("detail") is not None:
            detail = payload["detail"]
    except ValueError:
        pass
    if 400 <= response.status_code < 500:
        raise HTTPException(status_code=response.status_code, detail=detail)
    raise HTTPException(status_code=502, detail="policy center request failed")


async def fetch_inbox(
    settings: PlatformGatewaySettings,
    request_id: str,
    bearer: str,
    history_limit: int = 10,
    history_offset: int = 0,
) -> dict:
    """Proxy GET /approvals — the approver's policy-center inbox (R-1)."""
    url = f"{_base_url(settings)}{INBOX_PATH}"
    params = {"history_limit": history_limit, "history_offset": history_offset}
    try:
        async with httpx.AsyncClient(
            timeout=PROXY_TIMEOUT_SECONDS, follow_redirects=False
        ) as client:
            response = await client.get(
                url, params=params, headers=_headers(request_id, bearer)
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="policy center unavailable"
        ) from exc
    if response.status_code != 200:
        _raise_upstream(response)
    return response.json()


async def submit_decision(
    settings: PlatformGatewaySettings,
    request_id: str,
    bearer: str,
    approval_id: str,
    decision: str,
    reason: str | None,
) -> dict:
    """Proxy POST /approvals/{id}/decision — the decider's verdict (R-1)."""
    # Quote the id (agent_client precedent): a crafted id carrying ?/# must
    # not shift the upstream path/query.
    url = f"{_base_url(settings)}{INBOX_PATH}/{quote(approval_id, safe='')}/decision"
    body: dict[str, object] = {"decision": decision}
    if reason is not None:
        body["reason"] = reason
    try:
        async with httpx.AsyncClient(
            timeout=PROXY_TIMEOUT_SECONDS, follow_redirects=False
        ) as client:
            response = await client.post(
                url, json=body, headers=_headers(request_id, bearer)
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail="policy center unavailable"
        ) from exc
    if response.status_code != 200:
        _raise_upstream(response)
    return response.json()
