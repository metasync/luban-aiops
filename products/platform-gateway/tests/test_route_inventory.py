"""Route inventory (SPEC-010 R-1).

Guards the extracted edge surface: platform-gateway owns the portal-facing
routes (health/metrics, auth, identity, runtime, sessions, chat). The tool
API belongs to tool-gateway and must not reappear here.
"""

import unittest

from platform_gateway.app import create_app

EXPECTED_ROUTES = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("GET", "/metrics"),
    ("GET", "/api/v1/runtime"),
    ("GET", "/api/v1/auth/login-url"),
    ("GET", "/api/v1/auth/login"),
    ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/callback"),
    ("POST", "/api/v1/auth/logout-url"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/identity/normalize"),
    ("POST", "/api/v1/sessions"),
    # Session workspace lifecycle (SPEC-022 R-1): caller-scoped list and
    # owner-only delete ride the same session surface.
    ("GET", "/api/v1/sessions"),
    ("GET", "/api/v1/sessions/{session_id}"),
    ("DELETE", "/api/v1/sessions/{session_id}"),
    # Owner session rename (SPEC-039 R-7): cosmetic metadata, unaudited.
    ("PATCH", "/api/v1/sessions/{session_id}/title"),
    # Skill-development target declaration (SPEC-055 R-4): scopes a
    # develop-as-you-go session before it mutates anything; rides the
    # session:skill_graduate grant rather than its own action.
    ("POST", "/api/v1/sessions/{session_id}/skill-target"),
    # Skill graduation (SPEC-055 R-4): the consequential half of the same
    # capability — a deterministic executable-flow draft, blast-radius
    # re-validated, never auto-published.
    ("POST", "/api/v1/sessions/{session_id}/skill-graduate"),
    # Skill-draft export (SPEC-044 R-1): validated Markdown handover,
    # ephemeral by construction.
    ("POST", "/api/v1/sessions/{session_id}/skill-draft"),
    ("GET", "/api/v1/sessions/{session_id}/plans"),
    ("POST", "/api/v1/sessions/{session_id}/plans/{plan_id}/skill-draft"),
    ("POST", "/api/v1/chat"),
    ("GET", "/api/v1/chat/stream"),
    # HITL confirmation bridging (SPEC-020): answers a parked kernel ASK.
    ("POST", "/api/v1/chat/confirm"),
    # Agent-initiated clarification answer (SPEC-080 R-4): the owner answers a
    # parked read-only AskUser in-line and the SAME turn resumes. Rides the
    # reused ``chat`` action — no approval-tier bridge, no new policy action.
    ("POST", "/api/v1/sessions/{session_id}/clarification/answer"),
    # Bounded autonomous diagnosis trigger (SPEC-076 R-7): operator-invoked
    # read-only fan-out over a declared runbook profile. Admitted at the reused
    # ``chat`` action — no new policy vocabulary; the orchestration frame inside
    # the loop is the only agent-role binder.
    ("POST", "/api/v1/diagnose"),
    # Operator-initiated diagnose→act staging trigger (SPEC-077 R-1): proxies the
    # agent-service POST /api/v2/remediate behind the NEW remediate:stage action
    # (R-3) — mutation-adjacent, so gated separately from the reused chat action;
    # it stages a parked HITL proposal and dispatches nothing.
    ("POST", "/api/v1/remediate"),
    ("GET", "/api/v1/audit/events"),
    # Audit reporting surfaces (SPEC-046 R-3): summary aggregates and the
    # bounded CSV export ride the same audit:read gate as the raw trail.
    ("GET", "/api/v1/audit/summary"),
    ("GET", "/api/v1/audit/export"),
    ("GET", "/api/v1/incidents"),
    ("POST", "/api/v1/incidents"),
    ("GET", "/api/v1/incidents/{incident_id}"),
    ("GET", "/api/v1/incidents/{incident_id}/report"),
    ("POST", "/api/v1/incidents/{incident_id}/skill-draft"),
    ("POST", "/api/v1/incidents/{incident_id}/triage"),
    # Portal transparency surfaces (SPEC-019): the live policy matrix and
    # read-only workspace inventories. The tool *API* still lives on
    # tool-gateway; these are v1 portal-facing proxies.
    ("GET", "/api/v1/policy/matrix"),
    ("GET", "/api/v1/tools"),
    ("GET", "/api/v1/skills"),
    # Skill content viewer (SPEC-052 R-1): single-skill detail pass-through so
    # the portal can read a skill's body, which the list omits by contract.
    ("GET", "/api/v1/skills/{skill_id:path}"),
    # Model catalog discovery (SPEC-024 R-2): credential-gated catalog
    # pass-through, discovery-safe payload.
    ("GET", "/api/v1/models"),
    # Approval inbox (SPEC-031 R-3): cross-session confirmation discovery
    # for the designated decider roles.
    ("GET", "/api/v1/approvals/inbox"),
    # Policy-center approval inbox (SPEC-090 R-3): the operator surface for
    # the tenth product's approvals — a distinct resource from the SPEC-031
    # confirmation inbox, so it rides its own namespace and actions. The
    # caller's own human bearer is forwarded unchanged (OQ-3).
    ("GET", "/api/v1/policy-approvals/inbox"),
    ("POST", "/api/v1/policy-approvals/{approval_id}/decision"),
    # Operations document repository (SPEC-039 R-1/R-2): draft/publish
    # lifecycle for typed documents, visibility matrix enforced upstream.
    ("POST", "/api/v1/documents"),
    ("GET", "/api/v1/documents"),
    ("GET", "/api/v1/documents/{document_id}"),
    ("POST", "/api/v1/documents/{document_id}/publish"),
    ("DELETE", "/api/v1/documents/{document_id}"),
}


def _iter_routes(routes):
    """Yield endpoint routes, descending into included-router containers."""
    for route in routes:
        container = getattr(route, "original_router", None)
        nested = (
            container.routes
            if container is not None
            else getattr(route, "routes", None)
        )
        if nested is not None:
            yield from _iter_routes(nested)
        elif getattr(route, "methods", None):
            yield route


class RouteInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app()
        self.routes = {
            (method, route.path)
            for route in _iter_routes(self.app.routes)
            for method in route.methods
        }

    def test_edge_surface_routes_present(self) -> None:
        for route in EXPECTED_ROUTES:
            self.assertIn(route, self.routes)

    def test_tool_routes_absent(self) -> None:
        for method, path in self.routes:
            self.assertFalse(
                path.startswith("/api/v2/"),
                f"tool route leaked into platform-gateway: {method} {path}",
            )


if __name__ == "__main__":
    unittest.main()
