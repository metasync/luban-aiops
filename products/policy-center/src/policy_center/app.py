import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from policy_center.api.router import build_router
from policy_center.core.config import get_settings
from policy_center.core.metrics import setup_metrics
from policy_center.core.observability import configure_logging, log_event
from policy_center.core.request_context import resolve_request_id
from policy_center.core.telemetry import setup_telemetry
from policy_center.metadata import SERVICE_NAME, SERVICE_TITLE, SERVICE_VERSION
from policy_center.services import approvals, policy_engine

LOGGER = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Fail loudly on a configuration that cannot fail closed (R-5): an enabled
    # service without a machine token must never come up serving decisions.
    settings.validate()
    if settings.enabled:
        try:
            policy_engine.load_bundle(settings)
        except policy_engine.PolicyLoadError as exc:
            # Degraded, not fatal: readiness reports it and every evaluation
            # answers 503, so a consumer denies rather than receiving an allow.
            LOGGER.error("policy bundle unavailable at startup: %s", exc)
        try:
            # Warm the approval store (Postgres: additive migration + TTL
            # sweep). Failure is degraded, not fatal — every approval route
            # answers 503 (fail-closed), never a silent in-memory fallback.
            approvals.get_approval_store(settings)
        except approvals.ApprovalStoreUnavailable as exc:
            LOGGER.error("approval store unavailable at startup: %s", exc)
    LOGGER.info(
        "policy-center ready",
        extra={
            "enabled": settings.enabled,
            "store_backend": settings.store_backend,
            "approval_ttl_seconds": settings.approval_ttl_seconds,
            "policy_path": settings.policy_path or "<packaged default>",
        },
    )
    try:
        yield
    finally:
        policy_engine.reset_policy_state()
        approvals.reset_approval_store()


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(
        title=SERVICE_TITLE, version=SERVICE_VERSION, lifespan=lifespan
    )

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        request_id = resolve_request_id(request.headers.get("x-request-id"))
        started_at = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
        log_event(
            LOGGER,
            "http_request",
            service="policy-center",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
        return response

    app.include_router(build_router(get_settings()))

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, exc: RequestValidationError):
        # R-1: an unparseable body is a 400 with no evaluation — never a
        # decision, and never a 422 the consumer would have to special-case.
        log_event(
            LOGGER,
            "policy_center_request_rejected",
            service="policy-center",
            path=request.url.path,
            reason="invalid_body",
        )
        return JSONResponse(
            status_code=400,
            content={
                "detail": "invalid request body",
                "errors": jsonable_encoder(exc.errors()),
            },
        )

    setup_metrics(app)
    setup_telemetry(app, SERVICE_NAME)
    return app


app = create_app()