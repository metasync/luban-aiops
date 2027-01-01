"""Prometheus metrics surface for policy-center (SPEC-005 R-1/R-2, SPEC-089).

Always-on, collector-independent debug surface implemented directly with
prometheus_client: a minimal RED middleware plus GET /metrics. Metric objects
live at module level so repeated create_app() calls (tests) never
double-register them in the default registry. Conventions:
shared/shared-contracts/observability-conventions.md.
"""

from __future__ import annotations

import time

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    generate_latest,
)

from policy_center.core.telemetry import MetricsMirror

# SPEC-065 R-2: every prometheus family in this module is mirrored to an OTel
# instrument of the same exposed name + bounded label set when OTEL_ENABLED, so
# domain metrics reach dashboards over the OTLP push path (ADR-0014) with no
# scraper. The mirror is lazy, fail-open, and a no-op when disabled (see
# core/telemetry.py). Names are exposed sample names (counters keep ``_total``).
OTEL_MIRROR_FAMILIES = (
    ("http_requests_total", "counter", ("method", "handler", "status")),
    ("http_request_duration_seconds", "histogram", ("method", "handler")),
    ("policy_center_decisions_total", "counter", ("decision",)),
    ("policy_center_approvals_total", "counter", ("operation",)),
    ("policy_center_auth_rejected_total", "counter", ("reason",)),
    ("policy_center_bundle_errors_total", "counter", ("operation",)),
)

_MIRROR = MetricsMirror("policy_center", OTEL_MIRROR_FAMILIES)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "HTTP requests processed.",
    ["method", "handler", "status"],
)

HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["method", "handler"],
)

POLICY_CENTER_DECISIONS = Counter(
    "policy_center_decisions_total",
    "Decisions served by POST /policy/evaluate, by outcome.",
    ["decision"],
)

POLICY_CENTER_APPROVALS = Counter(
    "policy_center_approvals_total",
    "Approval lifecycle events (create/dedupe/approved/denied/expired).",
    ["operation"],
)

POLICY_CENTER_AUTH_REJECTED = Counter(
    "policy_center_auth_rejected_total",
    "Caller authentication failures (machine token or human identity).",
    ["reason"],
)

POLICY_CENTER_BUNDLE_ERRORS = Counter(
    "policy_center_bundle_errors_total",
    "Policy bundle load/evaluation failures surfaced as 503.",
    ["operation"],
)


def _handler_label(request: Request) -> str:
    # Templated route path (bounded cardinality), never the raw URL.
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")


def setup_metrics(app: FastAPI) -> None:
    """Attach the RED middleware and expose GET /metrics (always on)."""

    @app.middleware("http")
    async def record_http_metrics(request: Request, call_next):
        started_at = time.perf_counter()
        response = await call_next(request)
        handler = _handler_label(request)
        if handler != "/metrics":
            elapsed = time.perf_counter() - started_at
            status = str(response.status_code)
            HTTP_REQUESTS.labels(
                method=request.method, handler=handler, status=status
            ).inc()
            HTTP_REQUEST_DURATION.labels(
                method=request.method, handler=handler
            ).observe(elapsed)
            _MIRROR.count(
                "http_requests_total",
                1,
                {"method": request.method, "handler": handler, "status": status},
            )
            _MIRROR.observe(
                "http_request_duration_seconds",
                elapsed,
                {"method": request.method, "handler": handler},
            )
        return response

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


def record_decision(decision: str) -> None:
    POLICY_CENTER_DECISIONS.labels(decision=decision).inc()
    _MIRROR.count("policy_center_decisions_total", 1, {"decision": decision})


def record_approval_event(operation: str) -> None:
    POLICY_CENTER_APPROVALS.labels(operation=operation).inc()
    _MIRROR.count("policy_center_approvals_total", 1, {"operation": operation})


def record_auth_rejected(reason: str) -> None:
    POLICY_CENTER_AUTH_REJECTED.labels(reason=reason).inc()
    _MIRROR.count("policy_center_auth_rejected_total", 1, {"reason": reason})


def record_bundle_error(operation: str) -> None:
    POLICY_CENTER_BUNDLE_ERRORS.labels(operation=operation).inc()
    _MIRROR.count("policy_center_bundle_errors_total", 1, {"operation": operation})