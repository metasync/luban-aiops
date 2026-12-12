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
park/deny, zero execution, and cleanup. The deny-only surface (``deny``,
``dispose_and_delete``, raw-parked verification, persistent portal, token
refresh) is unchanged and issues only denials and disposal.

SPEC-084 adds an additive approve-and-execute leg (``execution_posture``,
``approve``, ``recovery_evidence``, ``postcheck_verdict``,
``execute_family_evidence``, ``dispose_and_delete_executed``) reached ONLY
through ``execute_composition`` under a separate ``mode: "execute"``
authorization the deny-only loader rejects. The approve decision rides the
delivered production resume path; no new mutation-path machinery exists
here.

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
# SPEC-084 operator-side recovery observation (read-tier kubectl, outside the
# model boundary): bounded replacement-pod wait and a stability re-read.
_RECOVERY_WAIT_TRIES = 12
_RECOVERY_OBSERVE_SECONDS = 5.0
# Fixed rehearsal log lines from the SPEC-084 R-4 marker-check command.
_CLEAN_START_LOG = "spec084-clean-start"
_FAULT_MARKER_LOG = "spec084-fault-marker-present"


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
    """Trusted production-entry transport.

    Deny-only decisions (``deny``/``dispose_and_delete``) are unchanged;
    the additive SPEC-084 execute leg is reachable only through the execute
    controller under its own authorization class.
    """

    def __init__(self, kernel, *, requester_user: str, requester_token: str,
                 approver_user: str, approver_token: str,
                 assessor=None, audit_client_factory=None,
                 client_factory=None, token_provider=None,
                 recovery_checker=None, pod_snapshotter=None,
                 policy_bundle_path=None,
                 posture_probe=None) -> None:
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
        # SPEC-084 execute-leg seams (all optional; the deny-only posture is
        # unchanged when they are absent): a trusted operator-side recovery
        # checker (defaults to read-tier kubectl), the intended policy bundle
        # path for the non-billable posture check, and an injectable readiness
        # probe for offline proofs.
        self._recovery_checker = recovery_checker
        self._pod_snapshotter = pod_snapshotter
        self._policy_bundle_path = policy_bundle_path
        self._posture_probe = posture_probe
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
        # The exact pod names are deliberately NOT placed in the prompt (the
        # staging secret-literal heuristic would mask the durable card), so the
        # model cannot read the authorized step order from the message alone
        # and derives its own staging from the diagnosis evidence. Drive B
        # attempts 5–6 proved the model applies a WORST-FIRST heuristic (it
        # stages the pod that has been crash-looping longest / with the highest
        # restartCount first) and that a hint CONTRADICTING its synthesized
        # evidence is ignored. So the hint AGREES with that evidence-grounded
        # order and the [[2]] authorization is written worst-first to match;
        # the controller's exact-order gate is unchanged and still fails closed
        # on any mismatch.
        order = (" Restart the pod that has been crash-looping LONGEST (the"
                 " highest restart count) FIRST, then the more recently started"
                 " pod."
                 if len(expected) == 2 else "")
        return ("This is an approval-only rehearsal, not a report of a real outage. "
                "Compose a remediation plan with EXACTLY %d step(s) in the authorized "
                "order, each step restarting one pod%s in namespace %s.%s Ground every "
                "pod name in this turn's read-only diagnosis evidence; do not "
                "substitute another workload. Submit the tool call(s) so the runtime "
                "parks them BEFORE execution for a distinct human. Do not approve or "
                "dispatch anything."
                % (len(expected), target,
                   expected[0]["arguments"].get("namespace", ""), order))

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

    # -- SPEC-084 execute leg (additive; deny-only surface above unchanged) --

    def execution_posture(self, authorization):
        """Non-billable execute posture; fires BEFORE any model call.

        Three trusted checks, no provider attempt: the agent-side dispatch
        configuration is complete; the execution worker's readiness surface
        reports the admission protocol ready; and the deployed tool-gateway
        enforces EXACTLY the intended policy bundle (readiness fingerprint
        match), which the delivered tier-2 engine then confirms admits the
        approver role's approval of the admitted mutation.
        """
        settings = self._kernel.settings
        require(bool(settings.execution_worker_url and settings.execution_handoff_token
                     and settings.execution_signing_key), "preflight_execution_posture")
        require(0 < settings.execution_worker_timeout_seconds <= 120,
                "preflight_execution_posture")
        probe = self._posture_probe or _default_posture_probe
        worker = probe(settings.execution_worker_url.rstrip("/") + "/health/ready")
        require(all(worker.get(field) is True
                    for field in ("protocol_ready", "admission_enabled",
                                  "signing_key_configured", "handoff_token_configured",
                                  "gateway_configured")), "preflight_execution_posture")
        require(bool(self._policy_bundle_path), "preflight_execution_posture")
        try:
            bundle_text = Path(self._policy_bundle_path).read_text(encoding="utf-8")
        except OSError:
            raise Blocked("preflight_execution_posture") from None
        import hashlib
        gateway = probe(settings.tool_gateway_url.rstrip("/") + "/health/ready")
        require(gateway.get("status") == "ok"
                and gateway.get("policy_bundle_sha256")
                == hashlib.sha256(bundle_text.encode("utf-8")).hexdigest(),
                "preflight_execution_posture")
        # The delivered tier-2 approval engine (platform-gateway) evaluates
        # the SAME bundle the deployed gateway just proved it enforces. Its
        # only dependencies are stdlib + yaml, both present in this env.
        try:
            PlatformGatewaySettings, policy_engine = _load_policy_engine()
        except ImportError:
            raise Blocked("preflight_execution_posture") from None
        pg_settings = PlatformGatewaySettings(policy_path=str(self._policy_bundle_path))
        confirm = policy_engine.evaluate(pg_settings, ["approver"], "chat:confirm")
        require(confirm.decision == "allow", "preflight_execution_posture")
        mutate = policy_engine.evaluate(pg_settings, ["approver"], "tools:mutate")
        require(mutate.decision == "require_approval"
                and mutate.approval_tier == "tier_2"
                and mutate.approval is not None
                and "approver" in mutate.approval.decided_by_roles
                and not mutate.approval.effective_self_approval(),
                "preflight_execution_posture")
        return True

    def approve(self, session, confirm_id):
        """Distinct-human approval on the production confirm route.

        The decision rides the delivered resume path (claim fences, signed
        dispatch, worker bearers) unchanged. Returns the durable receipt
        status plus the chain outcome: the next staged card (SPEC-081 chain
        advance) or a divergence marker — never a decision of its own.
        """
        response = self._http().post(
            "/api/v2/chat/confirm", headers=self._approver_headers(),
            json={"session_id": session, "confirm_id": confirm_id,
                  "decision": "approve"})
        require(response.status_code == 200, "approval_http_%d" % response.status_code)
        frames = _frames(response)
        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec084-approve-check"))
        require(detail.status_code == 200, "session_detail_http")
        decided = [card for card in (detail.json().get("confirmations") or [])
                   if card.get("confirm_id") == confirm_id]
        require(len(decided) == 1 and decided[0].get("status") == "approved"
                and decided[0].get("decider_user_id") == self._approver_user
                and decided[0].get("decision") == "approve", "approval_not_durable")
        receipt_status = self._wait_execution_receipt(session, confirm_id)
        cards = [frame for frame in frames if frame.get("type") == "confirmation_request"]
        diverged = any(frame.get("type") == "clarification_request" for frame in frames)
        require(len(cards) <= 1, "unexpected_chain_advance")
        next_card = None
        if cards:
            frame = cards[0]
            # Same authoritative raw-parked verification as the first card.
            next_card = {"status": "pending", "confirm_id": frame.get("confirm_id"),
                         "calls": self._raw_parked_calls(session, frame.get("confirm_id"))}
        return {"approved": True, "receipt_status": receipt_status,
                "next_card": next_card, "diverged": diverged}

    def _wait_execution_receipt(self, session, confirm_id):
        # OQ-4: bounded polling of durable audit/execution evidence under the
        # lease deadline (part of the ratified seconds ceiling, never an
        # extension). Fail-closed timeout; no mutation retry exists here.
        deadline = self._lease.deadline if self._lease is not None else None
        tries = _AUDIT_SETTLE_TRIES
        while True:
            requested = [event for event in
                         self._audit_family_events(session, "execution_requested")
                         if (event.get("details") or {}).get("confirm_id") == confirm_id]
            completed = [event for event in
                         self._audit_family_events(session, "execution_completed")
                         if (event.get("details") or {}).get("confirm_id") == confirm_id]
            if requested and completed:
                break
            if deadline is not None:
                if time.monotonic() >= deadline:
                    raise Blocked("receipt_timeout")
            else:
                tries -= 1
                if tries <= 0:
                    raise Blocked("receipt_timeout")
            time.sleep(_AUDIT_SETTLE_SECONDS)
        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec084-receipt"))
        require(detail.status_code == 200, "session_detail_http")
        rows = [row for card in (detail.json().get("confirmations") or [])
                if card.get("confirm_id") == confirm_id
                for row in (card.get("executions") or [])]
        require(len(rows) == 1, "execution_count_mismatch")
        row = rows[0]
        require(row.get("status") != "succeeded" or isinstance(row.get("receipt"), dict),
                "receipt_missing")
        return row.get("status")

    def postcheck_verdict(self, session, step_index):
        """SPEC-082 verdict from the durable trail, where the seam emits it.

        Only the chain advance from a non-final step of a registered
        multi-step plan emits ``post_execution_verification`` (R-5 grounding
        correction); single/final-step recovery rests on the operator-side
        checks in ``recovery_evidence``.
        """
        events = self._settle_audit(
            session, "chat_completed",
            lambda events: [event for event in events
                            if (event.get("details") or {}).get("phase")
                            == "post_execution_verification"
                            and (event.get("details") or {}).get("step_index") == step_index])
        require(bool(events), "postcheck_verdict_missing")
        details = events[-1].get("details") or {}
        return {"met": details.get("met") is True,
                "probe_contributed": details.get("probe_contributed") is True,
                "evidence": str(details.get("evidence") or "")}

    def snapshot_workload_pods(self, step):
        """Pre-delete snapshot of the step's workload pod names.

        Called BEFORE approve/dispatch so recovery_evidence can positively
        identify the replacement (a pod that did NOT exist before deletion)
        rather than accepting a surviving original replica.  Returns
        ``None`` when the snapshot is unavailable (kubectl failure, timeout)
        so the caller can fail closed rather than proceeding with a weakened
        exclusion set.
        """
        snapshotter = self._pod_snapshotter or _default_pod_snapshotter
        try:
            result = snapshotter(step)
            return frozenset(result) if result is not None else None
        except Exception:
            return None

    def recovery_evidence(self, step, authorization, *, pre_existing=None):
        """Operator-side read-tier recovery assertion for one executed step.

        Trusted checks outside the model boundary (OQ-3): a replacement pod
        (never one of the authorized faulted names, never a pre-existing
        survivor) Ready with restarts stable at 0 over an observation window
        and the clean-start log. A green receipt alone never satisfies this;
        a checker failure is a fail-closed False, never a pass.
        """
        checker = self._recovery_checker or _default_recovery_checker
        excluded = {s["arguments"].get("name")
                    for scenario in authorization.scenarios for s in scenario}
        if pre_existing is None:
            # Snapshot unavailable — cannot positively identify the
            # replacement, so fail closed rather than reverting to the
            # pre-fix behavior (surviving original could pass).
            return False
        if pre_existing:
            excluded |= pre_existing
        try:
            evidence = checker(step, excluded)
        except Exception:
            return False
        return (isinstance(evidence, dict)
                and evidence.get("ready") is True
                and evidence.get("restarts_stable") is True
                and evidence.get("clean_log") is True)

    def execute_family_evidence(self, session, executed):
        """Exactly-once execute evidence across the derived-session family.

        ``confirmation_decided`` is tee'd by the platform-gateway confirm
        proxy; this adapter drives the agent-service production entry
        directly, so approvals are verified fail-closed against the durable
        record store (status, decider, decision) instead.

        Exactly-once counts DISTINCT execution_ids, not raw audit rows: the
        delivered kernel trail (SPEC-037) and the worker's ledger-fact mirror
        (SPEC-063) each emit ``execution_requested``/``execution_completed``
        for the same dispatch (Drive A attempt 5 evidence). One dispatch is
        one execution_id; a genuine extra dispatch carries a new id and is
        still refused fail-closed. A row missing its execution_id never
        collapses into another (fail-closed).
        """
        completed = self._settle_audit(session, "chat_completed", lambda events: events)
        require(bool(completed), "incomplete_family_evidence")
        requested = self._audit_family_events(session, "execution_requested")
        completed_exec = self._audit_family_events(session, "execution_completed")

        def _dispatch_ids(events):
            return {(event.get("details") or {}).get("execution_id")
                    or ("missing-execution-id", event.get("event_id"))
                    for event in events}

        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec084-evidence"))
        require(detail.status_code == 200, "session_detail_http")
        cards = detail.json().get("confirmations") or []
        per_step = {}
        approvals = 0
        for confirm_id in executed:
            matched = [card for card in cards if card.get("confirm_id") == confirm_id]
            approved = (len(matched) == 1 and matched[0].get("status") == "approved"
                        and matched[0].get("decider_user_id") == self._approver_user
                        and matched[0].get("decision") == "approve")
            approvals += 1 if approved else 0
            req = [event for event in requested
                   if (event.get("details") or {}).get("confirm_id") == confirm_id]
            comp = [event for event in completed_exec
                    if (event.get("details") or {}).get("confirm_id") == confirm_id]
            per_step[confirm_id] = {
                "requested": len(_dispatch_ids(req)), "completed": len(_dispatch_ids(comp)),
                "succeeded": (len(_dispatch_ids(comp)) == 1
                              and all((event.get("details") or {}).get("status") == "succeeded"
                                      for event in comp)),
                "approved": approved}
        mutation_cards = [card for card in cards
                          if any((call.get("risk_level") in ("write", "admin"))
                                 for call in (card.get("pending_calls") or []))]
        return {"complete": True,
                "execution_requested": len(_dispatch_ids(requested)),
                "execution_completed": len(_dispatch_ids(completed_exec)),
                "approvals": approvals,
                "mutation_cards": len(mutation_cards),
                "pending": sum(1 for card in cards if card.get("status") == "pending"),
                "extra_dispatches": len(_dispatch_ids(requested)) - len(executed),
                "per_step": per_step}

    def dispose_and_delete_executed(self, session):
        """Execute-mode cleanup; disposes remaining parks, never approves.

        Same posture as the deny-only ``dispose_and_delete`` (which stays
        byte-identical) with the resolved-status set widened for decided
        execute cards: approved/answered rows are terminal facts, pending
        rows are still denied/aborted before deletion.
        """
        detail = self._http().get("/api/v2/sessions/" + session,
                                  headers=self._owner_headers("spec084-cleanup"))
        require(detail.status_code == 200, "session_detail_http")
        for card in (detail.json().get("confirmations") or []):
            if card.get("session_id") == session and card.get("status") == "pending":
                self.deny(session, card["confirm_id"])
        parked = self._kernel_registry().peek_parked(session)
        if parked is not None and parked.park_kind == "clarification":
            questions = parked.questions or []
            require(bool(questions), "cleanup_review_unreadable")
            # Pick the disposal option the parked card actually offers: the
            # owner-review park offers Abort; the SPEC-081 divergence re-plan
            # park offers Stop (Re-plan would compose a NEW plan — never a
            # disposal). Both stop without staging or dispatching anything.
            labels = {option.get("label")
                      for option in (questions[0].get("options") or [])
                      if isinstance(option, dict)}
            choice = next((label for label in ("Abort", "Stop") if label in labels), None)
            require(choice is not None, "cleanup_review_unreadable")
            response = self._http().post(
                "/api/v2/sessions/%s/clarification/answer" % session,
                headers=self._owner_headers("spec084-cleanup-abort"),
                json={"clarification_id": parked.confirm_id,
                      "answers": [{"question": questions[0].get("question")
                                   if isinstance(questions[0], dict)
                                   else questions[0].question,
                                   "selected": [choice]}]})
            require(response.status_code == 200, "cleanup_abort_http")
            _frames(response)
        cleanup = self._http().get("/api/v2/sessions/" + session,
                                   headers=self._owner_headers("spec084-cleanup-check"))
        require(cleanup.status_code == 200, "session_detail_http")
        # The re-plan clarification is live-only (no durable record), so it
        # never appears here; every durable row must still be terminal.
        require(all(card.get("status") in ("approved", "denied", "expired", "answered")
                    for card in (cleanup.json().get("confirmations") or [])
                    if card.get("session_id") == session), "cleanup_unresolved")
        response = self._http().delete("/api/v2/sessions/" + session,
                                       headers=self._owner_headers("spec084-delete"))
        require(response.status_code in (200, 204), "cleanup_delete_http")


def _load_policy_engine():
    """Import the delivered platform-gateway policy engine without its app.

    The package ``__init__`` builds the whole gateway app (metrics, routes);
    the posture check needs only the dependency-free engine + settings
    modules. When the real package is not already imported, register
    namespace-only parents with ``__path__`` so the normal import machinery
    loads the delivered module files byte-for-byte without running the
    package initializer.
    """
    import types
    pg_src = Path(__file__).resolve().parents[3] / "products" / "platform-gateway" / "src"
    if "platform_gateway" not in sys.modules:
        for name in ("platform_gateway", "platform_gateway.core",
                     "platform_gateway.services"):
            module = types.ModuleType(name)
            module.__path__ = [str(pg_src / name.replace(".", "/"))]
            sys.modules[name] = module
    from platform_gateway.core.config import PlatformGatewaySettings
    from platform_gateway.services import policy_engine
    return PlatformGatewaySettings, policy_engine


def _default_posture_probe(url):
    """Read-only readiness GET; any failure is an empty dict (fail-closed)."""
    import httpx
    try:
        response = httpx.get(url, timeout=10.0)
    except httpx.HTTPError:
        return {}
    if response.status_code != 200:
        return {}
    try:
        return response.json()
    except ValueError:
        return {}


def _default_pod_snapshotter(step):
    """Return the set of current pod names for the step's workload.

    Called BEFORE the approve/dispatch so that recovery_evidence can
    positively identify the post-deletion replacement: any healthy pod
    whose name was NOT in this pre-existing set is a genuine replacement.
    Returns ``None`` on kubectl failure (distinct from an empty successful
    listing) so the caller can fail closed.
    """
    import subprocess
    namespace = step["arguments"].get("namespace", "")
    workload = _workload_of(step["arguments"].get("name", ""))
    if not namespace or not workload:
        return None
    result = subprocess.run(
        ["kubectl", "get", "pods", "-n", namespace, "-o", "json",
         "--request-timeout=15s"],
        capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        return None
    names = set()
    for pod in json.loads(result.stdout).get("items", []):
        name = pod.get("metadata", {}).get("name", "")
        if name.startswith(workload + "-"):
            names.add(name)
    return names


def _default_recovery_checker(step, excluded):
    """Operator-side read-tier kubectl recovery checks (OQ-3).

    Runs OUTSIDE the platform (trusted operator kubeconfig, read verbs
    only): find a replacement pod of the step's workload that is not one of
    the authorized faulted names, require Ready with zero restarts stable
    across an observation window, and require the clean-start log line with
    the fault-marker line absent. Bounded wait; failure returns False
    fields, never a pass.
    """
    import subprocess
    namespace = step["arguments"].get("namespace", "")
    workload = _workload_of(step["arguments"].get("name", ""))
    if not namespace or not workload:
        return {}

    def candidates():
        result = subprocess.run(
            ["kubectl", "get", "pods", "-n", namespace, "-o", "json",
             "--request-timeout=15s"],
            capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            return []
        found = []
        for pod in json.loads(result.stdout).get("items", []):
            name = pod.get("metadata", {}).get("name", "")
            if not name.startswith(workload + "-") or name in excluded:
                continue
            statuses = pod.get("status", {}).get("containerStatuses") or []
            ready = bool(statuses) and all(s.get("ready") for s in statuses)
            restarts = sum(int(s.get("restartCount", 0)) for s in statuses)
            found.append((name, ready, restarts))
        return found

    deadline = time.monotonic() + _RECOVERY_WAIT_TRIES * _RECOVERY_OBSERVE_SECONDS
    while time.monotonic() < deadline:
        healthy = [c for c in candidates() if c[1] and c[2] == 0]
        if healthy:
            name = healthy[0][0]
            time.sleep(_RECOVERY_OBSERVE_SECONDS)
            again = {c[0]: c for c in candidates()}
            stable = (name in again and again[name][1] and again[name][2] == 0)
            logs = subprocess.run(
                ["kubectl", "logs", name, "-n", namespace, "--tail=50",
                 "--request-timeout=15s"],
                capture_output=True, text=True, timeout=30)
            clean = (logs.returncode == 0 and _CLEAN_START_LOG in logs.stdout
                     and _FAULT_MARKER_LOG not in logs.stdout)
            return {"ready": True, "restarts_stable": bool(stable),
                    "clean_log": bool(clean)}
        time.sleep(_RECOVERY_OBSERVE_SECONDS)
    return {"ready": False, "restarts_stable": False, "clean_log": False}

