"""Human-identity authentication for the decide route (SPEC-089 R-2/R-5).

Local cryptographic verification of an identity-broker JWT via JWKS — the
``token_verifier`` pattern lifted from
``products/platform-gateway/src/platform_gateway/services/token_verifier.py``
modulo package/settings renames (the service holds only the public key; it can
verify but never forge tokens). The decide operation authenticates a **human
platform identity**, never the machine bearer token: a machine caller cannot
approve its own held call.

Fail-closed: an unconfigured JWKS URL/issuer rejects every decide (401) rather
than admitting it; a token lacking genuine interactive-human provenance
(``authentication_source == "oidc"``, no RFC 8693 ``act`` delegation, no dev
subject) is rejected even when cryptographically valid.
"""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass, field
from typing import Any

import jwt
from fastapi import HTTPException, Request
from jwt import PyJWKClient

from policy_center.core.config import PolicyCenterSettings, get_settings
from policy_center.core.metrics import record_auth_rejected

LOGGER = logging.getLogger(__name__)

# Module-level JWKS client singleton.
_jwks_client: PyJWKClient | None = None
_configured_url: str | None = None


def _get_jwks_client(settings: PolicyCenterSettings) -> PyJWKClient:
    global _jwks_client, _configured_url
    if _jwks_client is None or _configured_url != settings.identity_jwks_url:
        _jwks_client = PyJWKClient(
            settings.identity_jwks_url,
            cache_keys=True,
            lifespan=settings.identity_jwks_cache_seconds,
        )
        _configured_url = settings.identity_jwks_url
    return _jwks_client


def reset_verifier_state() -> None:
    """Reset module state (for tests)."""
    global _jwks_client, _configured_url
    _jwks_client = None
    _configured_url = None


class TokenVerificationError(Exception):
    """Raised when a token cannot be verified."""

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


class HumanIdentityRequired(TokenVerificationError):
    """A valid token lacks genuine interactive-human provenance."""


@dataclass(frozen=True)
class IdentityContext:
    """The verified human principal behind a decide call."""

    subject: str
    username: str
    email: str | None = None
    groups: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)
    actor: str | None = None


def verify_token(
    settings: PolicyCenterSettings, token: str, *, require_human: bool = False
) -> IdentityContext:
    """Verify a JWT locally and return the identity context.

    Raises TokenVerificationError on any verification failure.
    """
    client = _get_jwks_client(settings)

    try:
        signing_key = client.get_signing_key_from_jwt(token)
    except Exception as exc:
        raise TokenVerificationError("unable to resolve signing key") from exc

    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=settings.identity_issuer_url,
            audience=settings.identity_audience,
            options={"require": ["exp", "iss", "sub", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenVerificationError("token expired") from exc
    except jwt.InvalidIssuerError as exc:
        raise TokenVerificationError("invalid token issuer") from exc
    except jwt.InvalidAudienceError as exc:
        raise TokenVerificationError("invalid token audience") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenVerificationError("invalid token") from exc

    if require_human:
        if (
            claims.get("authentication_source") != "oidc"
            or claims.get("act") is not None
            or claims.get("sub") == "dev"
        ):
            raise HumanIdentityRequired("verified human identity required")
        for name in ("sub", "username"):
            value = claims.get(name)
            if not isinstance(value, str) or not value.strip() or len(value) > 512:
                raise HumanIdentityRequired("verified human identity required")
        for name in ("roles", "groups"):
            values = claims.get(name, [])
            if not isinstance(values, list) or len(values) > 256 or any(
                not isinstance(value, str) or not value.strip() or len(value) > 256
                for value in values
            ):
                raise HumanIdentityRequired("verified human identity required")

    return IdentityContext(
        subject=str(claims.get("sub", "")),
        username=str(claims.get("username", claims.get("sub", ""))),
        email=claims.get("email"),
        groups=claims.get("groups", []),
        roles=claims.get("roles", []),
        actor=_extract_actor(claims.get("act")),
    )


def _extract_actor(act: Any) -> str | None:
    """Return the acting service subject from an RFC 8693 ``act`` claim."""
    if isinstance(act, dict):
        actor_sub = act.get("sub")
        if isinstance(actor_sub, str) and actor_sub:
            return actor_sub
    return None


def require_human_identity(request: Request) -> IdentityContext:
    """FastAPI dependency: a verified human identity, or 401 before any access.

    The machine bearer token is explicitly rejected on this audience — it must
    never decide an approval. An unconfigured identity plane fails closed.
    """
    settings = get_settings()
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        _reject("human_identity", "human bearer token required", request)
    presented = header[7:].strip()
    if not presented:
        _reject("human_identity", "human bearer token required", request)
    if settings.machine_token and hmac.compare_digest(
        presented.encode(), settings.machine_token.encode()
    ):
        _reject(
            "machine_token_on_decide",
            "the machine token cannot decide an approval",
            request,
        )
    if not settings.identity_jwks_url or not settings.identity_issuer_url:
        _reject(
            "identity_unconfigured",
            "human identity verification unavailable",
            request,
        )
    try:
        return verify_token(settings, presented, require_human=True)
    except TokenVerificationError as exc:
        _reject("human_identity", str(exc), request)
    raise AssertionError("unreachable")  # pragma: no cover


def _reject(reason: str, detail: str, request: Request) -> None:
    record_auth_rejected(reason)
    LOGGER.warning(
        "human caller rejected",
        extra={"reason": detail, "path": request.url.path},
    )
    raise HTTPException(
        status_code=401,
        detail="verified human identity required",
        headers={"WWW-Authenticate": "Bearer"},
    )