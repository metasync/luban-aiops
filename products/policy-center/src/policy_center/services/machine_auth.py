"""Machine-caller authentication for policy-center (SPEC-089 R-5).

The decision endpoint and the approval create/look-up routes authenticate a
**machine** caller: a static bearer token provisioned into a Secret by
``deploy.sh``. Comparison is constant-time and fail-closed — a missing,
malformed, or mismatched token is rejected with 401 **before** any evaluation
or store access, and an unconfigured token rejects everything rather than
admitting it.

The decide operation is a different audience (a human identity-broker JWT via
JWKS, R-2) and never accepts this token. Keeping the wire shape
``Authorization: Bearer`` means a later swap to the machine-identity plane is a
server-only change: consumers keep sending a bearer token.
"""

from __future__ import annotations

import hmac
import logging

from fastapi import HTTPException, Request

from policy_center.core.config import PolicyCenterSettings, get_settings
from policy_center.core.metrics import record_auth_rejected

LOGGER = logging.getLogger(__name__)

MACHINE_CALLER = "machine"


class MachineAuthError(Exception):
    """Raised when the machine caller cannot be authenticated (maps to 401)."""


def authenticate_machine(settings: PolicyCenterSettings, request: Request) -> str:
    """Resolve the machine caller from the Authorization header, or raise."""
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise MachineAuthError("machine bearer token required")
    presented = header[7:].strip()
    expected = settings.machine_token
    if not presented or not expected:
        raise MachineAuthError("machine bearer token required")
    if not hmac.compare_digest(presented.encode(), expected.encode()):
        raise MachineAuthError("invalid machine bearer token")
    return MACHINE_CALLER


def require_machine(request: Request) -> str:
    """FastAPI dependency: 401 before any evaluation or store access."""
    try:
        return authenticate_machine(get_settings(), request)
    except MachineAuthError as exc:
        record_auth_rejected("machine_token")
        LOGGER.warning(
            "machine caller rejected",
            extra={"reason": str(exc), "path": request.url.path},
        )
        raise HTTPException(
            status_code=401,
            detail="machine bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc