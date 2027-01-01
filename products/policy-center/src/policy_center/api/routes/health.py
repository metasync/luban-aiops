from fastapi import APIRouter, Depends, HTTPException

from policy_center.core.config import PolicyCenterSettings, get_settings
from policy_center.metadata import SERVICE_NAME, SERVICE_VERSION
from policy_center.services import policy_engine

router = APIRouter()


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@router.get("/health/ready")
def ready(
    settings: PolicyCenterSettings = Depends(get_settings),
) -> dict[str, object]:
    """Readiness reports the enforced bundle, never a silent degraded load.

    A configured-but-unloadable bundle is a 503 here and on every evaluation,
    so an orchestrator keeps the pod out of rotation and consumers deny.
    """
    payload: dict[str, object] = {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "enabled": settings.enabled,
    }
    if not settings.enabled:
        return payload
    try:
        payload["policy"] = policy_engine.bundle_metadata(settings)
    except policy_engine.PolicyLoadError as exc:
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "reason": "policy_bundle_unavailable"},
        ) from exc
    return payload