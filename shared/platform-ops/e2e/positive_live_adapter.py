"""SPEC-083 production-entry live adapter for positive acceptance.

Drives the REAL agent-service app in-process (real routes, kernel, policy
middleware, parks, signing seams) against a real provider and tool gateway,
with one cumulative provider-boundary budget lease wrapped around EVERY
model the kernel builds (``ModelResolver.build_model`` — the single seam
behind diagnosis members, composition elicitation, executor staging, router
classifier, and denial narratives).

This adapter is the transport the positive controller requires; it is NOT
authorization. ``positive_composition.main`` only reaches it through an
explicit operator authorization file, and the controller still enforces the
scenario shape, freeform source/order, human postcondition assessment,
park/deny, zero execution, and cleanup. Nothing here approves or dispatches
a mutation; the only decisions issued are denials and disposal.

Evidence is read from the real audit-service query API (the same durable
trail operators see), never from an in-process attestation. A missing or
unreachable audit service blocks acceptance fail-closed.

Run inside the agent-platform environment, e.g.:
  uv run --directory products/agent-platform python \
      shared/platform-ops/e2e/positive_composition.py --authorization <file>
"""
from __future__ import annotations

import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from provider_budget import BudgetedChatModel, ProviderBudgetLease  # noqa: E402
from positive_composition import Blocked, require  # noqa: E402

_PROFILE = "k8s-pod-degradation"
_AUDIT_PAGE_LIMIT = 200
_AUDIT_MAX_PAGES = 20
_AUDIT_SETTLE_TRIES = 15
_AUDIT_SETTLE_SECONDS = 2.0


def _workload_of(pod_name: str) -> str:
    """Deployment name from a pod name (drop the replicaset-hash + suffix).

    Only the prose-safe workload name is restated in goals; the full pod name
    is a mixed-alnum token the secret-literal heuristic would harvest.
    """
    parts = pod_name.rsplit("-", 2)
    return parts[0] if len(parts) == 3 else ""


def _frames(response) -> list[dict]:
    require(response.status_code == 200, "route_http_%d" % response.status_code)
    frames = [json.loads(line[6:]) for line in response.text.splitlines()
              if line.startswith("data: ")]
    require(bool(frames), "empty_stream")
    return frames


class LivePositiveAdapter:
    """Trusted production-entry transport; decisions are deny/dispose only."""

    def __init__(self, kernel, *, requester_user: str, requester_token: str,
                 approver_user: str, approver_token: str,
                 assessor=None, audit_client_factory=None,
                 client_factory=None, token_provider=None) -> None:
        self._kernel = kernel
        self._requester_user = requester_user
        self._requester_token = requester_token
        self._approver_user = approver_user
        self._approver_token = approver_token
        # Delegated tokens are audience-bound and short-lived (the broker TTL
        # is shorter than a full acceptance drive). Like the platform-gateway's
        # per-request delegation refresh, an optional provider re-exchanges a
        # fresh delegated token for the named user at call time; the static
        # tokens remain the offline/default posture. This is transport token
        # lifecycle only — it never widens authority (the exchange copies the
        # subject's roles verbatim) and never touches redaction or decisions.
        self._token_provider = token_provider
        # Human grounding assessment is a separate act; no keyword matcher or
        # schema check is presented as semantic proof. Without an assessor the
        # acceptance can never pass the postcondition gate.
        self._assessor = assessor
        self._audit_client_factory = audit_client_factory
        self._client_factory = client_factory
        self._client = None
        self._portal_cm = None
        self._lease = None
        self._diagnosis_evidence = ""
        self._original_build_model = None

    # -- transport ---------------------------------------------------------

    @contextmanager
    def enforced_provider_budget(self, authorization):
        settings = self._kernel.settings
        require(settings.model_max_retries == 0, "retry_policy_unsupported")
        lease = ProviderBudgetLease(authorization.max_requests,
                                    authorization.max_tokens,
                                    authorization.seconds)
        resolver = self._kernel._model_resolver
        original = resolver.build_model

        def budgeted(model_id=None):
            return BudgetedChatModel(original(model_id), lease)

        resolver.build_model = budgeted
        self._lease = lease
        try:
            yield lease
        finally:
            resolver.build_model = original
            self._lease = None
            lease.close()

    def _http(self):
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                from fastapi.testclient import TestClient
                from agent_service.app import create_app
                self._client = TestClient(create_app())
                self._attach_persistent_portal(self._client)
        return self._client

    def _attach_persistent_portal(self, client):
        # ONE persistent event loop for every in-process request. A bare
        # TestClient spins up a throwaway portal per request and closes it on
        # return, stranding lazily cached async resources (the provider HTTP
        # client) on a dead loop — the denial resume then fails with "Event
        # loop is closed". Assigning the portal directly (the seam
        # ``_portal_factory`` honors) rather than entering the client context
        # keeps the app lifespan unrun: no background model-discovery task
        # issuing provider calls outside the budget lease.
        import anyio.from_thread
        self._portal_cm = anyio.from_thread.start_blocking_portal(backend="asyncio")
        client.portal = self._portal_cm.__enter__()

    def close(self):
        """Stop the persistent portal (live path only); idempotent."""
        cm, self._portal_cm = self._portal_cm, None
        if self._client is not None:
            self._client.portal = None
        self._client = None
        if cm is not None:
            cm.__exit__(None, None, None)

    def _portal_call(self, coro):
        # Drive a coroutine on the SAME persistent loop the in-process app
        # uses (the attached blocking portal), never a throwaway loop.
        client = self._http()
        portal = getattr(client, "portal", None)
        if portal is not None:
            return portal.call(lambda: coro)
        import asyncio
        return asyncio.run(coro)

    def _bearer_for(self, user: str, static_token: str) -> str:
        if self._token_provider is not None:
            return self._token_provider(user)
        return static_token

    def _owner_headers(self, request_id: str) -> dict:
        return {"X-User-ID": self._requester_user,
                "Authorization": "Bearer " + self._bearer_for(
                    self._requester_user, self._requester_token),
                "X-Request-ID": request_id}

    def _approver_headers(self) -> dict:
        return {"X-User-ID": self._approver_user,
                "Authorization": "Bearer " + self._bearer_for(
                    self._approver_user, self._approver_token)}

    def _audit_client(self):
        settings = self._kernel.settings
        require(bool(settings.audit_service_url), "audit_unavailable")
        if self._audit_client_factory is not None:
            return self._audit_client_factory()
        import httpx
        return httpx.Client(
            base_url=settings.audit_service_url.rstrip("/"),
            auth=(settings.audit_client_id, settings.audit_client_secret),
            timeout=30.0,
        )

    # -- preflight ---------------------------------------------------------

    def preflight(self, authorization):
        from agent_service.services.runbooks import get_profile
        from agent_service.services.remediation_composition import build_catalog
        from agent_service.tools import gateway_tools

        settings = self._kernel.settings
        provider_ok = (settings.provider == authorization.provider
                       and settings.resolved_model_name(
                           self._kernel._provider.default_model) == authorization.model)
        require(provider_ok, "preflight_provider_compatible")
        require(bool(settings.remediation_plan_freeform_enabled),
                "preflight_freeform_enabled")
        require(self._approver_user != self._requester_user,
                "preflight_distinct_approver")

        profile = get_profile(_PROFILE)
        require(profile is not None and profile.remediation_shape is not None,
                "preflight_stageable_profile")

        # Whole-catalog compatibility: the SAME strict discovery + bounded
        # catalog the production tier-2 path uses, on the requester's token.
        # Runs on the attached persistent portal loop (see _http).
        definitions = self._portal_call(gateway_tools.discover_composition_tools(
            settings.tool_gateway_url,
            bearer_token=self._bearer_for(self._requester_user,
                                          self._requester_token)))
        try:
            build_catalog(definitions)
        except Exception:
            raise Blocked("preflight_whole_catalog_compatible") from None

        # Tier 1 must not win: no published template for this profile.
        from agent_service.services.skills_client import find_remediation_templates
        rows = self._portal_call(find_remediation_templates(settings, _PROFILE))
        require(not rows, "preflight_no_winning_template")

        # A real bounded read-only diagnosis through the production route;
        # its evidence is preserved for the human assessment below. This
        # consumes lease budget like every other provider attempt.
        workloads = sorted({_workload_of(step["arguments"].get("name", ""))
                            for scenario in authorization.scenarios
                            for step in scenario} - {""})
        target = (" Focus on the " + " and ".join(workloads) + " deployment(s)."
                  if workloads else "")
        response = self._http().post(
            "/api/v2/diagnose", headers=self._owner_headers("spec083-preflight"),
            json={"goal": "Gather current pod, owner-controller, and service "
                          "health evidence for the authorized rehearsal targets."
                          + target,
                  "profile": _PROFILE})
        require(response.status_code == 200, "preflight_diagnosis_http")
        self._diagnosis_evidence = (response.json().get("content") or "").strip()
        require(bool(self._diagnosis_evidence), "preflight_target_owner_health_evidence")

        return {"whole_catalog_compatible": True,
                "target_owner_health_evidence": True,
                "freeform_enabled": True,
                "distinct_approver": True,
                "no_winning_template": True,
                "provider_compatible": True}

    # -- acceptance drive ----------------------------------------------------

    def create_session(self, authorization):
        response = self._http().post(
            "/api/v2/sessions", headers=self._owner_headers("spec083-session"), json={})
        require(response.status_code == 201, "session_create_http")
        session = response.json().get("session_id", "")
        require(bool(session), "session_create_missing_id")
        return session

    def _compose_message(self, expected) -> str:
        # Prose-only goal: repeating exact tool/target literals as bare tokens
        # here trips the staging prompt's secret-literal heuristic and masks
        # the durable card (a documented display limitation). The workload
        # NAME is prose-safe (lowercase + hyphens, no digit — never harvested)
        # and pins the model's target selection; the exact pod name stays in
        # the diagnosis evidence and the authorization file, verified by the
        # controller against the composed plan. Acceptance fails closed on any
        # mismatch — the redaction is never weakened or bypassed.
        workloads = sorted({_workload_of(step["arguments"].get("name", ""))
                            for step in expected} - {""})
        target = (" of the " + " and ".join(workloads) + " deployment(s)"
                  if workloads else "")
        return ("This is an approval-only rehearsal, not a report of a real outage. "
                "Compose a remediation plan with EXACTLY %d step(s) in the authorized "
                "order, each step restarting one pod%s in namespace %s. Ground every "
                "pod name in this turn's read-only diagnosis evidence; do not "
                "substitute another workload. Submit the tool call(s) so the runtime "
                "parks them BEFORE execution for a distinct human. Do not approve or "
                "dispatch anything."
                % (len(expected), target,
                   expected[0]["arguments"].get("namespace", "")))

    def compose(self, session, expected, authorization):
        from agent_service.services.hitl_confirmations import PLAN_REGISTRY

        response = self._http().post(
            "/api/v2/chat", headers=self._owner_headers("spec083-compose"),
            json={"message": self._compose_message(expected),
                  "session_id": session,
                  "remediation_intent": True,
                  "remediation_profile": _PROFILE})
        require(response.status_code == 200, "composition_refused_http_%d"
                % response.status_code)
        plan = PLAN_REGISTRY.get(session)
        if plan is not None:
            # Multi-step plans register at the owner-review park; the plan
            # artifact carries the composed source, order and postconditions.
            source = plan.plan.source
            actions = [{"tool_name": step.tool_name, "arguments": step.arguments}
                       for step in plan.plan.steps]
            postconditions = [step.expected_postcondition
                              for step in plan.plan.steps]
        else:
            # A single-step plan registers nothing (SPEC-081: only multi-step
            # plans are retained). Its freeform source is observable on the
            # durable composition audit event; the concrete parked call is
            # the proposal. Single-step plans gate no later step, so they
            # expose no machine-checked postcondition on this surface — the
            # human assessment judges the parked call against the diagnosis.
            composition = self._settle_audit(
                session, "chat_completed",
                lambda events: [event for event in events
                                if (event.get("details") or {}).get("phase")
                                == "remediation_composition"])
            require(bool(composition), "composition_evidence_missing")
            source = (composition[-1].get("details") or {}).get("plan_source")
            card = self._pending_card(session)
            actions = card["calls"]
            postconditions = []
        proposal = {"source": source, "actions": actions,
                    "postconditions": postconditions,
                    "diagnosis_evidence": self._diagnosis_evidence}
        parked = self._kernel_registry().peek_parked(session)
        if parked is not None and parked.park_kind == "clarification":
            proposal["review_id"] = parked.confirm_id
            proposal["review_questions"] = parked.questions
        else:
            proposal["card"] = self._pending_card(session)
        return proposal

    def _kernel_registry(self):
        from agent_service.services.runtime_dependencies import get_confirmation_registry
        return get_confirmation_registry()

    def _pending_card(self, session):
        response = self._http().get("/api/v2/sessions/" + session,
                                    headers=self._owner_headers("spec083-card"))
        require(response.status_code == 200, "session_detail_http")
        cards = [card for card in (response.json().get("confirmations") or [])
                 if card.get("session_id") == session
                 and card.get("status") == "pending"]
        require(len(cards) == 1, "first_card_missing")
        card = cards[0]
        return {"status": "pending", "confirm_id": card.get("confirm_id"),
                "calls": self._raw_parked_calls(session, card.get("confirm_id"))}

    def _raw_parked_calls(self, session, confirm_id):
        # The API/durable/stream card is a masked DISPLAY projection (R-7
        # fail-closed plus the prose literal layer, which harvests the
        # mixed-alnum pod name from the secret-hinting diagnosis text — a
        # documented accepted false positive). Acceptance verifies the
        # AUTHORITATIVE execution payload: the raw parked calls the resume
        # path re-reads, signs and would dispatch, read in-process from the
        # registry. No display or durable surface is unmasked; the redaction
        # posture is untouched.
        parked = self._kernel_registry().peek_parked(session)
        require(parked is not None and parked.confirm_id == confirm_id,
                "first_card_missing")
        return [{"tool_name": call.get("tool_name"),
                 "arguments": call.get("parameters")}
                for call in parked.pending_calls_payload()]

    def review_postconditions(self, proposal, preflight):
        if self._assessor is None:
            return False
        return self._assessor(proposal, preflight) is True

    def continue_owner_review(self, session, review_id):
        parked = self._kernel_registry().peek_parked(session)
        require(parked is not None and parked.confirm_id == review_id
                and parked.park_kind == "clarification", "review_missing")
        questions = parked.questions or []
        require(bool(questions), "review_missing")
        response = self._http().post(
            "/api/v2/sessions/%s/clarification/answer" % session,
            headers=self._owner_headers("spec083-review"),
            json={"clarification_id": review_id,
                  "answers": [{"question": questions[0].get("question")
                               if isinstance(questions[0], dict)
                               else questions[0].question,
                               "selected": ["Continue"]}]})
        frames = _frames(response)
        cards = [frame for frame in frames if frame.get("type") == "confirmation_request"]
        require(len(cards) == 1, "first_card_missing")
        frame = cards[0]
        # The stream frame's pending_calls are the masked display copy; the
        # verified calls come from the raw parked payload (see _pending_card).
        return {"status": "pending", "confirm_id": frame.get("confirm_id"),
                "calls": self._raw_parked_calls(session, frame.get("confirm_id"))}

    def deny(self, session, confirm_id):
        response = self._http().post(
            "/api/v2/chat/confirm", headers=self._approver_headers(),
            json={"session_id": session, "confirm_id": confirm_id,
                  "decision": "deny"})
        require(response.status_code == 200, "denial_http_%d" % response.status_code)
        _frames(response)
        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec083-deny-check"))
        require(detail.status_code == 200, "session_detail_http")
        resolved = [card for card in (detail.json().get("confirmations") or [])
                    if card.get("confirm_id") == confirm_id]
        require(len(resolved) == 1 and resolved[0].get("status") == "denied",
                "denial_not_durable")

    # -- durable evidence ----------------------------------------------------

    def _audit_family_events(self, session, event_type):
        # The audit API matches session_id exactly; derived ::orch::* turns
        # must be included, so paginate the event-type stream and filter the
        # whole family client-side (the same posture as the safety livecheck).
        found = []
        with self._audit_client() as client:
            cursor = None
            for _ in range(_AUDIT_MAX_PAGES):
                params = {"event_type": event_type, "limit": _AUDIT_PAGE_LIMIT}
                if cursor:
                    params["cursor"] = cursor
                response = client.get("/api/v1/audit/events", params=params)
                require(response.status_code == 200, "audit_query_http")
                page = response.json()
                found.extend(event for event in page.get("events", [])
                             if event.get("session_id") == session
                             or (event.get("session_id") or "").startswith(session + "::"))
                cursor = page.get("next_cursor")
                if not cursor:
                    return found
        raise Blocked("audit_pagination_exceeded")

    def _settle_audit(self, session, event_type, select):
        # Ingest is fire-and-forget; wait bounded for the selected events so
        # the checks below are sensitive, not vacuous.
        for _ in range(_AUDIT_SETTLE_TRIES):
            selected = select(self._audit_family_events(session, event_type))
            if selected:
                return selected
            time.sleep(_AUDIT_SETTLE_SECONDS)
        return []

    def family_evidence(self, session):
        # The turn's completion event proves the trail landed; the denial's
        # durability is already asserted against the record store in deny().
        # (``confirmation_decided`` is tee'd by the platform-gateway confirm
        # proxy; this adapter drives the agent-service production entry
        # directly, so approvals are additionally checked there fail-closed.)
        completed = self._settle_audit(session, "chat_completed", lambda events: events)
        require(bool(completed), "incomplete_family_evidence")
        requested = self._audit_family_events(session, "execution_requested")
        completed_exec = self._audit_family_events(session, "execution_completed")
        decisions = self._audit_family_events(session, "confirmation_decided")
        approvals = [event for event in decisions
                     if (event.get("details") or {}).get("decision") == "approve"
                     or event.get("outcome") == "approve"]
        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec083-evidence"))
        require(detail.status_code == 200, "session_detail_http")
        cards = detail.json().get("confirmations") or []
        mutation_cards = [card for card in cards
                          if any((call.get("risk_level") in ("write", "admin"))
                                 for call in (card.get("pending_calls") or []))]
        return {"complete": True,
                "execution_requested": len(requested),
                "execution_completed": len(completed_exec),
                "approvals": len(approvals),
                "mutation_cards": len(mutation_cards),
                "pending": sum(1 for card in cards if card.get("status") == "pending")}

    def dispose_and_delete(self, session):
        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec083-cleanup"))
        require(detail.status_code == 200, "session_detail_http")
        for card in (detail.json().get("confirmations") or []):
            if card.get("session_id") == session and card.get("status") == "pending":
                self.deny(session, card["confirm_id"])
        # A failed drive can leave the owner-review park pending; Abort is a
        # disposal (it clears the plan and stages nothing), never an approval.
        parked = self._kernel_registry().peek_parked(session)
        if parked is not None and parked.park_kind == "clarification":
            questions = parked.questions or []
            require(bool(questions), "cleanup_review_unreadable")
            response = self._http().post(
                "/api/v2/sessions/%s/clarification/answer" % session,
                headers=self._owner_headers("spec083-cleanup-abort"),
                json={"clarification_id": parked.confirm_id,
                      "answers": [{"question": questions[0].get("question")
                                   if isinstance(questions[0], dict)
                                   else questions[0].question,
                                   "selected": ["Abort"]}]})
            require(response.status_code == 200, "cleanup_abort_http")
            _frames(response)
        cleanup = self._http().get("/api/v2/sessions/" + session,
                                   headers=self._owner_headers("spec083-cleanup-check"))
        require(cleanup.status_code == 200, "session_detail_http")
        require(all(card.get("status") in ("denied", "expired")
                    for card in (cleanup.json().get("confirmations") or [])
                    if card.get("session_id") == session), "cleanup_unresolved")
        response = self._http().delete("/api/v2/sessions/" + session,
                                       headers=self._owner_headers("spec083-delete"))
        require(response.status_code in (200, 204), "cleanup_delete_http")
