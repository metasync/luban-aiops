from fastapi import APIRouter

from policy_center.api.routes import health
from policy_center.core.config import PolicyCenterSettings


def build_router(settings: PolicyCenterSettings) -> APIRouter:
    """Assemble the route surface for the configured knob state (OQ-5).

    Health and metrics are always served. The decision/approval surface is
    registered only when ``POLICY_CENTER_ENABLED`` is true, so a default-off
    deployment leaves those routes unavailable and a consumer's call fails —
    it denies, never allows.
    """
    router = APIRouter()
    router.include_router(health.router)
    if settings.enabled:
        from policy_center.api.routes import approvals, policy

        router.include_router(policy.router)
        router.include_router(approvals.router)
    return router