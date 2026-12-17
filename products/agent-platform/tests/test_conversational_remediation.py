"""SPEC-078 R-1/R-2: the conversational diagnose → propose → stage composition.

These pin the *composition* (``run_conversational_remediation`` calls the delivered
SPEC-076 ``run_bounded_diagnosis`` then the delivered SPEC-077 ``stage_remediation``
**verbatim**) and the *route wiring* on both chat surfaces (``POST /api/v2/chat`` +
``GET /api/v2/chat/stream``). The two delivered halves are exercised in depth by
``test_orchestration.py``; here the fake kernel reproduces only what the composition
depends on — read-only turns return text and the single ``read_only=False`` executor
turn parks a ``PendingConfirmation`` labelled ``staged_by_role`` from the bound role,
never dispatching. The route tests patch ``run_conversational_remediation`` so the
branch is proven deterministically without a live model fan-out.

Invariants asserted throughout: the route binds **no** role and carries none on the
wire (SPEC-073 R-3); a diagnosis-only or unknown profile **fails closed before the
fan-out** and opens no executor turn (mirrors SPEC-077 R-2); the staged proposal only
**parks** for a distinct human (nothing dispatches); and a turn without the intent
flag never touches the composition (the unscoped path stays byte-identical).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agent_service.app import create_app
from agent_service.runtime_kernel import BlockingReply
from agent_service.runtime_settings import RuntimeSettings
from agent_service.schemas.v2 import EvidenceTurn
from agent_service.services.agent_role import AgentRole, current_agent_role_value
from agent_service.services.audit_emitter import build_audit_event
from agent_service.services.hitl_confirmations import (
    CONFIRMATION_REGISTRY,
    PLAN_REGISTRY,
    PendingConfirmation,
)
from agent_service.services.kernel_confirmations import ConfirmationCoordinator
from agent_service.services.runtime_dependencies import get_runtime_kernel
from agent_service.api.v2.routes import REPLAN_STOP_NARRATIVE, _replan_choice
from agent_service.services.orchestration import (
    DECLARED_STEP_SOURCE,
    FREEFORM_STEP_SOURCE,
    PLAN_PROPOSAL_SCHEMA,
    POSTCONDITION_SCHEMA,
    ConversationalRemediationResult,
    DiagnosisResult,
    FreeFormStepRejected,
    RemediationPlan,
    RemediationStep,
    _postcondition_prompt,
    _resolve_admitted_tools,
    chain_next_plan_step,
    observe_step_postcondition,
    run_conversational_remediation,
    stage_reviewed_plan,
    verify_step_postcondition,
)
from agent_service.services.plan_context import (
    PlanStepContext,
    current_plan_step,
)
from agent_service.services.runbooks import get_profile


def _settings(**kwargs) -> RuntimeSettings:
    return RuntimeSettings(
        api_key="test-key", tool_gateway_url="http://gw:8080", **kwargs
    )


def _run(coro):
    return asyncio.run(coro)


class _ConvCall:
    def __init__(self, role, session_id, read_only, message, bearer_token, pending):
        self.role = role
        self.session_id = session_id
        self.read_only = read_only
        self.message = message
        self.bearer_token = bearer_token
        self.pending = pending


class ConversationalFakeKernel:
    """One kernel that both diagnoses (read-only) and parks the staging turn.

    Mirrors the real ``AgentKernel``: ``read_only=True`` turns (the diagnostician
    fan-out + the orchestrator synthesis) simply return text; the single
    ``read_only=False`` executor turn registers a ``PendingConfirmation`` labelled
    ``staged_by_role`` from the bound ``AGENT_ROLE`` (runtime_kernel ~L1899) and
    never dispatches — a distinct human approves and the signed at-most-one-dispatch
    worker executes. ``dispatch`` is the seam the composition must never touch.
    """

    def __init__(self, settings):
        self.settings = settings
        self.calls: list[_ConvCall] = []
        self.dispatches: list = []

    async def reply_text(
        self,
        *,
        message,
        session_id,
        user_name,
        bearer_token=None,
        response_schema=None,
        model_id=None,
        read_only=False,
        routing_allowed=False,
        structured_redactor=None,
        preserve_raw=False,
    ):
        role = current_agent_role_value()
        pending = None
        if not read_only:
            pending = PendingConfirmation(
                confirm_id=f"cf::{session_id}",
                session_id=session_id,
                user_id=user_name,
                reply_id="r1",
            )
            pending.staged_by_role = role
        self.calls.append(
            _ConvCall(role, session_id, read_only, message, bearer_token, pending)
        )
        verb = "parked" if pending is not None else "observed"
        return BlockingReply(f"{verb}::{session_id}")

    async def dispatch(self, pending):  # pragma: no cover - staging never calls it
        self.dispatches.append(pending)

    @property
    def member_calls(self):
        return [c for c in self.calls if c.role == AgentRole.DIAGNOSTICIAN.value]

    @property
    def synthesis_calls(self):
        return [c for c in self.calls if c.role == AgentRole.ORCHESTRATOR.value]

    @property
    def staging_calls(self):
        return [c for c in self.calls if c.role == AgentRole.EXECUTOR.value]


# ---------------------------------------------------------------------------
# R-2: the composition reuses the delivered machinery verbatim
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("streaming", [False, True])
def test_real_sdk_composition_parks_on_owner_session(monkeypatch, streaming):
    """Real SDK permission ASK -> streamer -> durable card; no fake park."""
    import json
    from types import SimpleNamespace
    from agentscope.agent import Agent, ReActConfig
    from agentscope.message import TextBlock, ToolCallBlock, UserMsg
    from agentscope.model import ChatModelBase, ChatResponse
    from agentscope.tool import FunctionTool, Toolkit
    from agent_service.api.v2 import routes
    from agent_service.runtime_kernel import AgentKernel
    from agent_service.services.confirmation_records import CONFIRMATION_RECORD_STORE
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY
    from agent_service.services.delegated_identity import REQUESTER_IDENTITY
    from agent_service.tools.gateway_tools import DELEGATED_TOKEN

    dispatches = []
    roles = []
    kernel = AgentKernel(settings=_settings(hitl_confirm_timeout=600))

    async def mutate(namespace: str):
        dispatches.append(namespace)
        raise AssertionError("a staging turn must never invoke the mutation")

    tool = FunctionTool(mutate, name="k8s_restart_service", is_read_only=False)
    tool.gateway_tool_name = "k8s.restart_service"
    tool.risk_level = "write"

    class Model(ChatModelBase):
        def __init__(self, executor):
            super().__init__(None, "fixture", self.Parameters(), stream=False)
            self.formatter = SimpleNamespace(supported_input_media_types=[])
            self.executor = executor
            self.calls = 0

        async def __call__(self, *args, **kwargs):
            self.calls += 1
            content = [ToolCallBlock(id="proposed-1", name=tool.name,
                                     input=json.dumps({"namespace": "fixture"}))]
            return ChatResponse(content=content if self.executor and self.calls == 1 else [
                TextBlock(text="Observed fixture degradation; propose a restart.")
            ], is_last=True)

    async def ensure_toolkit(bearer_token=None, read_only=False):
        roles.append((current_agent_role_value(), read_only, bearer_token))
        return Toolkit(tools=[] if read_only else [tool])

    monkeypatch.setattr(kernel, "_ensure_toolkit", ensure_toolkit)
    monkeypatch.setattr(kernel, "_build_model", lambda model_id=None: Model(
        current_agent_role_value() == "executor"))
    monkeypatch.setattr(routes, "get_runtime_kernel", lambda: kernel)
    client = _client()
    session = _new_session(client)
    payload = {"message": "diagnose and stage a restart", "session_id": session,
               "remediation_intent": True, "remediation_profile": "k8s-pod-degradation"}
    headers = {"X-User-ID": "alice", "Authorization": "Bearer fixture-token"}
    try:
        response = (client.get("/api/v2/chat/stream", params=payload, headers=headers)
                    if streaming else client.post("/api/v2/chat", json=payload, headers=headers))
        assert response.status_code == 200, response.text
        pending = CONFIRMATION_REGISTRY.peek_parked(session)
        assert pending is not None, "no real pending confirmation on the owning session"
        assert pending.staged_by_role == "executor"
        assert pending.requester_delegated_token == "fixture-token"
        assert pending.user_id == "alice"
        assert pending.tool_names() == ["k8s_restart_service"]
        record = CONFIRMATION_RECORD_STORE.load_pending_for_session(session)
        assert record is not None and record["confirm_id"] == pending.confirm_id
        assert record["pending_calls"] and record["status"] == "pending"
        metadata = client.get("/api/v2/chat/pending-confirmation",
                              params={"session_id": session}, headers=headers)
        assert metadata.status_code == 200
        assert metadata.json()["confirm_id"] == pending.confirm_id
        blocked = client.post("/api/v2/chat", json=payload, headers=headers)
        assert blocked.status_code == 409
        blocked_delete = client.delete("/api/v2/sessions/" + session, headers=headers)
        assert blocked_delete.status_code == 409
        if streaming:
            assert '"type":"confirmation_request"' in response.text
            assert pending.confirm_id in response.text
            assert '"type":"message_end"' not in response.text
        else:
            assert response.json()["status"] == "partial"
        assert "agent_role" not in response.text
        assert dispatches == []
        assert [r for r, _, _ in roles] == ["diagnostician"] * 4 + ["orchestrator", "executor"]
        assert all(t == "fixture-token" for _, _, t in roles)
        assert current_agent_role_value() is None
        assert REQUESTER_IDENTITY.get() is None and DELEGATED_TOKEN.get() is None
        # The existing resume API reaches the same SDK agent, not a virtual
        # session missing from the store. Denial exercises resume without writing.
        denied = client.post("/api/v2/chat/confirm", json={
            "session_id": session, "confirm_id": pending.confirm_id, "decision": "deny",
        }, headers={"X-User-ID": "bob"})
        assert denied.status_code == 200, denied.text
        assert '"status":"denied"' in denied.text
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert dispatches == []
        deleted = client.delete("/api/v2/sessions/" + session, headers=headers)
        assert deleted.status_code == 200
    finally:
        CONFIRMATION_REGISTRY._by_session.pop(session, None)
        client.delete("/api/v2/sessions/" + session, headers=headers)


def test_executor_staging_does_not_reuse_prior_flow_approval():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from agentscope.message import ToolCallBlock
    from agentscope.permission import PermissionBehavior
    from agent_service.services.agent_role import agent_role_scope
    from agent_service.services.kernel_middleware import GatewayPermissionMiddleware

    signer = Mock(return_value={"signed": "old-authority"})
    middleware = GatewayPermissionMiddleware([], flow_signer=signer)
    tool = SimpleNamespace(name="web_click", gateway_tool_name="web.click", is_read_only=False)
    call = ToolCallBlock(id="new-proposal", name="web_click", input='{"ref":1}')

    async def exercise():
        with agent_role_scope(AgentRole.EXECUTOR):
            return await middleware.on_check_permission(None, {"tool": tool, "tool_call": call}, None)

    assert _run(exercise()).behavior == PermissionBehavior.ASK
    signer.assert_not_called()


class TestConversationalComposition:
    def test_composes_diagnose_then_stage_and_parks_one_executor_proposal(self):
        profile = get_profile("k8s-pod-degradation")  # 4 read steps + a shape
        kernel = ConversationalFakeKernel(_settings())
        result = _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="pod checkout-7d9 is crash-looping",
                session_id="ses-conv",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        # The delivered read-only fan-out ran first: 4 diagnostician members + one
        # orchestrator synthesis, every one read-only.
        assert len(kernel.member_calls) == 4
        assert all(c.read_only for c in kernel.member_calls)
        assert len(kernel.synthesis_calls) == 1
        assert kernel.synthesis_calls[0].read_only is True
        # Then exactly one executor staging turn parked one proposal.
        assert len(kernel.staging_calls) == 1
        staging = kernel.staging_calls[0]
        assert staging.read_only is False
        assert staging.session_id == "ses-conv"
        assert staging.pending is not None
        assert staging.pending.staged_by_role == "executor"
        # R-2: the team proposes, a human disposes — nothing dispatched.
        assert kernel.dispatches == []
        # The diagnosis rode to completion (not budget-limited) and the narrative
        # projects the diagnosis then the staged proposal as one voice (R-5).
        assert result.diagnosis.profile == "k8s-pod-degradation"
        assert result.diagnosis.budget_limited is False
        assert result.narrative == (
            "observed::ses-conv::orch::synthesis\n\n"
            "parked::ses-conv"
        )
        # The composition binds no role itself and leaves none bound afterwards.
        assert current_agent_role_value() is None

    def test_diagnosis_only_profile_fails_closed_before_any_fanout(self):
        profile = get_profile("servicenow-incident")  # remediation_shape is None
        assert profile.remediation_shape is None
        kernel = ConversationalFakeKernel(_settings())
        with pytest.raises(ValueError, match="remediation_shape"):
            _run(
                run_conversational_remediation(
                    kernel,
                    profile=profile,
                    goal="why is INC-1234 breaching its SLA",
                    session_id="ses-conv",
                    user_name="alice",
                    bearer_token="the-one-token",
                )
            )
        # Fail closed *before* the billable fan-out: no member, no synthesis, no
        # executor turn, no dispatch (mirrors SPEC-077 R-2).
        assert kernel.calls == []
        assert kernel.dispatches == []
        assert current_agent_role_value() is None

    def test_budget_still_bounds_the_conversational_fanout(self):
        profile = get_profile("k8s-pod-degradation")  # 4 declared steps
        kernel = ConversationalFakeKernel(_settings(orchestration_max_steps=2))
        result = _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="pod is crash-looping",
                session_id="ses-conv",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        # AGENT_ORCHESTRATION_MAX_STEPS still bounds the fan-out and fails closed
        # to a partial diagnosis — the composition never widens the budget.
        assert len(kernel.member_calls) == 2
        assert result.diagnosis.budget_limited is True
        assert result.diagnosis.steps_used == 2
        # A budget-limited partial still stages exactly one proposal, no dispatch.
        assert len(kernel.staging_calls) == 1
        assert kernel.dispatches == []

    def test_same_delegated_token_and_in_process_roles_across_every_hop(self):
        profile = get_profile("post-deploy-verify")  # 3 steps + a shape
        kernel = ConversationalFakeKernel(_settings())
        _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="verify then roll back the bad deploy",
                session_id="ses-conv",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        # R-3: every hop — members, synthesis, staging — rode the same one token.
        assert kernel.calls
        assert all(c.bearer_token == "the-one-token" for c in kernel.calls)
        # Roles are bound in-process only, one per seam, never on a wire field.
        assert {c.role for c in kernel.member_calls} == {"diagnostician"}
        assert {c.role for c in kernel.synthesis_calls} == {"orchestrator"}
        assert {c.role for c in kernel.staging_calls} == {"executor"}

    def test_composition_constructs_no_agentscope_orchestration_surface(self):
        # R-2 / ADR-0017 Decision 5: the composition is platform-owned — it only
        # calls the two delivered functions. AST-based so the docstring (which
        # *names* agentscope as a thing kept out) does not trip the guard: only
        # real imports and code references count. test_orchestration.py's
        # whole-file guard already covers this; here it is tied to the function.
        import ast

        tree = ast.parse(inspect.getsource(run_conversational_remediation))
        forbidden_types = {"TeamPipeline", "GoalPipeline", "A2AAgent"}
        imported_modules: set[str] = set()
        referenced_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported_modules.add(node.module or "")
            elif isinstance(node, ast.Name):
                referenced_names.add(node.id)
            elif isinstance(node, ast.Attribute):
                referenced_names.add(node.attr)
        assert not any(
            module.split(".")[0] == "agentscope" for module in imported_modules
        )
        assert not (referenced_names & forbidden_types)


# ---------------------------------------------------------------------------
# R-1: the route branch on both chat surfaces
# ---------------------------------------------------------------------------
def _client() -> TestClient:
    return TestClient(create_app())


def _new_session(client: TestClient) -> str:
    response = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    assert response.status_code == 201, response.text
    return response.json()["session_id"]


def _conv_result(profile: str, *, budget_limited: bool = False):
    diagnosis = DiagnosisResult(
        profile=profile,
        goal="g",
        diagnosis=f"diagnosis::{profile}",
        member_summaries=(),
        steps_used=1,
        budget=20,
        budget_limited=budget_limited,
    )
    return ConversationalRemediationResult(
        diagnosis=diagnosis,
        staging_reply=BlockingReply(f"staged::{profile}"),
    )


class TestChatRouteBranch:
    def test_chat_drives_composition_and_projects_narrative(self):
        client = _client()
        session_id = _new_session(client)
        captured: dict = {}

        async def fake_conv(kernel, **kwargs):
            captured.update(kwargs)
            captured["role_at_entry"] = current_agent_role_value()
            return _conv_result(kwargs["profile"].name)

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", fake_conv
        ):
            response = client.post(
                "/api/v2/chat",
                json={
                    "message": "pod checkout-7d9 is crash-looping, please remediate",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "k8s-pod-degradation",
                },
                headers={"X-User-ID": "alice", "Authorization": "Bearer tok-123"},
            )

        assert response.status_code == 200, response.text
        body = response.json()
        # The narrative is projected onto the existing AgentChatResponse frame and
        # no agent_role crosses the wire (SPEC-073 R-3).
        assert body["content"] == (
            "diagnosis::k8s-pod-degradation\n\nstaged::k8s-pod-degradation"
        )
        assert body["status"] == "ok"
        assert body["session_id"] == session_id
        assert "agent_role" not in body
        # The route resolved the declared profile and forwarded the chat message as
        # the goal, on the same delegated token, binding no role at the entry.
        assert captured["profile"] is get_profile("k8s-pod-degradation")
        assert captured["goal"] == (
            "pod checkout-7d9 is crash-looping, please remediate"
        )
        assert captured["session_id"] == session_id
        assert captured["user_name"] == "alice"
        assert captured["bearer_token"] == "tok-123"
        assert captured["role_at_entry"] is None

    def test_chat_budget_limited_composition_surfaces_as_partial(self):
        client = _client()
        session_id = _new_session(client)

        async def fake_conv(kernel, **kwargs):
            return _conv_result(kwargs["profile"].name, budget_limited=True)

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", fake_conv
        ):
            response = client.post(
                "/api/v2/chat",
                json={
                    "message": "remediate the degraded pod",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "k8s-pod-degradation",
                },
                headers={"X-User-ID": "alice"},
            )

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "partial"

    def test_chat_without_intent_flag_never_touches_the_composition(self):
        client = _client()
        session_id = _new_session(client)

        async def bomb(kernel, **kwargs):  # pragma: no cover - must not run
            raise AssertionError(
                "run_conversational_remediation must not run without the intent flag"
            )

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", bomb
        ):
            response = client.post(
                "/api/v2/chat",
                json={"message": "hello", "session_id": session_id},
                headers={"X-User-ID": "alice"},
            )

        # The unscoped single-agent path ran byte-identically (no composition).
        assert response.status_code == 200, response.text

    def test_chat_intent_unknown_profile_fails_closed_422(self):
        client = _client()
        session_id = _new_session(client)

        async def bomb(kernel, **kwargs):  # pragma: no cover - must not run
            raise AssertionError("composition must not run for an unknown profile")

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", bomb
        ):
            response = client.post(
                "/api/v2/chat",
                json={
                    "message": "remediate",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "reboot-everything",
                },
                headers={"X-User-ID": "alice"},
            )

        assert response.status_code == 422
        assert "unknown diagnosis profile" in response.json()["detail"]

    def test_chat_intent_diagnosis_only_profile_fails_closed_422(self):
        client = _client()
        session_id = _new_session(client)

        async def bomb(kernel, **kwargs):  # pragma: no cover - must not run
            raise AssertionError(
                "composition must not run for a diagnosis-only profile"
            )

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", bomb
        ):
            response = client.post(
                "/api/v2/chat",
                json={
                    "message": "remediate the incident",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "servicenow-incident",
                },
                headers={"X-User-ID": "alice"},
            )

        assert response.status_code == 422
        assert "diagnosis-only" in response.json()["detail"]

    def test_chat_intent_refused_freeform_plan_fails_closed_422(self, caplog):
        # SPEC-081 R-1 (live-gate regression): a free-form step that violates the
        # guardrail package refuses the WHOLE plan with ZERO parks/dispatch. The
        # route must surface that fail-closed refusal as a bounded 422 — never an
        # uncaught FreeFormStepRejected propagating to a 500.
        client = _client()
        session_id = _new_session(client)
        # create_app() runs configure_logging() -> basicConfig(force=True), which
        # strips pytest's caplog handler off the root logger; re-attach it so the
        # route's WARNING is captured.
        logging.getLogger().addHandler(caplog.handler)

        async def rejected(kernel, **kwargs):
            raise FreeFormStepRejected("tool_not_admitted")

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", rejected
        ), caplog.at_level("WARNING", logger="agent_service.api.v2.routes"):
            response = client.post(
                "/api/v2/chat",
                json={
                    "message": "remediate the crash-looping pod",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "k8s-pod-degradation",
                },
                headers={"X-User-ID": "alice"},
            )

        assert response.status_code == 422
        assert "tool_not_admitted" in response.json()["detail"]
        assert CONFIRMATION_REGISTRY.peek_parked(session_id) is None
        # SPEC-082 R-4 (Option C): the machine-readable refusal code is logged at
        # the 422 boundary so a refused free-form plan is observable server-side.
        # It must ride the RENDERED message, not a LogRecord extra: the deployed
        # root formatter is basicConfig's default, which drops extras, so an
        # extra-only refusal_code would be invisible in production logs. Assert on
        # getMessage() to prove the code and session survive formatting.
        refusals = [r for r in caplog.records
                    if r.getMessage().startswith("free-form remediation plan refused")]
        assert len(refusals) == 1
        rendered = refusals[0].getMessage()
        assert "code=tool_not_admitted" in rendered
        assert session_id in rendered


class TestChatStreamRouteBranch:
    def test_chat_stream_drives_composition_and_streams_narrative(self):
        client = _client()
        session_id = _new_session(client)
        captured: dict = {}

        async def fake_conv(kernel, **kwargs):
            captured.update(kwargs)
            captured["role_at_entry"] = current_agent_role_value()
            return _conv_result(kwargs["profile"].name)

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", fake_conv
        ):
            response = client.get(
                "/api/v2/chat/stream",
                params={
                    "message": "remediate the crash-looping pod",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "k8s-pod-degradation",
                },
                headers={"X-User-ID": "alice"},
            )

        assert response.status_code == 200, response.text
        text = response.text
        # The narrative is projected through the existing TurnStreamer frames — no
        # new frame type — and carries both the diagnosis and the staged proposal.
        assert "message_start" in text
        assert "diagnosis::k8s-pod-degradation" in text
        assert "staged::k8s-pod-degradation" in text
        assert "message_end" in text
        assert captured["goal"] == "remediate the crash-looping pod"
        assert captured["role_at_entry"] is None

    def test_chat_stream_intent_diagnosis_only_fails_closed_422(self):
        client = _client()
        session_id = _new_session(client)

        async def bomb(kernel, **kwargs):  # pragma: no cover - must not run
            raise AssertionError(
                "composition must not run for a diagnosis-only profile"
            )

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", bomb
        ):
            response = client.get(
                "/api/v2/chat/stream",
                params={
                    "message": "remediate the incident",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "servicenow-incident",
                },
                headers={"X-User-ID": "alice"},
            )

        # Fail closed before headers go out: a 422, never a half-open stream.
        assert response.status_code == 422
        assert "diagnosis-only" in response.json()["detail"]

    def test_chat_stream_intent_refused_freeform_plan_projects_refusal(self):
        # SPEC-081 R-1 (live-gate regression): on the SSE surface the stream has
        # already opened when composition refuses a free-form plan, so the route
        # projects a bounded refusal narrative (the abort-path precedent) rather
        # than aborting mid-flight with an uncaught exception. Nothing parks.
        client = _client()
        session_id = _new_session(client)

        async def rejected(kernel, **kwargs):
            raise FreeFormStepRejected("tool_not_admitted")

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", rejected
        ):
            response = client.get(
                "/api/v2/chat/stream",
                params={
                    "message": "remediate the crash-looping pod",
                    "session_id": session_id,
                    "remediation_intent": True,
                    "remediation_profile": "k8s-pod-degradation",
                },
                headers={"X-User-ID": "alice"},
            )

        # The stream completed gracefully (no crash): a bounded refusal narrative
        # closed by message_end, and NO parked card / no confirmation_request.
        assert response.status_code == 200, response.text
        assert "not admitted" in response.text
        assert "message_end" in response.text
        assert "confirmation_request" not in response.text
        assert CONFIRMATION_REGISTRY.peek_parked(session_id) is None


# ---------------------------------------------------------------------------
# R-4 (verify only, no new production code): the ONE-turn conversational
# composition audits the correct agent_role across its whole diagnose→propose
# span. SPEC-077's TestDiagnoseActBridgeAttribution proved the two halves when
# driven as separate triggers; these prove the composed entry reconstructs the
# same trail in a single human-requested turn — through the delivered SPEC-075
# emitter seam, with no new event_type and nothing dispatched.
# ---------------------------------------------------------------------------
class _AttrConvCall:
    def __init__(self, session_id, event, turn, pending, bearer_token, user_name):
        self.session_id = session_id
        self.event = event
        self.turn = turn
        self.pending = pending
        self.bearer_token = bearer_token
        self.user_name = user_name


class ConversationalAttributionFakeKernel:
    """Drives the *real* SPEC-075 attribution seams inside every conversational
    turn **and** parks the single executor staging proposal.

    Like the real kernel it threads ``current_agent_role_value()`` into
    ``audit_emitter.build_audit_event`` (runtime_kernel:2769) and the persisted
    ``EvidenceTurn`` (runtime_kernel:1006); on the one ``read_only=False``
    executor turn it also registers a ``PendingConfirmation`` labelled
    ``staged_by_role`` from the bound role (runtime_kernel:1899) and never
    dispatches. R-4: attribution flows *automatically* off the delivered seams —
    no schema change, no new ``event_type``, no ``agent_role`` on any wire field.
    """

    def __init__(self, settings):
        self.settings = settings
        self.calls: list[_AttrConvCall] = []
        self.dispatches: list = []

    async def reply_text(
        self,
        *,
        message,
        session_id,
        user_name,
        bearer_token=None,
        response_schema=None,
        model_id=None,
        read_only=False,
        routing_allowed=False,
        structured_redactor=None,
        preserve_raw=False,
    ):
        role_value = current_agent_role_value()
        request_id = f"req::{session_id}"
        # An EXISTING event_type — no new type is minted for the conversational
        # bridge (the enum stays closed; the gateway reuses ``chat_completed``).
        event = build_audit_event(
            "execution_requested",
            request_id,
            "success",
            session_id=session_id,
            username=user_name,
            agent_role=role_value,
        )
        turn = EvidenceTurn(
            turn_index=len(self.calls),
            request_id=request_id,
            agent_role=role_value,
            frames=[{"observed": message}],
        )
        pending = None
        if not read_only:
            pending = PendingConfirmation(
                confirm_id=f"cf::{session_id}",
                session_id=session_id,
                user_id=user_name,
                reply_id="r1",
            )
            pending.staged_by_role = role_value
        self.calls.append(
            _AttrConvCall(
                session_id, event, turn, pending, bearer_token, user_name
            )
        )
        verb = "parked" if pending is not None else "observed"
        return BlockingReply(f"{verb}::{session_id}")

    async def dispatch(self, pending):  # pragma: no cover - staging never calls it
        self.dispatches.append(pending)


class TestConversationalAttribution:
    def test_conversational_span_emits_role_attributed_audit_events(self):
        profile = get_profile("k8s-pod-degradation")  # 4 read steps + a shape
        kernel = ConversationalAttributionFakeKernel(_settings())
        _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="pod checkout-7d9 is crash-looping",
                session_id="ses-attr",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        roles = [c.event["agent_role"] for c in kernel.calls]
        # 4 diagnostician member reads + 1 orchestrator synthesis + 1 executor
        # staging proposal — the whole conversational bridge in ONE turn.
        assert len(kernel.calls) == 6
        assert roles.count("diagnostician") == 4
        assert roles.count("orchestrator") == 1
        assert roles.count("executor") == 1
        # Each turn's persisted evidence turn carries the same role as its audit
        # event (the two SPEC-075/SPEC-025 seams agree off the one bound role).
        for call in kernel.calls:
            assert call.turn.model_dump()["agent_role"] == call.event["agent_role"]
        # The executor proposal is the final turn, on the derived staging session.
        final = kernel.calls[-1]
        assert final.event["agent_role"] == "executor"
        assert final.session_id == "ses-attr"

    def test_staged_proposal_parks_with_executor_provenance_and_never_dispatches(
        self,
    ):
        profile = get_profile("k8s-pod-degradation")
        kernel = ConversationalAttributionFakeKernel(_settings())
        _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="g",
                session_id="ses-attr2",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        # Only the executor turn parks; the card carries the SPEC-073 R-4
        # staged_by_role provenance and nothing dispatches (R-2: the team proposes,
        # a distinct human disposes through the existing signed worker).
        parked = [c for c in kernel.calls if c.pending is not None]
        assert len(parked) == 1
        assert parked[0].pending.staged_by_role == "executor"
        assert parked[0].event["agent_role"] == "executor"
        assert kernel.dispatches == []
        # The read-only fan-out (diagnostician members + orchestrator synthesis)
        # never parks a mutating call.
        assert all(
            c.pending is None
            for c in kernel.calls
            if c.event["agent_role"] != "executor"
        )

    def test_conversational_attribution_one_human_one_token_no_new_event_type(self):
        profile = get_profile("post-deploy-verify")  # 3 steps + a shape
        kernel = ConversationalAttributionFakeKernel(_settings())
        _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="verify then roll back the bad deploy",
                session_id="ses-attr3",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        assert kernel.calls
        # Attributable to the same human + the one delegated token across every
        # hop (R-4): no member mints a second identity edge or a second token.
        assert all(c.user_name == "alice" for c in kernel.calls)
        assert all(c.bearer_token == "the-one-token" for c in kernel.calls)
        # No unscoped (None) agent_role leaks on the live conversational path: the
        # dimension is present and populated on every turn of the run.
        assert all("agent_role" in c.event for c in kernel.calls)
        assert all(c.event["agent_role"] is not None for c in kernel.calls)
        # No new event_type is minted for the conversational bridge: the closed
        # enum is reused verbatim (here the existing execution_requested seam).
        assert {c.event["event_type"] for c in kernel.calls} == {
            "execution_requested"
        }
        # The role is process-local and restored once the composition unwinds.
        assert current_agent_role_value() is None


# ---------------------------------------------------------------------------
# SPEC-081 Stage 3c: the knob-gated wiring of compose → synthesize →
# plan-registry → step-1 park into run_conversational_remediation. With the
# free-form knob OFF (the base-overlay default) the turn stays byte-identical to
# the delivered SPEC-078 R1 single-proposal path; with it ON a read-only planning
# turn composes free-form candidates that supersede the single declared step,
# register an in-flight plan (R-2), and thread Step-1-of-N to the park (R-4).
# ---------------------------------------------------------------------------
class _PlanConvCall:
    def __init__(
        self,
        role,
        session_id,
        read_only,
        message,
        bearer_token,
        pending,
        plan_step,
        response_schema,
    ):
        self.role = role
        self.session_id = session_id
        self.read_only = read_only
        self.message = message
        self.bearer_token = bearer_token
        self.pending = pending
        self.plan_step = plan_step
        self.response_schema = response_schema


class _PlanReviewKernel:
    def build_plan_review_frame(self, session_id, user_name, *, plan, goal):
        return ConfirmationCoordinator(self).build_plan_review_frame(
            session_id, user_name, plan=plan, goal=goal
        )


def _continue_plan_review(kernel, session_id):
    active = PLAN_REGISTRY.get(session_id)
    review_id = active.review_confirm_id
    CONFIRMATION_REGISTRY.claim(session_id, review_id, kernel.settings.hitl_confirm_timeout)
    return _run(stage_reviewed_plan(
        kernel, session_id=session_id, review_confirm_id=review_id,
        user_name="alice", bearer_token="tok",
    ))


class PlanningFakeKernel(_PlanReviewKernel):
    """Conversational kernel + a read-only planning turn that emits structured
    free-form candidates (SPEC-081 R-1), capturing the plan-step context bound at
    the step-1 park (R-4). The planning turn is identified by the
    ``PLAN_PROPOSAL_SCHEMA`` response schema and never parks (read-only).
    """

    def __init__(self, settings, plan_steps=None):
        self.settings = settings
        self.calls: list[_PlanConvCall] = []
        self.dispatches: list = []
        self._plan_steps = list(plan_steps or [])

    async def reply_text(
        self,
        *,
        message,
        session_id,
        user_name,
        bearer_token=None,
        response_schema=None,
        model_id=None,
        read_only=False,
        routing_allowed=False,
        structured_redactor=None,
        preserve_raw=False,
    ):
        role = current_agent_role_value()
        if session_id.endswith("::orch::planning"):
            self.calls.append(
                _PlanConvCall(
                    role, session_id, read_only, message, bearer_token, None,
                    current_plan_step(), response_schema,
                )
            )
            return BlockingReply("planning", {"steps": list(self._plan_steps)})
        pending = None
        if not read_only:
            pending = PendingConfirmation(
                confirm_id=f"cf::{session_id}",
                session_id=session_id,
                user_id=user_name,
                reply_id="r1",
            )
            pending.staged_by_role = role
        self.calls.append(
            _PlanConvCall(
                role, session_id, read_only, message, bearer_token, pending,
                current_plan_step(), response_schema,
            )
        )
        verb = "parked" if pending is not None else "observed"
        frame = {"type": "confirmation_request", "confirm_id": pending.confirm_id} if pending else None
        return BlockingReply(f"{verb}::{session_id}", confirmation_request=frame)

    async def dispatch(self, pending):  # pragma: no cover - staging never calls it
        self.dispatches.append(pending)

    @property
    def planning_calls(self):
        return [c for c in self.calls if c.session_id.endswith("::orch::planning")]

    @property
    def staging_calls(self):
        return [c for c in self.calls if c.pending is not None]


_DISCOVERED = [
    {"name": "k8s.restart_deploy", "risk_level": "write", "parameters_schema": {
        "type": "object", "properties": {"namespace": {"type": "string"},
            "deployment": {"type": "string"}}, "required": ["deployment"],
    }},
    {"name": "k8s.delete_pod", "risk_level": "write", "parameters_schema": {
        "type": "object", "properties": {"namespace": {"type": "string"},
            "name": {"type": "string"}}, "required": ["name"],
    }},
    {"name": "k8s.get_pod", "risk_level": "read"},
]

_CANDIDATES = [
    {
        "tool_name": "k8s.restart_deploy",
        "arguments": {"namespace": "prod", "deployment": "checkout"},
        "intent": "restart the checkout deployment",
        "expected_postcondition": "checkout pods are Running and Ready",
    },
    {
        "tool_name": "k8s.delete_pod",
        "arguments": {"namespace": "prod", "name": "checkout-7d9"},
        "intent": "delete the crash-looping pod",
        "expected_postcondition": "a fresh checkout pod reaches Ready",
    },
]


async def _fake_discover(gateway_url, bearer_token=None):
    return list(_DISCOVERED)


@pytest.fixture(autouse=True)
def _strict_discovery_double(monkeypatch):
    from agent_service.tools import gateway_tools
    legacy = gateway_tools.discover_tools

    async def strict(url, bearer_token=None):
        # Preserve per-test discovery drift/failure overrides; no live transport.
        if gateway_tools.discover_tools is legacy:
            return await _fake_discover(url, bearer_token)
        return await gateway_tools.discover_tools(url, bearer_token)

    monkeypatch.setattr(gateway_tools, "discover_composition_tools", strict)


class TestConversationalPlanWiring:
    @pytest.fixture(autouse=True)
    def _isolate_plan_registry(self):
        yield
        PLAN_REGISTRY._by_session.clear()
        CONFIRMATION_REGISTRY._by_session.clear()

    def test_knob_off_stays_byte_identical_single_step(self, monkeypatch):
        # Default overlay (knob OFF): admitted-tool discovery must not even run,
        # no planning turn, a tier-3 single declared step, nothing registered, no
        # plan context on the park, and the byte-identical R1 staging prompt.
        async def _no_discover(gateway_url, bearer_token=None):
            raise AssertionError(
                "admitted-tool discovery must not run with the knob off"
            )

        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _no_discover
        )
        profile = get_profile("k8s-pod-degradation")
        kernel = PlanningFakeKernel(_settings(), plan_steps=_CANDIDATES)
        result = _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="pod is crash-looping",
                session_id="ses-3c-off",
                user_name="alice",
                bearer_token="tok",
            )
        )
        assert kernel.planning_calls == []
        assert len(kernel.staging_calls) == 1
        assert kernel.staging_calls[0].plan_step is None
        assert result.plan is not None
        assert result.plan.source == DECLARED_STEP_SOURCE
        assert result.plan.step_count == 1
        assert PLAN_REGISTRY.get("ses-3c-off") is None
        assert "ORDERED remediation plan" not in kernel.staging_calls[0].message
        assert kernel.dispatches == []

    def test_knob_on_composes_registers_and_parks_step_one(self, monkeypatch):
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        profile = get_profile("k8s-pod-degradation")
        kernel = PlanningFakeKernel(
            _settings(remediation_plan_freeform_enabled=True),
            plan_steps=_CANDIDATES,
        )
        result = _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="pod is crash-looping",
                session_id="ses-3c-on",
                user_name="alice",
                bearer_token="tok",
            )
        )
        # One read-only planning turn on the derived sub-session, bound executor.
        assert len(kernel.planning_calls) == 1
        planning = kernel.planning_calls[0]
        assert planning.read_only is True
        assert planning.session_id == "ses-3c-on::orch::planning"
        assert planning.role == AgentRole.EXECUTOR.value
        # The free-form plan supersedes the single declared step.
        assert result.plan.source == FREEFORM_STEP_SOURCE
        assert result.plan.step_count == 2
        assert result.clarification_request["type"] == "clarification_request"
        assert kernel.staging_calls == []
        assert PLAN_REGISTRY.get("ses-3c-on").parked_step_index == 0
        result = _continue_plan_review(kernel, "ses-3c-on")
        # R-2: the multi-step plan registered its in-flight state, step 1 parked.
        active = PLAN_REGISTRY.get("ses-3c-on")
        assert active is not None
        assert active.plan.plan_id == result.plan.plan_id
        assert active.parked_step_index == 1
        # R-4: the step-1 park carries the Step-1-of-N context.
        assert len(kernel.staging_calls) == 1
        staging = kernel.staging_calls[0]
        assert staging.plan_step == PlanStepContext(
            plan_id=result.plan.plan_id,
            step_index=1,
            step_count=2,
            plan_summary=result.plan.summary,
        )
        # The staging prompt names the composed step-1 tool, so the parked card
        # matches the registered plan's step 1.
        assert "k8s.restart_deploy" in staging.message
        assert "step 1 of an ORDERED remediation plan" in staging.message
        assert kernel.dispatches == []
        # The plan-step scope is restored once the turn unwinds.
        assert current_plan_step() is None

    def test_knob_on_with_no_candidates_ends_without_fallback(self, monkeypatch):
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        profile = get_profile("k8s-pod-degradation")
        kernel = PlanningFakeKernel(
            _settings(remediation_plan_freeform_enabled=True), plan_steps=[]
        )
        result = _run(
            run_conversational_remediation(
                kernel,
                profile=profile,
                goal="pod is crash-looping",
                session_id="ses-3c-empty",
                user_name="alice",
                bearer_token="tok",
            )
        )
        assert len(kernel.planning_calls) == 1
        assert result.plan is None
        assert "no_proposal" in result.narrative
        assert PLAN_REGISTRY.get("ses-3c-empty") is None
        assert kernel.staging_calls == []

    def test_non_admitted_candidate_fails_closed_with_zero_parks(self, monkeypatch):
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        profile = get_profile("k8s-pod-degradation")
        rogue = [dict(_CANDIDATES[0], tool_name="k8s.exec_shell")]
        kernel = PlanningFakeKernel(
            _settings(remediation_plan_freeform_enabled=True), plan_steps=rogue
        )
        with pytest.raises(FreeFormStepRejected):
            _run(
                run_conversational_remediation(
                    kernel,
                    profile=profile,
                    goal="pod is crash-looping",
                    session_id="ses-3c-rogue",
                    user_name="alice",
                    bearer_token="tok",
                )
            )
        # Fail closed: the read-only planning turn ran, but NOTHING parked, nothing
        # dispatched, and no plan registered — never a silent declared fallback.
        assert len(kernel.planning_calls) == 1
        assert kernel.staging_calls == []
        assert kernel.dispatches == []
        assert PLAN_REGISTRY.get("ses-3c-rogue") is None

    def test_later_turn_after_abort_registers_a_fresh_plan_id(self, monkeypatch):
        # R-6: every abort (deny / TTL expiry / session delete) converges on
        # PLAN_REGISTRY.clear, leaving no cursor. A later remediation turn on the
        # SAME session must then compose and register a brand-new plan id rather
        # than resume the aborted plan. (The deny-faithful clear itself is
        # asserted in TestChainNextPlanStep; the expiry/delete hooks are asserted
        # against the real kernel/route in their own modules.)
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        profile = get_profile("k8s-pod-degradation")
        settings = _settings(remediation_plan_freeform_enabled=True)
        first = PlanningFakeKernel(settings, plan_steps=_CANDIDATES)
        r1 = _run(
            run_conversational_remediation(
                first, profile=profile, goal="pod is crash-looping",
                session_id="ses-fresh", user_name="alice", bearer_token="tok",
            )
        )
        aborted_plan_id = r1.plan.plan_id
        assert PLAN_REGISTRY.get("ses-fresh").plan.plan_id == aborted_plan_id

        # Operator aborts → the cursor is dropped.
        PLAN_REGISTRY.clear("ses-fresh")
        CONFIRMATION_REGISTRY.resolve("ses-fresh", r1.clarification_request["clarification_id"])
        assert PLAN_REGISTRY.get("ses-fresh") is None

        # A later turn re-plans from scratch under a DIFFERENT plan id.
        second = PlanningFakeKernel(settings, plan_steps=_CANDIDATES)
        r2 = _run(
            run_conversational_remediation(
                second, profile=profile, goal="pod is crash-looping",
                session_id="ses-fresh", user_name="alice", bearer_token="tok",
            )
        )
        active = PLAN_REGISTRY.get("ses-fresh")
        assert active is not None
        assert active.plan.plan_id == r2.plan.plan_id
        assert r2.plan.plan_id != aborted_plan_id
        assert active.parked_step_index == 0
        assert second.staging_calls == []
        assert r2.clarification_request is not None


class TestPlanReviewLifecycle:
    @pytest.fixture(autouse=True)
    def _isolate(self):
        yield
        PLAN_REGISTRY._by_session.clear()
        CONFIRMATION_REGISTRY._by_session.clear()

    def _start(self, monkeypatch, *, steps=None, published=False):
        client = _client()
        session = _new_session(client)
        kernel = get_runtime_kernel()
        monkeypatch.setattr(kernel, "settings", replace(kernel.settings, remediation_plan_freeform_enabled=True,
                                                       tool_gateway_url="http://gw:8080"))
        fake = ChainingFakeKernel(kernel.settings, plan_steps=_CANDIDATES if steps is None else steps)
        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", _fake_discover)
        from agent_service.services.orchestration import TEMPLATE_MATCH_SCHEMA
        if published:
            from unittest.mock import AsyncMock
            monkeypatch.setattr(kernel, "settings", replace(kernel.settings,
                skills_service_url="http://skills.test", skills_client_secret="fixture",
                remediation_plan_freeform_enabled=False))
            monkeypatch.setattr("agent_service.services.skills_client.find_remediation_templates",
                AsyncMock(return_value=[{"skill_id": "team/recovery", "kind": "knowledge", "remediation_plan": {
                    "profile": "k8s-pod-degradation", "steps": _CANDIDATES,
                }}]))

        async def reply_text(**kwargs):
            if kwargs.get("response_schema") is TEMPLATE_MATCH_SCHEMA:
                assert kwargs["read_only"] is True
                return BlockingReply("template", {"applicable": True})
            reply = await fake.reply_text(**kwargs)
            if reply.confirmation_request:
                assert not CONFIRMATION_REGISTRY.has_pending(session)
                CONFIRMATION_REGISTRY._by_session[session] = fake.staging_calls[-1].pending
            return reply

        monkeypatch.setattr(kernel, "reply_text", reply_text)
        results = []

        async def capture_composition(kernel, **kwargs):
            result = await run_conversational_remediation(kernel, **kwargs)
            results.append(result)
            return result

        monkeypatch.setattr("agent_service.api.v2.routes.run_conversational_remediation", capture_composition)
        response = client.get(
            "/api/v2/chat/stream",
            params={"session_id": session, "message": "fix checkout", "remediation_intent": "true",
                    "remediation_profile": "k8s-pod-degradation"},
            headers={"X-User-ID": "alice", "Authorization": "Bearer initial-token"},
        )
        assert response.status_code == 200, response.text
        assert self._frames(response)[-1]["type"] == "clarification_request"
        return client, session, kernel, fake, results[0]

    def _answer(self, client, session, frame, *, selected=None, other=None, user="alice"):
        answer = {"question": frame["questions"][0]["question"], "selected": selected or []}
        if other is not None:
            answer["other"] = other
        return client.post(
            f"/api/v2/sessions/{session}/clarification/answer",
            json={"clarification_id": frame["clarification_id"], "answers": [answer]},
            headers={"X-User-ID": user, "Authorization": "Bearer current-token"},
        )

    def _frames(self, response):
        return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]

    @pytest.mark.parametrize("published", [False, True])
    def test_review_is_terminal_and_continue_only_stages_step_one(self, monkeypatch, published):
        client, session, kernel, fake, result = self._start(monkeypatch, published=published)
        assert result.plan.source == ("template" if published else "freeform")
        review = result.clarification_request
        pending = CONFIRMATION_REGISTRY.peek_parked(session)
        assert pending.park_kind == "clarification"
        assert pending.tool_calls == []
        assert pending.reply_id == ""
        assert fake.staging_calls == []
        assert PLAN_REGISTRY.get(session).parked_step_index == 0
        assert all(step["tool_name"] in review["questions"][0]["context"] for step in _CANDIDATES)
        from agent_service.api.v2.routes import _project_remediation_result

        async def project():
            return [frame async for frame in _project_remediation_result(kernel, result, "req", session, None)]

        stream = "".join(_run(project()))
        import jsonschema
        from test_contract_adapter import load_schema
        review_event = json.loads(stream.split("data: ")[-1])
        jsonschema.validate(review_event, load_schema("agent-stream-event.schema.json"))
        assert '"type":"clarification_request"' in stream
        assert '"type":"message_end"' not in stream
        metadata = client.get("/api/v2/chat/pending-confirmation", params={"session_id": session},
                              headers={"X-User-ID": "alice"}).json()
        assert metadata["action"] == "remediate:stage"
        response = self._answer(client, session, review, selected=["Continue"])
        assert response.status_code == 200, response.text
        frames = self._frames(response)
        assert frames[0]["type"] == "clarification_result"
        assert frames[-1]["type"] == "confirmation_request"
        assert all(f["type"] != "message_end" for f in frames)
        assert len(fake.staging_calls) == 1
        assert fake.staging_calls[0].bearer_token == "current-token"
        assert fake.staging_calls[0].role == "executor"
        active = PLAN_REGISTRY.get(session)
        assert active.plan.plan_id == result.plan.plan_id
        assert active.parked_step_index == 1
        assert active.parked_confirm_id != review["clarification_id"]
        assert fake.dispatches == []
        duplicate = self._answer(client, session, review, selected=["Continue"])
        assert duplicate.status_code in (404, 409)
        assert len(fake.staging_calls) == 1

    def test_abort_clears_both_slots_without_staging(self, monkeypatch):
        client, session, _, fake, result = self._start(monkeypatch)
        response = self._answer(client, session, result.clarification_request, selected=["Abort"])
        assert response.status_code == 200
        assert self._frames(response)[-1]["type"] == "message_end"
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert fake.staging_calls == fake.dispatches == []

    @pytest.mark.parametrize("revised_steps", [list(reversed(_CANDIDATES)), _CANDIDATES[:1]])
    def test_revision_and_reordering_require_fresh_review(self, monkeypatch, revised_steps):
        client, session, _, fake, result = self._start(monkeypatch)
        fake._plan_steps = revised_steps
        response = self._answer(client, session, result.clarification_request,
                                other="reorder the steps and keep only the necessary work")
        assert response.status_code == 200, response.text
        frame = self._frames(response)[-1]
        assert frame["type"] == "clarification_request"
        active = PLAN_REGISTRY.get(session)
        assert active.plan.plan_id != result.plan.plan_id
        assert active.parked_step_index == 0
        assert active.review_confirm_id != result.clarification_request["clarification_id"]
        assert [s.tool_name for s in active.plan.steps] == [s["tool_name"] for s in revised_steps]
        assert fake.staging_calls == fake.dispatches == []
        assert CONFIRMATION_REGISTRY.peek_parked(session).confirm_id == frame["clarification_id"]
        self._answer(client, session, frame, selected=["Continue"])
        assert len(fake.staging_calls) == 1
        assert revised_steps[0]["tool_name"] in fake.staging_calls[0].message

    def test_revision_refused_freeform_plan_projects_refusal(self, monkeypatch):
        # SPEC-081 R-1 (code-review follow-up): the revise/reorder branch
        # re-composes over run_conversational_remediation, which can refuse a
        # free-form plan. On the already-open review stream that refusal must
        # project the SAME bounded narrative as the other boundaries — never the
        # generic "Plan review could not continue" error — and fail closed with
        # zero staging and both slots cleared.
        client, session, _, fake, result = self._start(monkeypatch)

        async def rejected(kernel, **kwargs):
            raise FreeFormStepRejected("tool_not_admitted")

        monkeypatch.setattr(
            "agent_service.api.v2.routes.run_conversational_remediation", rejected
        )
        response = self._answer(client, session, result.clarification_request,
                                other="reorder the steps and keep only the necessary work")
        assert response.status_code == 200, response.text
        assert "not admitted" in response.text
        assert "message_end" in response.text
        assert "Plan review could not continue" not in response.text
        assert fake.staging_calls == fake.dispatches == []
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None

    @pytest.mark.parametrize("selected,other", [([], None), (["Continue"], "revise"), (["Continue", "Abort"], None)])
    def test_ambiguous_answer_does_not_consume_review(self, monkeypatch, selected, other):
        client, session, _, fake, result = self._start(monkeypatch)
        response = self._answer(client, session, result.clarification_request, selected=selected, other=other)
        assert response.status_code == 422
        assert not CONFIRMATION_REGISTRY.peek_parked(session).claimed
        assert PLAN_REGISTRY.get(session).review_confirm_id == result.clarification_request["clarification_id"]
        assert fake.staging_calls == []

    def test_non_owner_cannot_continue(self, monkeypatch):
        client, session, _, fake, result = self._start(monkeypatch)
        response = self._answer(client, session, result.clarification_request, selected=["Continue"], user="bob")
        assert response.status_code in (403, 404)
        assert not CONFIRMATION_REGISTRY.peek_parked(session).claimed
        assert fake.staging_calls == []

    def test_lost_cursor_does_not_resume_synthetic_sdk_reply(self, monkeypatch):
        client, session, _, fake, result = self._start(monkeypatch)
        PLAN_REGISTRY.clear(session)
        response = self._answer(client, session, result.clarification_request, selected=["Continue"])
        assert response.status_code == 409
        assert fake.staging_calls == []

    @pytest.mark.parametrize("failure", ["discovery", "flag", "axis"])
    def test_continue_rechecks_admission_and_fails_closed(self, monkeypatch, failure):
        client, session, kernel, fake, result = self._start(monkeypatch)
        if failure == "flag":
            monkeypatch.setattr(kernel, "settings", replace(kernel.settings, remediation_plan_freeform_enabled=False))
        elif failure == "discovery":
            async def no_tools(*args, **kwargs):
                return []
            monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", no_tools)
        else:
            def deny():
                from agent_service.services.orchestration import AgentRoleAxisDenial
                raise AgentRoleAxisDenial("executor")
            monkeypatch.setattr("agent_service.services.orchestration._enforce_staging_role_axis", deny)
        response = self._answer(client, session, result.clarification_request, selected=["Continue"])
        assert self._frames(response)[-1]["type"] == "error"
        assert fake.staging_calls == fake.dispatches == []
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None

    def test_ttl_expiry_clears_review_without_opening_sdk_turn(self, monkeypatch):
        client, session, kernel, fake, result = self._start(monkeypatch)
        pending = CONFIRMATION_REGISTRY.peek_parked(session)
        pending.created_at -= kernel.settings.hitl_confirm_timeout + 1

        async def forbidden(*args, **kwargs):
            pytest.fail("synthetic expiry must not open an SDK turn")

        monkeypatch.setattr(kernel, "ensure_agent", forbidden)
        response = self._answer(client, session, result.clarification_request, selected=["Continue"])
        assert response.status_code == 410
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert fake.staging_calls == []

    def test_review_cannot_advance_chain_or_stage_without_claim(self, monkeypatch):
        _, session, kernel, fake, result = self._start(monkeypatch)
        review_id = result.clarification_request["clarification_id"]
        outcome = _run(chain_next_plan_step(
            kernel, session_id=session, user_name="alice", bearer_token="tok",
            model_id=None, executed_confirm_id=review_id, decision="approve",
        ))
        assert outcome.kind == "none"
        with pytest.raises(ValueError, match="no longer active"):
            _run(stage_reviewed_plan(kernel, session_id=session, review_confirm_id=review_id,
                                     user_name="alice", bearer_token="tok"))
        assert fake.staging_calls == []

    def test_cancellation_during_continue_frees_claim_and_plan(self, monkeypatch):
        _, session, kernel, fake, result = self._start(monkeypatch)
        review_id = result.clarification_request["clarification_id"]
        CONFIRMATION_REGISTRY.claim(session, review_id, kernel.settings.hitl_confirm_timeout)

        async def exercise():
            entered = asyncio.Event()

            async def wait_discovery(*args, **kwargs):
                entered.set()
                await asyncio.Event().wait()

            monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", wait_discovery)
            task = asyncio.create_task(stage_reviewed_plan(
                kernel, session_id=session, review_confirm_id=review_id,
                user_name="alice", bearer_token="tok",
            ))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        _run(exercise())
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert fake.staging_calls == []

    def test_review_builder_masks_arguments_and_goal_literals(self):
        secret = "review-secret-example"
        plan = _two_step_plan()
        from dataclasses import replace
        step = replace(plan.steps[0], arguments={"password": secret}, intent=f"use {secret}")
        plan = replace(plan, steps=(step, plan.steps[1]))
        kernel = ChainingFakeKernel(_settings())
        frame = kernel.build_plan_review_frame("redaction", "alice", plan=plan, goal=f"password={secret}")
        assert secret not in json.dumps(frame)
        assert plan.steps[0].arguments["password"] == secret
        with pytest.raises(ValueError, match="parked card"):
            kernel.build_plan_review_frame("redaction", "alice", plan=plan, goal="fix")

    def test_disabled_hitl_never_stages_unreviewed_plan(self, monkeypatch):
        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", _fake_discover)
        kernel = ChainingFakeKernel(_settings(remediation_plan_freeform_enabled=True, hitl_confirm_timeout=0),
                                    plan_steps=_CANDIDATES)
        result = _run(run_conversational_remediation(
            kernel, profile=get_profile("k8s-pod-degradation"), goal="fix",
            session_id="no-hitl", user_name="alice", bearer_token="tok",
        ))
        assert result.clarification_request is None
        assert "unavailable" in result.narrative
        assert PLAN_REGISTRY.get("no-hitl") is None
        assert kernel.staging_calls == kernel.dispatches == []


class TestResolveAdmittedTools:
    """SPEC-081 R-1 Option 1: admitted_tools is the discovered mutating subset
    (risk_level != read), failing closed to an empty set when there is no gateway,
    nothing is discovered, or discovery fails."""

    def test_returns_only_mutating_tools(self, monkeypatch):
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        kernel = SimpleNamespace(
            settings=SimpleNamespace(tool_gateway_url="http://gw:8080")
        )
        admitted = _run(_resolve_admitted_tools(kernel, "tok"))
        assert admitted == frozenset({"k8s.restart_deploy", "k8s.delete_pod"})

    def test_empty_when_no_gateway_configured(self):
        # No discovery call is made at all when no gateway URL is configured.
        kernel = SimpleNamespace(settings=SimpleNamespace(tool_gateway_url=""))
        assert _run(_resolve_admitted_tools(kernel, "tok")) == frozenset()

    def test_empty_when_discovery_fails(self, monkeypatch):
        async def _boom(gateway_url, bearer_token=None):
            raise RuntimeError("gateway down")

        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", _boom)
        kernel = SimpleNamespace(
            settings=SimpleNamespace(tool_gateway_url="http://gw:8080")
        )
        assert _run(_resolve_admitted_tools(kernel, "tok")) == frozenset()

    def test_empty_when_nothing_discovered(self, monkeypatch):
        async def _none(gateway_url, bearer_token=None):
            return []

        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", _none)
        kernel = SimpleNamespace(
            settings=SimpleNamespace(tool_gateway_url="http://gw:8080")
        )
        assert _run(_resolve_admitted_tools(kernel, "tok")) == frozenset()


class ChainingFakeKernel(_PlanReviewKernel):
    """Fake kernel for the SPEC-081 R-2 just-in-time loop.

    Handles the read-only free-form planning turn (``PLAN_PROPOSAL_SCHEMA``, so
    the full compose → stage-step-1 → re-diagnose → stage-step-2 lifecycle can
    run off one kernel), the read-only post-condition check
    (``POSTCONDITION_SCHEMA``) with a configurable verdict, the re-diagnosis read
    turns (generic observed text), and each staging park. Every park gets a
    UNIQUE confirm_id and carries the bound plan-step context on its
    ``confirmation_request`` frame exactly as the real
    ``_build_confirmation_frame`` does (R-4), so the chain can correlate and
    advance the registry. Nothing ever dispatches.
    """

    def __init__(
        self,
        settings,
        *,
        postcondition_met=True,
        postcondition_evidence="observed healthy",
        postcondition_valid=True,
        plan_steps=None,
        probe_evidence="",
        probe_raises=False,
    ):
        self.settings = settings
        self.calls: list[_PlanConvCall] = []
        self.dispatches: list = []
        self._pc_met = postcondition_met
        self._pc_evidence = postcondition_evidence
        self._pc_valid = postcondition_valid
        self._park_seq = 0
        self.replan_frames: list[dict] = []
        self._plan_steps = list(plan_steps or [])
        # SPEC-082 R-1: canned evidence for the read-only postcondition-scoped
        # probe turn (or a raise, to prove the fail-safe fallback).
        self._probe_evidence = probe_evidence
        self._probe_raises = probe_raises

    def build_replan_clarification_frame(
        self,
        session_id,
        user_name,
        *,
        step_index,
        step_intent,
        expected_postcondition,
        observed_evidence,
        turn_index=0,
        run_id=None,
    ):
        """Mirror the real deterministic re-plan card builder (SPEC-081 R-2).

        Returns ``None`` when HITL bridging is off so the fail-closed clear path
        is exercised; otherwise builds the ``clarification_request`` frame with a
        UNIQUE clarification_id and records the divergence context for assertions.
        """
        if self.settings.hitl_confirm_timeout <= 0:
            return None
        self._park_seq += 1
        clarification_id = f"replan::{session_id}::{self._park_seq}"
        self.replan_frames.append(
            {
                "step_index": step_index,
                "step_intent": step_intent,
                "expected": expected_postcondition,
                "observed": observed_evidence,
            }
        )
        return {
            "type": "clarification_request",
            "clarification_id": clarification_id,
            "questions": [
                {
                    "question": (
                        f"Step {step_index} ({step_intent}) was approved and "
                        "executed, but a fresh diagnosis did NOT confirm its "
                        "expected post-condition. How do you want to proceed?"
                    ),
                    "header": "Re-plan",
                    "multi_select": False,
                    "context": (
                        f"Expected: {expected_postcondition}\n"
                        f"Observed: {observed_evidence}"
                    ),
                    "options": [
                        {"label": "Re-plan", "description": "Compose a new plan"},
                        {"label": "Stop", "description": "End here"},
                    ],
                }
            ],
        }

    async def reply_text(
        self,
        *,
        message,
        session_id,
        user_name,
        bearer_token=None,
        response_schema=None,
        model_id=None,
        read_only=False,
        routing_allowed=False,
        structured_redactor=None,
        preserve_raw=False,
    ):
        role = current_agent_role_value()
        if session_id.endswith("::orch::planning"):
            # The read-only free-form planning turn (SPEC-081 R-1): emits the
            # composed candidates and never parks. Bound executor at composition,
            # but the in-process staging axis fires only in stage_remediation, so
            # this turn does NOT count toward the per-step role-axis total (R-5).
            self.calls.append(
                _PlanConvCall(
                    role, session_id, read_only, message, bearer_token, None,
                    current_plan_step(), response_schema,
                )
            )
            return BlockingReply("planning", {"steps": list(self._plan_steps)})
        if response_schema is POSTCONDITION_SCHEMA:
            self.calls.append(
                _PlanConvCall(
                    role, session_id, read_only, message, bearer_token, None,
                    current_plan_step(), response_schema,
                )
            )
            structured = (
                {"met": self._pc_met, "evidence": self._pc_evidence}
                if self._pc_valid
                else None
            )
            return BlockingReply("postcheck", structured)
        if session_id.endswith("::orch::postcheck::probe"):
            # SPEC-082 R-1: the read-only postcondition-scoped probe turn. It is a
            # diagnostician read (no schema, read_only) that would otherwise be
            # indistinguishable from a diagnosis member, so key it off the derived
            # probe sub-session and record it distinctly.
            self.calls.append(
                _PlanConvCall(
                    role, session_id, read_only, message, bearer_token, None,
                    current_plan_step(), response_schema,
                )
            )
            if self._probe_raises:
                raise RuntimeError("probe turn failed")
            return BlockingReply(self._probe_evidence)
        pending = None
        frame = None
        if not read_only:
            self._park_seq += 1
            confirm_id = f"cf::{session_id}::{self._park_seq}"
            pending = PendingConfirmation(
                confirm_id=confirm_id,
                session_id=session_id,
                user_id=user_name,
                reply_id="r1",
            )
            pending.staged_by_role = role
            ps = current_plan_step()
            frame = {
                "type": "confirmation_request",
                "confirm_id": confirm_id,
                "message": "Approve this step?",
            }
            if ps is not None:
                frame.update(
                    {
                        "plan_id": ps.plan_id,
                        "step_index": ps.step_index,
                        "step_count": ps.step_count,
                        "plan_summary": ps.plan_summary,
                    }
                )
        self.calls.append(
            _PlanConvCall(
                role, session_id, read_only, message, bearer_token, pending,
                current_plan_step(), response_schema,
            )
        )
        verb = "parked" if pending is not None else "observed"
        return BlockingReply(f"{verb}::{session_id}", confirmation_request=frame)

    async def dispatch(self, pending):  # pragma: no cover - staging never dispatches
        self.dispatches.append(pending)

    @property
    def postcheck_calls(self):
        return [c for c in self.calls if c.response_schema is POSTCONDITION_SCHEMA]

    @property
    def probe_calls(self):
        return [
            c for c in self.calls
            if c.session_id.endswith("::orch::postcheck::probe")
        ]

    @property
    def staging_calls(self):
        return [c for c in self.calls if c.pending is not None]


def _two_step_plan(plan_id="plan-chain") -> RemediationPlan:
    """A two-step free-form plan mirroring the composed _CANDIDATES."""
    step1 = RemediationStep(
        step_index=1,
        intent="restart the checkout deployment",
        expected_postcondition="checkout pods are Running and Ready",
        source=FREEFORM_STEP_SOURCE,
        tool_name="k8s.restart_deploy",
        arguments={"namespace": "prod", "deployment": "checkout"},
    )
    step2 = RemediationStep(
        step_index=2,
        intent="delete the crash-looping pod",
        expected_postcondition="a fresh checkout pod reaches Ready",
        source=FREEFORM_STEP_SOURCE,
        tool_name="k8s.delete_pod",
        arguments={"namespace": "prod", "name": "checkout-7d9"},
    )
    return RemediationPlan(
        plan_id=plan_id,
        summary="restart the deployment then delete the bad pod",
        steps=(step1, step2),
        source=FREEFORM_STEP_SOURCE,
    )


class TestStageSplitting:
    @pytest.fixture(autouse=True)
    def _isolate(self, monkeypatch):
        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", _fake_discover)
        yield
        PLAN_REGISTRY._by_session.clear()
        CONFIRMATION_REGISTRY._by_session.clear()

    def _start(self, cap=3, steps=None):
        candidates = steps if steps is not None else [
            dict(_CANDIDATES[0], intent=f"repair component {i}",
                 arguments={"namespace": "prod", "deployment": f"component-{i}"})
            for i in range(1, 6)
        ]
        kernel = ChainingFakeKernel(
            _settings(remediation_plan_freeform_enabled=True, remediation_plan_max_steps=cap),
            plan_steps=candidates,
        )
        result = _run(run_conversational_remediation(
            kernel, profile=get_profile("k8s-pod-degradation"), goal="repair components",
            session_id="ses-split", user_name="alice", bearer_token="tok",
        ))
        return kernel, result

    @pytest.mark.parametrize("cap", [1, 3, 4])
    def test_boundary_forces_new_review_with_cumulative_context(self, cap):
        kernel, result = self._start(cap)
        plan = result.plan
        assert plan.step_count == cap
        assert len(plan.remainder) == 5 - cap
        context = result.clarification_request["questions"][0]["context"]
        assert "Cumulative executed-step summary:\nNone." in context
        assert "Unexecuted remainder" in context
        assert "repair component 5" in context
        assert kernel.staging_calls == kernel.dispatches == []
        _continue_plan_review(kernel, "ses-split")
        assert len(kernel.staging_calls) == 1
        assert kernel.staging_calls[0].plan_step.step_count == cap
        kernel._plan_steps = kernel._plan_steps[cap:]
        for index in range(1, cap + 1):
            active = PLAN_REGISTRY.get("ses-split")
            assert active.parked_step_index == index
            outcome = _run(chain_next_plan_step(
                kernel, session_id="ses-split", user_name="alice", bearer_token="tok",
                model_id=None, executed_confirm_id=active.parked_confirm_id, decision="approve",
            ))
            assert len(kernel.staging_calls) == min(index + 1, cap)
        assert outcome.kind == "replan"
        assert outcome.frame["type"] == "clarification_request"
        active = PLAN_REGISTRY.get("ses-split")
        assert active.plan.plan_id != plan.plan_id
        assert active.plan.stage == 2
        assert active.parked_step_index == 0
        assert len(active.plan.executed_summary) == cap
        context = outcome.frame["questions"][0]["context"]
        assert "Cumulative executed-step summary" in context
        assert f"Stage 1, step {cap} ({plan.plan_id})" in context
        planning = [c for c in kernel.calls if c.session_id.endswith("::orch::planning")][-1]
        assert "Cumulative executed steps (do not repeat)" in planning.message
        assert "Unexecuted remainder (re-evaluate, do not replay)" in planning.message
        assert len(kernel.postcheck_calls) == cap
        assert kernel.dispatches == []

    def test_audit_reconstructs_ordered_staging_and_diagnosis(self, monkeypatch):
        from agent_service.services.audit_emitter import build_audit_event
        from agent_service.services.plan_context import current_plan_step
        import jsonschema
        from test_contract_adapter import load_schema

        events = []
        monkeypatch.setattr("agent_service.services.audit_emitter.emit_audit_event",
                            lambda settings, event: events.append(event))
        kernel, result = self._start()
        _continue_plan_review(kernel, "ses-split")
        first_id = PLAN_REGISTRY.get("ses-split").parked_confirm_id
        _run(chain_next_plan_step(
            kernel, session_id="ses-split", user_name="alice", bearer_token="tok",
            model_id=None, executed_confirm_id=first_id, decision="approve",
        ))
        staged = sorted((e for e in events if e["details"].get("phase") == "staging"),
                        key=lambda e: e["details"]["step_index"])
        assert [e["details"]["step_index"] for e in staged] == [1, 2]
        assert len({e["details"]["confirm_id"] for e in staged}) == 2
        plan_events = [e for e in events if e["details"].get("phase") != "remediation_composition"]
        assert all(e["details"]["plan_id"] == result.plan.plan_id for e in plan_events)
        assert all(e["details"]["stage"] == 1 for e in plan_events)
        fanout = [e for e in events if e["event_type"] == "chat_completed"
                  and e["details"].get("phase") == "post_execution_diagnosis"]
        assert fanout and all(e["agent_role"] == "diagnostician" for e in fanout)
        assert all(e["details"]["confirm_id"] == first_id for e in fanout)
        assert all(e["agent_role"] == "executor" for e in staged)
        # SPEC-082 R-4: the post-execution verdict is audited once for step k,
        # carrying met/evidence and whether the targeted probe contributed
        # (False here: the probe flag is off, so the generic verdict stands).
        verif = [e for e in events
                 if e["details"].get("phase") == "post_execution_verification"]
        assert len(verif) == 1
        assert verif[0]["event_type"] == "chat_completed"
        assert verif[0]["outcome"] == "success"
        assert verif[0]["details"]["step_index"] == 1
        assert verif[0]["details"]["met"] is True
        assert verif[0]["details"]["probe_contributed"] is False
        for event in events:
            jsonschema.validate(event, load_schema("audit-event.schema.json"))
        assert current_plan_step() is None
        assert "plan_id" not in build_audit_event("chat_started", "r", "success")["details"]

    def test_invalid_remainder_is_rejected_before_first_review(self):
        steps = [_CANDIDATES[0]] * 6 + [dict(_CANDIDATES[1], tool_name="k8s.exec_shell")]
        with pytest.raises(FreeFormStepRejected):
            self._start(steps=steps)
        assert PLAN_REGISTRY.get("ses-split") is None
        assert CONFIRMATION_REGISTRY.peek_parked("ses-split") is None

    def test_boundary_abort_stages_nothing_more(self, monkeypatch):
        lifecycle = TestPlanReviewLifecycle()
        client, session, kernel, fake, result = lifecycle._start(
            monkeypatch, steps=[_CANDIDATES[0]] * 5,
        )
        lifecycle._answer(client, session, result.clarification_request, selected=["Continue"])
        for _ in range(3):
            active = PLAN_REGISTRY.get(session)
            confirm_id = active.parked_confirm_id
            CONFIRMATION_REGISTRY.resolve(session, confirm_id)
            outcome = _run(chain_next_plan_step(
                kernel, session_id=session, user_name="alice", bearer_token="tok",
                model_id=None, executed_confirm_id=confirm_id, decision="approve",
            ))
        assert outcome.kind == "replan"
        assert len(fake.staging_calls) == 3
        response = lifecycle._answer(client, session, outcome.frame, selected=["Abort"])
        assert response.status_code == 200
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert len(fake.staging_calls) == 3
        assert fake.dispatches == []


class TestVerifyStepPostcondition:
    """SPEC-081 R-2: the read-only structured turn that judges step k's effect."""

    def test_confirmed_postcondition_returns_met(self):
        kernel = ChainingFakeKernel(
            _settings(), postcondition_met=True, postcondition_evidence="pods Ready"
        )
        step = _two_step_plan().steps[0]
        check = _run(
            verify_step_postcondition(
                kernel, diagnosis="all healthy", step=step,
                session_id="ses-pc", user_name="alice", bearer_token="tok",
            )
        )
        assert check.met is True
        assert check.evidence == "pods Ready"
        # ONE read-only orchestrator turn on the derived postcheck sub-session.
        assert len(kernel.postcheck_calls) == 1
        call = kernel.postcheck_calls[0]
        assert call.read_only is True
        assert call.session_id == "ses-pc::orch::postcheck"
        assert call.role == AgentRole.ORCHESTRATOR.value

    def test_unconfirmed_postcondition_returns_not_met(self):
        kernel = ChainingFakeKernel(
            _settings(), postcondition_met=False,
            postcondition_evidence="pod still CrashLoopBackOff",
        )
        step = _two_step_plan().steps[0]
        check = _run(
            verify_step_postcondition(
                kernel, diagnosis="still failing", step=step,
                session_id="ses-pc", user_name="alice", bearer_token="tok",
            )
        )
        assert check.met is False
        assert "CrashLoopBackOff" in check.evidence

    def test_missing_verdict_fails_closed(self):
        # A turn that produces no structured verdict fails closed to met=False,
        # so step k+1 never stages on an unconfirmed post-condition.
        kernel = ChainingFakeKernel(_settings(), postcondition_valid=False)
        step = _two_step_plan().steps[0]
        check = _run(
            verify_step_postcondition(
                kernel, diagnosis="ambiguous", step=step,
                session_id="ses-pc", user_name="alice", bearer_token="tok",
            )
        )
        assert check.met is False


class TestObserveStepPostcondition:
    """SPEC-082 R-1: the bounded read-only postcondition-scoped probe."""

    def test_probe_reads_only_as_diagnostician_on_derived_session(self, caplog):
        kernel = ChainingFakeKernel(
            _settings(), probe_evidence="checkout-7d9 replaced; new pod Running/Ready"
        )
        step = _two_step_plan().steps[0]
        with caplog.at_level("INFO", logger="agent_service.services.orchestration"):
            evidence = _run(
                observe_step_postcondition(
                    kernel, goal="fix checkout", step=step,
                    session_id="ses-pc", user_name="alice", bearer_token="tok",
                )
            )
        assert evidence == "checkout-7d9 replaced; new pod Running/Ready"
        # Exactly ONE read-only diagnostician turn on the derived probe sub-session.
        assert len(kernel.probe_calls) == 1
        call = kernel.probe_calls[0]
        assert call.read_only is True
        assert call.role == AgentRole.DIAGNOSTICIAN.value
        assert call.session_id == "ses-pc::orch::postcheck::probe"
        # The probe prompt targets the declared post-condition; nothing dispatches.
        assert "checkout pods are Running and Ready" in call.message
        assert kernel.dispatches == []
        # SPEC-082 R-4: structured start/result logs fire, and the result log
        # records only the evidence LENGTH (never the text) so a probe that
        # surfaces a secret cannot leak it into logs. The fields ride the RENDERED
        # message, not a LogRecord extra: the deployed root formatter is
        # basicConfig's default, which drops extras (the same trap the Option-C
        # refusal log was corrected for), so assert on getMessage() to prove the
        # length and contributed flag actually survive formatting.
        msgs = [r.getMessage() for r in caplog.records]
        assert any(m.startswith("postcondition probe starting") for m in msgs)
        completed = [m for m in msgs
                     if m.startswith("postcondition probe completed")]
        assert len(completed) == 1
        assert f"evidence_chars={len(evidence)}" in completed[0]
        assert "probe_contributed=True" in completed[0]
        assert evidence not in caplog.text

    def test_probe_error_returns_empty_and_never_raises(self, caplog):
        # A failing probe fails safe to "" so the caller grades the generic
        # diagnosis alone (R-1.4) — it never crashes the chain or widens authority.
        kernel = ChainingFakeKernel(_settings(), probe_raises=True)
        step = _two_step_plan().steps[0]
        with caplog.at_level("WARNING", logger="agent_service.services.orchestration"):
            evidence = _run(
                observe_step_postcondition(
                    kernel, goal="fix checkout", step=step,
                    session_id="ses-pc", user_name="alice", bearer_token="tok",
                )
            )
        assert evidence == ""
        assert kernel.dispatches == []
        # SPEC-082 R-4: the fallback is logged at WARNING so an unavailable probe
        # is diagnosable without a billable re-run.
        assert any(
            r.getMessage().startswith("postcondition probe unavailable")
            for r in caplog.records
        )

    def test_probe_blank_result_returns_empty(self):
        kernel = ChainingFakeKernel(_settings(), probe_evidence="   ")
        step = _two_step_plan().steps[0]
        evidence = _run(
            observe_step_postcondition(
                kernel, goal="fix checkout", step=step,
                session_id="ses-pc", user_name="alice", bearer_token="tok",
            )
        )
        assert evidence == ""


class TestSpec085PostcheckAttributionAndMasking:
    """SPEC-085 R-1/R-2/R-3/R-4: attribution, masking-robust grading, per-step
    scoping, and bounded settling window."""

    # --- R-1: receipt as structural causation ----------------------------
    def test_prompt_includes_receipt_context_when_provided(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt(
            "diagnosis text", step,
            receipt_context="tool=k8s.delete_pod, execution_id=exec-123, "
                            "status=succeeded, completed_at=2026-12-14T10:00:00Z",
        )
        assert "Execution receipt (structural causation" in prompt
        assert "tool=k8s.delete_pod" in prompt
        assert "execution_id=exec-123" in prompt
        assert "Causation is ESTABLISHED by the signed receipt" in prompt
        assert "Do NOT re-derive or question who caused" in prompt

    def test_prompt_omits_receipt_section_when_none(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt("diagnosis text", step)
        assert "Execution receipt" not in prompt
        assert "Causation is ESTABLISHED" not in prompt

    def test_verify_passes_receipt_context_to_prompt(self):
        kernel = ChainingFakeKernel(
            _settings(), postcondition_met=True, postcondition_evidence="ok"
        )
        step = _two_step_plan().steps[0]
        _run(verify_step_postcondition(
            kernel, diagnosis="healthy", step=step,
            session_id="ses-r1", user_name="alice", bearer_token="tok",
            receipt_context="tool=k8s.delete_pod, execution_id=e1, "
                            "status=succeeded, completed_at=now",
        ))
        # The grading prompt must carry the receipt context.
        call = kernel.postcheck_calls[0]
        assert "Execution receipt (structural causation" in call.message
        assert "tool=k8s.delete_pod" in call.message

    # --- R-2: masking-robust grading (raw evidence) ----------------------
    def test_observe_returns_raw_content_when_preserved(self):
        """The probe returns raw_content (pre-masking) for grading."""
        kernel = ChainingFakeKernel(
            _settings(), probe_evidence="pod frontend-abc123 Ready 1/1"
        )
        step = _two_step_plan().steps[0]
        evidence = _run(observe_step_postcondition(
            kernel, goal="fix", step=step,
            session_id="ses-r2", user_name="alice", bearer_token="tok",
        ))
        # The fake returns BlockingReply(text) with raw_content=None, so the
        # fallback path (raw or content) yields the content. This proves the
        # function handles both cases without error.
        assert evidence == "pod frontend-abc123 Ready 1/1"

    def test_observe_prefers_raw_content_over_masked(self):
        """When raw_content is populated, it is preferred over masked content."""
        from agent_service.runtime_kernel import BlockingReply

        class RawKernel(ChainingFakeKernel):
            async def reply_text(self, **kwargs):
                if kwargs.get("session_id", "").endswith("::orch::postcheck::probe"):
                    self.calls.append(_PlanConvCall(
                        current_agent_role_value(), kwargs["session_id"],
                        kwargs.get("read_only", False), kwargs["message"],
                        kwargs.get("bearer_token"), None,
                        current_plan_step(), kwargs.get("response_schema"),
                    ))
                    # Simulate: masked content has pod name redacted, raw does not.
                    return BlockingReply(
                        "pod [REDACTED] Ready 1/1",
                        raw_content="pod frontend-abc123 Ready 1/1",
                    )
                return await super().reply_text(**kwargs)

        kernel = RawKernel(_settings())
        step = _two_step_plan().steps[0]
        evidence = _run(observe_step_postcondition(
            kernel, goal="fix", step=step,
            session_id="ses-r2b", user_name="alice", bearer_token="tok",
        ))
        # The raw (unmasked) evidence is returned for grading.
        assert evidence == "pod frontend-abc123 Ready 1/1"
        assert "[REDACTED]" not in evidence

    # --- R-3: per-step chain scoping -------------------------------------
    def test_prompt_includes_non_final_chain_position(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt(
            "diagnosis", step, chain_position=(1, 2)
        )
        assert "Chain position: step 1 of 2 (non-final)" in prompt
        assert "Later steps address remaining faults BY DESIGN" in prompt
        assert "does NOT by itself make this step" in prompt

    def test_prompt_includes_final_chain_position(self):
        step = _two_step_plan().steps[1]
        prompt = _postcondition_prompt(
            "diagnosis", step, chain_position=(2, 2)
        )
        assert "Chain position: step 2 of 2 (final)" in prompt
        assert "All declared faults should now be addressed" in prompt

    def test_prompt_omits_chain_section_when_none(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt("diagnosis", step)
        assert "Chain position" not in prompt

    def test_verify_passes_chain_position_to_prompt(self):
        kernel = ChainingFakeKernel(
            _settings(), postcondition_met=True, postcondition_evidence="ok"
        )
        step = _two_step_plan().steps[0]
        _run(verify_step_postcondition(
            kernel, diagnosis="healthy", step=step,
            session_id="ses-r3", user_name="alice", bearer_token="tok",
            chain_position=(1, 2),
        ))
        call = kernel.postcheck_calls[0]
        assert "Chain position: step 1 of 2 (non-final)" in call.message

    # --- R-4: bounded settling window ------------------------------------
    def test_settle_seconds_validation_rejects_above_ceiling(self):
        with pytest.raises(ValueError, match="between 0 and 60"):
            _settings(postcheck_settle_seconds=61)

    def test_settle_seconds_validation_rejects_negative(self):
        with pytest.raises(ValueError, match="between 0 and 60"):
            _settings(postcheck_settle_seconds=-1)

    def test_settle_seconds_zero_disables_retry(self):
        # Default 0 means no settling; the setting is accepted.
        s = _settings(postcheck_settle_seconds=0)
        assert s.postcheck_settle_seconds == 0

    def test_settle_seconds_at_ceiling_accepted(self):
        s = _settings(postcheck_settle_seconds=60)
        assert s.postcheck_settle_seconds == 60


class TestChainNextPlanStep:
    """SPEC-081 R-2/R-3/R-6: the just-in-time loop advance after step k executes."""

    @pytest.fixture(autouse=True)
    def _isolate_plan_registry(self):
        yield
        PLAN_REGISTRY._by_session.clear()

    def _register(self, session="ses-chain", parked_index=1, confirm_id="cf1"):
        profile = get_profile("k8s-pod-degradation")
        plan = _two_step_plan()
        PLAN_REGISTRY.start(
            session, plan=plan, profile=profile, goal="fix checkout",
            parked_step_index=parked_index,
        )
        PLAN_REGISTRY.set_parked_step(session, parked_index, confirm_id=confirm_id)
        return profile, plan

    def _chain(self, kernel, session="ses-chain", confirm_id="cf1", decision="approve"):
        # These legacy loop fixtures seed an already-admitted free-form plan.
        kernel.settings = replace(kernel.settings, remediation_plan_freeform_enabled=True)
        return _run(
            chain_next_plan_step(
                kernel, session_id=session, user_name="alice", bearer_token="tok",
                model_id=None, executed_confirm_id=confirm_id, decision=decision,
            )
        )

    def test_confirmed_postcondition_stages_next_step_in_place(self):
        self._register()
        kernel = ChainingFakeKernel(_settings(), postcondition_met=True)
        outcome = self._chain(kernel)
        assert outcome.kind == "staged"
        assert outcome.frame is not None
        # Step 2 parks as a NEW card carrying its own Step-2-of-2 context (R-4).
        assert outcome.frame["step_index"] == 2
        assert outcome.frame["step_count"] == 2
        assert outcome.frame["plan_id"] == "plan-chain"
        # Exactly one new park (step 2); the post-condition check ran once; no dispatch.
        assert len(kernel.staging_calls) == 1
        assert len(kernel.postcheck_calls) == 1
        assert kernel.dispatches == []
        # The staging prompt names step 2's own tool, never step 1's.
        assert "k8s.delete_pod" in kernel.staging_calls[0].message
        assert "k8s.restart_deploy" not in kernel.staging_calls[0].message
        # The registry advanced to step 2 with the freshly-parked confirm_id.
        active = PLAN_REGISTRY.get("ses-chain")
        assert active.parked_step_index == 2
        assert active.parked_confirm_id == outcome.frame["confirm_id"]
        assert active.parked_confirm_id != "cf1"

    def test_divergence_offers_replan_card_and_retains_diverged_plan(self, monkeypatch):
        events = []
        monkeypatch.setattr("agent_service.services.audit_emitter.emit_audit_event",
                            lambda settings, event: events.append(event))
        self._register()
        kernel = ChainingFakeKernel(
            _settings(), postcondition_met=False,
            postcondition_evidence="pod still CrashLoopBackOff",
        )
        outcome = self._chain(kernel)
        # R-2: divergence fails closed (nothing stages, nothing dispatches) but
        # surfaces the DETERMINISTIC re-plan clarification carrying the evidence.
        assert outcome.kind == "replan"
        assert outcome.frame["type"] == "clarification_request"
        question = outcome.frame["questions"][0]
        assert "CrashLoopBackOff" in question["context"]
        assert {opt["label"] for opt in question["options"]} == {"Re-plan", "Stop"}
        assert outcome.frame["clarification_id"]
        assert "CrashLoopBackOff" in outcome.narrative
        assert kernel.staging_calls == []
        assert kernel.dispatches == []
        # The plan is RETAINED as diverged (never cleared) so an accepted revision
        # recomposes a NEW plan id from the SAME diagnosis context; the executed
        # park correlation is dropped so the old plan never chains another step.
        active = PLAN_REGISTRY.get("ses-chain")
        assert active is not None
        assert active.diverged is True
        assert active.replan_confirm_id == outcome.frame["clarification_id"]
        assert active.parked_confirm_id is None
        assert active.goal == "fix checkout"
        assert "CrashLoopBackOff" in active.divergence_evidence
        assert len(active.plan.executed_summary) == 1
        assert "execution completed; postcondition NOT confirmed" in active.plan.executed_summary[0]
        assert "CrashLoopBackOff" in active.plan.executed_summary[0]
        assert active.plan.remainder == active.plan.steps[1:]
        # SPEC-082 R-4: a not-met verdict audits as ``error`` so the fail-closed
        # signal is durable, carrying the observed evidence.
        verif = [e for e in events
                 if e["details"].get("phase") == "post_execution_verification"]
        assert len(verif) == 1
        assert verif[0]["details"]["met"] is False
        assert verif[0]["details"]["probe_contributed"] is False
        assert verif[0]["outcome"] == "error"
        assert "CrashLoopBackOff" in verif[0]["details"]["evidence"]

    def test_diverged_plan_never_chains_another_step(self):
        self._register()
        kernel = ChainingFakeKernel(_settings(), postcondition_met=False)
        assert self._chain(kernel).kind == "replan"
        # A re-entrant chain on the diverged plan chains nothing (fail-closed):
        # the old plan is awaiting its re-plan answer, never auto-continuing.
        assert self._chain(kernel).kind == "none"
        assert kernel.staging_calls == []
        assert kernel.dispatches == []

    def test_divergence_without_bridging_fails_closed_and_clears(self):
        # HITL bridging off: no re-plan card can park, so divergence falls back to
        # the plain fail-closed clear (nothing to answer; a fresh turn re-plans).
        self._register()
        kernel = ChainingFakeKernel(
            _settings(hitl_confirm_timeout=0), postcondition_met=False
        )
        outcome = self._chain(kernel)
        assert outcome.kind == "diverged"
        assert outcome.frame is None
        assert kernel.staging_calls == []
        assert PLAN_REGISTRY.get("ses-chain") is None

    def test_final_step_completes_and_clears_plan(self):
        self._register(parked_index=2, confirm_id="cf2")
        kernel = ChainingFakeKernel(_settings())
        outcome = self._chain(kernel, confirm_id="cf2")
        assert outcome.kind == "complete"
        assert PLAN_REGISTRY.get("ses-chain") is None
        # A completed plan re-diagnoses nothing and stages nothing.
        assert kernel.postcheck_calls == []
        assert kernel.staging_calls == []

    def test_denial_aborts_plan_without_rediagnosis(self):
        self._register()
        kernel = ChainingFakeKernel(_settings())
        outcome = self._chain(kernel, decision="deny")
        assert outcome.kind == "none"
        # R-6: a denied step aborts the plan — no partial auto-continuation.
        assert PLAN_REGISTRY.get("ses-chain") is None
        assert kernel.postcheck_calls == []
        assert kernel.staging_calls == []

    def test_no_active_plan_chains_nothing(self):
        kernel = ChainingFakeKernel(_settings())
        outcome = self._chain(kernel, session="ses-absent", confirm_id="cf-x")
        assert outcome.kind == "none"
        assert kernel.staging_calls == []
        assert kernel.postcheck_calls == []

    def test_confirm_id_mismatch_leaves_plan_untouched(self):
        self._register(confirm_id="cf1")
        kernel = ChainingFakeKernel(_settings())
        # A different confirmation in the session never advances this plan.
        outcome = self._chain(kernel, confirm_id="cf-OTHER")
        assert outcome.kind == "none"
        active = PLAN_REGISTRY.get("ses-chain")
        assert active is not None
        assert active.parked_step_index == 1
        assert kernel.staging_calls == []

    @pytest.mark.parametrize("terminal", ["reply_end", "message_end"])
    @pytest.mark.parametrize("error_first", [False, True])
    def test_confirm_route_never_chains_a_failed_resume(self, monkeypatch, terminal, error_first):
        from agent_service.api.v2 import routes
        from agent_service.runtime_kernel import AgentKernel
        from unittest.mock import AsyncMock

        kernel = AgentKernel(settings=_settings(hitl_confirm_timeout=600))
        monkeypatch.setattr(routes, "get_runtime_kernel", lambda: kernel)
        chain = AsyncMock(side_effect=AssertionError("failed resume must not chain"))
        monkeypatch.setattr(routes, "chain_next_plan_step", chain)
        client = _client()
        session = _new_session(client)
        pending = CONFIRMATION_REGISTRY.register(session, "alice", "reply", [], 600)
        pending.plan_id = "plan-chain"
        self._register(session=session, confirm_id=pending.confirm_id)

        async def failed_resume(**kwargs):
            frames = [{"event": terminal, "data": "not execution evidence"},
                      {"type": "error", "message": "Plan execution was not confirmed"}]
            try:
                for frame in reversed(frames) if error_first else frames:
                    yield frame
            finally:
                CONFIRMATION_REGISTRY.resolve(session, pending.confirm_id)
                PLAN_REGISTRY.clear(session)

        monkeypatch.setattr(kernel, "resume_confirmation", failed_resume)
        response = client.post("/api/v2/chat/confirm", json={
            "session_id": session, "confirm_id": pending.confirm_id, "decision": "approve",
        }, headers={"X-User-ID": "bob"})
        assert response.status_code == 200
        frames = TestPlanReviewLifecycle()._frames(response)
        assert [f["type"] for f in frames] == ["error"]
        chain.assert_not_awaited()
        assert PLAN_REGISTRY.get(session) is None

    def test_step_k_plus_one_never_stages_when_executor_proposes_nothing(self, monkeypatch):
        events = []
        monkeypatch.setattr("agent_service.services.audit_emitter.emit_audit_event",
                            lambda settings, event: events.append(event))
        # A confirmed post-condition but an executor that parks nothing fails
        # closed rather than silently ending the plan mid-flight.
        self._register()

        class _NoParkKernel(ChainingFakeKernel):
            async def reply_text(self, *, read_only=False, **kwargs):
                if not read_only and kwargs.get("response_schema") is None:
                    self.calls.append(
                        _PlanConvCall(
                            current_agent_role_value(), kwargs["session_id"], read_only,
                            kwargs["message"], kwargs.get("bearer_token"), None,
                            current_plan_step(), None,
                        )
                    )
                    return BlockingReply("observed::nopark", confirmation_request=None)
                return await super().reply_text(read_only=read_only, **kwargs)

        kernel = _NoParkKernel(_settings(), postcondition_met=True)
        outcome = self._chain(kernel)
        assert outcome.kind == "diverged"
        assert PLAN_REGISTRY.get("ses-chain") is None
        refused = [e for e in events if e["details"].get("phase") == "staging"]
        assert len(refused) == 1
        assert refused[0]["outcome"] == refused[0]["details"]["decision"] == "deny"
        assert refused[0]["details"]["step_index"] == 2

    @pytest.mark.parametrize(
        "branch, prefix, kind, level, fields",
        [
            ("denied", "plan step denied; aborting plan", "none", "INFO",
             {"step_index": 1}),
            ("complete", "plan complete", "complete", "INFO",
             {"step_count": 2}),
            ("diverged", "plan step post-condition not confirmed; failing closed",
             "diverged", "INFO", {"step_index": 1}),
            ("replan", "plan step post-condition not confirmed; failing closed, offering re-plan",
             "replan", "INFO", {"step_index": 1}),
            ("no-park", "plan step k+1 staged no confirmation; failing closed",
             "diverged", "WARNING", {"step_index": 2}),
            ("staged", "plan step staged", "staged", "INFO",
             {"step_index": 2, "step_count": 2}),
        ],
    )
    def test_chain_logs_render_safe_fields(
        self, caplog, monkeypatch, branch, prefix, kind, level, fields,
    ):
        import logging

        # Include Unicode/newlines so the assertion proves character count only,
        # not raw evidence that could leak a secret or forge another log line.
        evidence = "private-evidence-π\npassword=never-log-this"
        divergent = branch in {"diverged", "replan"}
        confirm_id = "cf2" if branch == "complete" else "cf1"
        self._register(
            parked_index=2 if branch == "complete" else 1, confirm_id=confirm_id,
        )
        kernel = ChainingFakeKernel(
            _settings(hitl_confirm_timeout=0 if branch == "diverged" else 600),
            postcondition_met=not divergent, postcondition_evidence=evidence,
        )
        if branch == "no-park":
            async def no_park(*args, **kwargs):
                return BlockingReply("no proposal", confirmation_request=None)

            monkeypatch.setattr(
                "agent_service.services.orchestration.stage_remediation", no_park,
            )
        with caplog.at_level("INFO", logger="agent_service.services.orchestration"):
            outcome = self._chain(
                kernel, confirm_id=confirm_id,
                decision="deny" if branch == "denied" else "approve",
            )
        assert outcome.kind == kind
        assert kernel.dispatches == []
        expected = {"session_id": "ses-chain", "plan_id": "plan-chain", **fields}
        if divergent:
            expected["evidence_chars"] = len(evidence)
            # Privacy in logs must not erase the evidence from the human handoff.
            assert evidence in outcome.narrative
        if branch == "replan":
            expected["replan_confirm_id"] = outcome.frame["clarification_id"]
        records = [r for r in caplog.records
                   if r.name == "agent_service.services.orchestration"
                   and r.getMessage().startswith(prefix)]
        assert len(records) == 1
        record = records[0]
        assert record.levelname == level
        # getMessage(), not just LogRecord extras, is the console contract.
        message = prefix + ": " + " ".join(f"{k}={v}" for k, v in expected.items())
        assert record.getMessage() == message
        assert logging.Formatter(logging.BASIC_FORMAT).format(record).endswith(message)
        # Keep safe structured attributes for OTLP consumers as well.
        assert all(getattr(record, key) == value for key, value in expected.items())
        assert "evidence" not in record.__dict__
        assert evidence not in caplog.text
        assert "never-log-this" not in repr([r.__dict__ for r in caplog.records])

    def test_probe_evidence_is_graded_when_enabled(self, monkeypatch):
        # SPEC-082 R-1: with the flag on and budget to spare, the seam runs the
        # targeted probe and grades the verdict over generic diagnosis + probe.
        events = []
        monkeypatch.setattr("agent_service.services.audit_emitter.emit_audit_event",
                            lambda settings, event: events.append(event))
        self._register()
        kernel = ChainingFakeKernel(
            _settings(remediation_postcheck_probe_enabled=True),
            postcondition_met=True,
            probe_evidence="new ReplicaSet pod checkout-abc is Running/Ready",
        )
        outcome = self._chain(kernel)
        assert outcome.kind == "staged"
        assert len(kernel.probe_calls) == 1
        assert kernel.probe_calls[0].read_only is True
        # The verdict turn reads the COMBINED evidence: the probe text is folded
        # into the diagnosis graded by verify_step_postcondition.
        assert len(kernel.postcheck_calls) == 1
        assert (
            "new ReplicaSet pod checkout-abc is Running/Ready"
            in kernel.postcheck_calls[0].message
        )
        assert kernel.dispatches == []
        # SPEC-082 R-4: the audit records that the probe contributed to the
        # confirmed verdict (met=True, probe_contributed=True).
        verif = [e for e in events
                 if e["details"].get("phase") == "post_execution_verification"]
        assert len(verif) == 1
        assert verif[0]["details"]["met"] is True
        assert verif[0]["details"]["probe_contributed"] is True
        assert verif[0]["outcome"] == "success"

    def test_probe_skipped_when_flag_off(self):
        # Default (flag off) is byte-identical to v0.63.0: no probe turn at all.
        self._register()
        kernel = ChainingFakeKernel(_settings(), postcondition_met=True)
        outcome = self._chain(kernel)
        assert outcome.kind == "staged"
        assert kernel.probe_calls == []
        assert len(kernel.postcheck_calls) == 1

    def test_probe_skipped_when_shared_budget_exhausted(self):
        # SPEC-082 R-3: the probe is drawn from the shared orchestration budget;
        # when the generic re-diagnosis already spent it, the probe is skipped
        # rather than adding an unbounded extra read turn.
        self._register()
        kernel = ChainingFakeKernel(
            _settings(
                remediation_postcheck_probe_enabled=True, orchestration_max_steps=1
            ),
            postcondition_met=True,
            probe_evidence="must never be gathered",
        )
        outcome = self._chain(kernel)
        assert outcome.kind == "diverged"
        assert "diagnosis_incomplete" in outcome.narrative
        assert kernel.staging_calls == []
        assert kernel.probe_calls == []

    def test_probe_error_falls_back_and_still_stages(self):
        # R-1.4: a probe failure falls back to the generic diagnosis alone; the
        # chain still stages a confirmed post-condition (the probe never blocks).
        self._register()
        kernel = ChainingFakeKernel(
            _settings(remediation_postcheck_probe_enabled=True),
            postcondition_met=True,
            probe_raises=True,
        )
        outcome = self._chain(kernel)
        assert outcome.kind == "staged"
        assert len(kernel.probe_calls) == 1  # attempted
        assert len(kernel.postcheck_calls) == 1
        assert kernel.dispatches == []


def _replan_conv_result():
    """A fresh composition result carrying a NEW plan id's step-1 card."""
    diagnosis = DiagnosisResult(
        profile="k8s-pod-degradation",
        goal="re-planned",
        diagnosis="re-diagnosed::still degraded",
        member_summaries=(),
        steps_used=1,
        budget=20,
        budget_limited=False,
    )
    card = {
        "type": "confirmation_request",
        "confirm_id": "cf-new-1",
        "message": "Approve step 1 of the new plan?",
        "plan_id": "plan-NEW",
        "step_index": 1,
        "step_count": 2,
        "plan_summary": "re-planned remediation",
    }
    return ConversationalRemediationResult(
        diagnosis=diagnosis,
        staging_reply=BlockingReply("staged::replan", confirmation_request=card),
        plan=_two_step_plan("plan-NEW"),
    )


class TestReplanChoice:
    """SPEC-081 R-2: the re-plan answer maps to a recompose-or-stop decision."""

    def test_replan_label_with_revision(self):
        choice, revision = _replan_choice(
            [{"question": "q", "selected": ["Re-plan"], "other": "try canary"}]
        )
        assert choice == "re-plan"
        assert revision == "try canary"

    def test_replan_label_without_revision(self):
        assert _replan_choice([{"question": "q", "selected": ["Re-plan"]}]) == (
            "re-plan", None,
        )

    def test_free_text_only_implies_replan(self):
        assert _replan_choice([{"question": "q", "selected": [], "other": "do X"}]) == (
            "re-plan", "do X",
        )

    def test_stop_aborts(self):
        assert _replan_choice([{"question": "q", "selected": ["Stop"]}]) == (
            "stop", None,
        )

    def test_empty_or_ambiguous_fails_safe_to_stop(self):
        # Never recompose without a clear Re-plan choice.
        assert _replan_choice([]) == ("stop", None)
        assert _replan_choice([{"question": "q", "selected": []}]) == ("stop", None)


class TestReplanAnswerRoute:
    """SPEC-081 R-2: the deterministic re-plan clarification answer path."""

    @pytest.fixture(autouse=True)
    def _isolate(self):
        yield
        PLAN_REGISTRY._by_session.clear()
        CONFIRMATION_REGISTRY._by_session.clear()

    def _seed_diverged(self, session_id, goal="fix checkout"):
        profile = get_profile("k8s-pod-degradation")
        questions = [{
            "question": "Step 1 (restart checkout) diverged. How do you want to proceed?",
            "header": "Re-plan",
            "multi_select": False,
            "options": [
                {"label": "Re-plan", "description": "Compose a new plan"},
                {"label": "Stop", "description": "End here"},
            ],
        }]
        pending = CONFIRMATION_REGISTRY.register(
            session_id, "alice", "", [], 600,
            park_kind="clarification", questions=questions,
        )
        PLAN_REGISTRY.start(
            session_id, plan=_two_step_plan(), profile=profile, goal=goal,
            parked_step_index=1,
        )
        PLAN_REGISTRY.mark_diverged(
            session_id, evidence="pod still CrashLoopBackOff",
            replan_confirm_id=pending.confirm_id,
        )
        return pending, questions

    def test_replan_answer_composes_new_plan_and_parks_step_one(self):
        client = _client()
        session_id = _new_session(client)
        pending, questions = self._seed_diverged(session_id)
        captured: dict = {}

        async def fake_conv(kernel, **kwargs):
            captured.update(kwargs)
            return _replan_conv_result()

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", fake_conv
        ):
            response = client.post(
                f"/api/v2/sessions/{session_id}/clarification/answer",
                json={
                    "clarification_id": pending.confirm_id,
                    "answers": [{
                        "question": questions[0]["question"],
                        "selected": ["Re-plan"],
                        "other": "try a canary restart instead",
                    }],
                },
                headers={"X-User-ID": "alice"},
            )
        assert response.status_code == 200, response.text
        text = response.text
        # The answer registered, then the NEW plan's step-1 card is terminal.
        assert '"type":"clarification_result"' in text
        assert '"status":"answered"' in text
        assert '"type":"confirmation_request"' in text
        assert '"plan_id":"plan-NEW"' in text
        # The owner's revision rode in as the recomposition goal, on the same
        # stageable profile; a NEW plan id was composed (never an in-place edit).
        assert captured["goal"] == "try a canary restart instead"
        assert captured["profile"] is get_profile("k8s-pod-degradation")
        # The diverged plan was superseded and the re-plan park freed the slot.
        assert PLAN_REGISTRY.get(session_id) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session_id) is None

    def test_replan_stop_clears_plan_and_composes_nothing(self):
        client = _client()
        session_id = _new_session(client)
        pending, questions = self._seed_diverged(session_id)
        called = {"conv": False}

        async def fake_conv(kernel, **kwargs):
            called["conv"] = True
            return _replan_conv_result()

        with patch(
            "agent_service.api.v2.routes.run_conversational_remediation", fake_conv
        ):
            response = client.post(
                f"/api/v2/sessions/{session_id}/clarification/answer",
                json={
                    "clarification_id": pending.confirm_id,
                    "answers": [{
                        "question": questions[0]["question"],
                        "selected": ["Stop"],
                    }],
                },
                headers={"X-User-ID": "alice"},
            )
        assert response.status_code == 200, response.text
        assert '"type":"clarification_result"' in response.text
        assert REPLAN_STOP_NARRATIVE.split(".")[0] in response.text
        # Abort never recomposes a plan and clears the diverged state (R-2/R-6).
        assert called["conv"] is False
        assert PLAN_REGISTRY.get(session_id) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session_id) is None

    def test_non_replan_clarification_still_resumes_via_kernel(self, monkeypatch):
        # A genuine agent AskUser clarification (no diverged plan) keeps the
        # SPEC-080 resume path byte-identical — the re-plan branch never fires.
        client = _client()
        session_id = _new_session(client)
        questions = [{
            "question": "Which cluster?", "header": "Cluster",
            "options": [
                {"label": "prod", "description": "Production"},
                {"label": "stage", "description": "Staging"},
            ],
        }]
        pending = CONFIRMATION_REGISTRY.register(
            session_id, "alice", "reply-1", [], 600,
            park_kind="clarification", questions=questions,
        )
        kernel = get_runtime_kernel()
        resumed: list = []

        async def fake_resume(**kwargs):
            resumed.append(kwargs)
            yield {
                "type": "clarification_result",
                "clarification_id": pending.confirm_id,
                "status": "answered",
                "answers": kwargs["answers"],
            }

        monkeypatch.setattr(kernel, "resume_clarification", fake_resume)
        response = client.post(
            f"/api/v2/sessions/{session_id}/clarification/answer",
            json={
                "clarification_id": pending.confirm_id,
                "answers": [{"question": "Which cluster?", "selected": ["prod"]}],
            },
            headers={"X-User-ID": "alice"},
        )
        assert response.status_code == 200, response.text
        assert len(resumed) == 1


# ---------------------------------------------------------------------------
# SPEC-085: postcheck chain attribution, masking-robust grading, per-step
# scoping, and bounded settling window — offline proofs.
# ---------------------------------------------------------------------------
class TestSpec085PostconditionPrompt:
    """R-1/R-3: the grading prompt carries receipt causation and chain scope."""

    def test_receipt_context_included_as_structural_causation(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt(
            "diagnosis text", step,
            receipt_context="tool=k8s.delete_pod, execution_id=exec-123, status=succeeded",
        )
        assert "Execution receipt (structural causation" in prompt
        assert "tool=k8s.delete_pod" in prompt
        assert "execution_id=exec-123" in prompt
        assert "Causation is ESTABLISHED by the signed receipt" in prompt
        assert "Do NOT re-derive or question who caused" in prompt

    def test_no_receipt_context_omits_causation_block(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt("diagnosis text", step)
        assert "Execution receipt" not in prompt
        assert "Causation is ESTABLISHED" not in prompt

    def test_chain_position_non_final_scopes_grading(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt(
            "diagnosis text", step, chain_position=(1, 2),
        )
        assert "step 1 of 2 (non-final)" in prompt
        assert "Later steps address remaining faults BY DESIGN" in prompt
        assert "residual fault that is a later step" in prompt

    def test_chain_position_final_notes_all_addressed(self):
        step = _two_step_plan().steps[1]
        prompt = _postcondition_prompt(
            "diagnosis text", step, chain_position=(2, 2),
        )
        assert "step 2 of 2 (final)" in prompt
        assert "All declared faults should now be addressed" in prompt

    def test_no_chain_position_omits_scoping(self):
        step = _two_step_plan().steps[0]
        prompt = _postcondition_prompt("diagnosis text", step)
        assert "Chain position" not in prompt


class TestSpec085MaskingRobustGrading:
    """R-2: the grading path uses raw (pre-masking) evidence."""

    def test_observe_returns_raw_content_when_preserve_raw(self):
        """The probe returns raw_content from BlockingReply for grading."""
        kernel = ChainingFakeKernel(
            _settings(remediation_postcheck_probe_enabled=True),
            probe_evidence="pod frontend-abc123 Ready 1/1 restarts=0",
        )
        # Patch reply_text to return raw_content alongside masked content
        original_reply = kernel.reply_text

        async def patched_reply(**kwargs):
            reply = await original_reply(**kwargs)
            if kwargs.get("preserve_raw") and kwargs.get("session_id", "").endswith(
                "::orch::postcheck::probe"
            ):
                # Simulate: masked content has pod name redacted, raw does not
                return BlockingReply(
                    "pod [REDACTED] Ready 1/1 restarts=0",
                    raw_content="pod frontend-abc123 Ready 1/1 restarts=0",
                )
            return reply

        kernel.reply_text = patched_reply
        step = _two_step_plan().steps[0]
        evidence = _run(
            observe_step_postcondition(
                kernel, goal="recover pods", step=step,
                session_id="ses-r2", user_name="alice", bearer_token="tok",
            )
        )
        # The returned evidence is the RAW text (unmasked), not the redacted copy
        assert "frontend-abc123" in evidence
        assert "[REDACTED]" not in evidence

    def test_raw_diagnosis_used_for_grading_not_masked(self):
        """DiagnosisResult.raw_diagnosis feeds the grading prompt."""
        from agent_service.services.orchestration import run_bounded_diagnosis
        from test_orchestration import FakeKernel, _profile

        kernel = FakeKernel(_settings())
        # Patch reply_text to return raw_content for synthesis
        original_reply = kernel.reply_text

        async def patched_reply(**kwargs):
            reply = await original_reply(**kwargs)
            if kwargs.get("preserve_raw") and "synthesis" in kwargs.get("session_id", ""):
                return BlockingReply(
                    "observed::[REDACTED]",
                    raw_content="observed::frontend-abc123-x2k4p Ready",
                )
            return reply

        kernel.reply_text = patched_reply
        result = _run(
            run_bounded_diagnosis(
                kernel, profile=_profile(1), goal="g",
                session_id="ses-raw", user_name="alice",
                bearer_token="tok", preserve_raw=True,
            )
        )
        assert result.raw_diagnosis == "observed::frontend-abc123-x2k4p Ready"
        assert result.diagnosis == "observed::[REDACTED]"


class TestSpec085SettlingWindow:
    """R-4: bounded settling window retries probe+grade until confirmed or expired."""

    def test_settling_retries_until_confirmed(self):
        """When settle_seconds > 0 and initial grade is False, re-poll succeeds."""
        call_count = {"postcheck": 0}

        class SettlingKernel(ChainingFakeKernel):
            async def reply_text(self, **kwargs):
                if kwargs.get("response_schema") is POSTCONDITION_SCHEMA:
                    call_count["postcheck"] += 1
                    # First call: not met. Second call (after settle): met.
                    met = call_count["postcheck"] >= 2
                    self.calls.append(
                        _PlanConvCall(
                            current_agent_role_value(), kwargs["session_id"],
                            kwargs.get("read_only", False), kwargs["message"],
                            kwargs.get("bearer_token"), None,
                            current_plan_step(), kwargs["response_schema"],
                        )
                    )
                    return BlockingReply(
                        "postcheck",
                        {"met": met, "evidence": "settled" if met else "not yet"},
                    )
                return await super().reply_text(**kwargs)

        kernel = SettlingKernel(
            _settings(
                remediation_postcheck_probe_enabled=True,
                postcheck_settle_seconds=15,
                hitl_confirm_timeout=600,
            ),
            postcondition_met=False,  # overridden by SettlingKernel
            probe_evidence="pod converging",
        )
        plan = _two_step_plan()
        session = "ses-settle"
        PLAN_REGISTRY.start(
            session, plan=plan, profile=get_profile("k8s-pod-degradation"),
            goal="recover", parked_step_index=1,
        )
        PLAN_REGISTRY.set_parked_step(session, 1, confirm_id="cf-settle")
        # Monkey-patch asyncio.sleep to avoid real delays
        real_sleep = asyncio.sleep

        async def fast_sleep(seconds):
            await real_sleep(0)

        with patch("asyncio.sleep", fast_sleep):
            outcome = _run(
                chain_next_plan_step(
                    kernel, session_id=session, user_name="alice",
                    bearer_token="tok", model_id=None,
                    executed_confirm_id="cf-settle", decision="approve",
                )
            )
        # Stability confirmation (2026-12-16 security-review hardening): the
        # lone met=True flip on call 2 is NOT sufficient — the chain advances
        # only after call 3 repeats met=True (two consecutive met grades).
        assert call_count["postcheck"] >= 3
        # Postcondition confirmed via settling — the divergence narrative is
        # absent (the chain did not fail closed on the initial met=False).
        assert "NOT confirm" not in (outcome.narrative or "")
        PLAN_REGISTRY.clear(session)

    def test_settling_single_flip_fails_closed(self):
        """A lone met=True flip that never repeats must NOT advance the chain.

        2026-12-16 security-review hardening (CWE-693): the probabilistic
        grade must be stable (two consecutive met grades); on expiry the seam
        fails closed on the first-pass met=False grade.
        """
        call_count = {"postcheck": 0}

        class SingleFlipKernel(ChainingFakeKernel):
            async def reply_text(self, **kwargs):
                if kwargs.get("response_schema") is POSTCONDITION_SCHEMA:
                    call_count["postcheck"] += 1
                    # Only the first settle re-grade flips to met; the grade
                    # never repeats, so stability confirmation must fail closed.
                    met = call_count["postcheck"] == 2
                    self.calls.append(
                        _PlanConvCall(
                            current_agent_role_value(), kwargs["session_id"],
                            kwargs.get("read_only", False), kwargs["message"],
                            kwargs.get("bearer_token"), None,
                            current_plan_step(), kwargs["response_schema"],
                        )
                    )
                    return BlockingReply(
                        "postcheck",
                        {"met": met, "evidence": "flipped" if met else "not met"},
                    )
                return await super().reply_text(**kwargs)

        kernel = SingleFlipKernel(
            _settings(
                remediation_postcheck_probe_enabled=True,
                postcheck_settle_seconds=15,
                hitl_confirm_timeout=600,
            ),
            postcondition_met=False,  # overridden by SingleFlipKernel
            probe_evidence="pod converging",
        )
        plan = _two_step_plan()
        session = "ses-settle-flip"
        PLAN_REGISTRY.start(
            session, plan=plan, profile=get_profile("k8s-pod-degradation"),
            goal="recover", parked_step_index=1,
        )
        PLAN_REGISTRY.set_parked_step(session, 1, confirm_id="cf-flip")
        real_sleep = asyncio.sleep

        async def fast_sleep(seconds):
            await real_sleep(0)

        with patch("asyncio.sleep", fast_sleep):
            outcome = _run(
                chain_next_plan_step(
                    kernel, session_id=session, user_name="alice",
                    bearer_token="tok", model_id=None,
                    executed_confirm_id="cf-flip", decision="approve",
                )
            )
        # Re-graded up to the explicit attempt cap; the lone flip never
        # stabilized, so the divergence narrative is present (fail closed on
        # the first-pass grade) and the chain did NOT advance.
        assert call_count["postcheck"] >= 3
        assert "NOT confirm" in (outcome.narrative or "")
        PLAN_REGISTRY.clear(session)

    def test_settling_nonconsecutive_met_fails_closed(self):
        """Two met grades separated by a not-met grade must NOT advance the chain.

        v0.67.2 review remediation: pins the CONSECUTIVE requirement — a
        T,F,T verdict sequence contains two met grades but no adjacent pair,
        so stability confirmation must fail closed on the first-pass grade.
        """
        call_count = {"postcheck": 0}

        class AlternatingKernel(ChainingFakeKernel):
            async def reply_text(self, **kwargs):
                if kwargs.get("response_schema") is POSTCONDITION_SCHEMA:
                    call_count["postcheck"] += 1
                    # Re-grades (calls 2..4) alternate met, not-met, met:
                    # two met grades exist but never consecutively.
                    met = call_count["postcheck"] in (2, 4)
                    self.calls.append(
                        _PlanConvCall(
                            current_agent_role_value(), kwargs["session_id"],
                            kwargs.get("read_only", False), kwargs["message"],
                            kwargs.get("bearer_token"), None,
                            current_plan_step(), kwargs["response_schema"],
                        )
                    )
                    return BlockingReply(
                        "postcheck",
                        {"met": met, "evidence": "flipped" if met else "not met"},
                    )
                return await super().reply_text(**kwargs)

        kernel = AlternatingKernel(
            _settings(
                remediation_postcheck_probe_enabled=True,
                postcheck_settle_seconds=15,
                hitl_confirm_timeout=600,
            ),
            postcondition_met=False,  # overridden by AlternatingKernel
            probe_evidence="pod converging",
        )
        plan = _two_step_plan()
        session = "ses-settle-alt"
        PLAN_REGISTRY.start(
            session, plan=plan, profile=get_profile("k8s-pod-degradation"),
            goal="recover", parked_step_index=1,
        )
        PLAN_REGISTRY.set_parked_step(session, 1, confirm_id="cf-alt")
        real_sleep = asyncio.sleep

        async def fast_sleep(seconds):
            await real_sleep(0)

        with patch("asyncio.sleep", fast_sleep):
            outcome = _run(
                chain_next_plan_step(
                    kernel, session_id=session, user_name="alice",
                    bearer_token="tok", model_id=None,
                    executed_confirm_id="cf-alt", decision="approve",
                )
            )
        # The cap (15 // 5 = 3) allows re-grades on calls 2, 3, 4 → verdicts
        # [T, F, T]: no adjacent met pair, so the seam fails closed on the
        # first-pass grade and the chain did NOT advance.
        assert call_count["postcheck"] >= 4
        assert "NOT confirm" in (outcome.narrative or "")
        PLAN_REGISTRY.clear(session)

    def test_settling_disabled_by_default(self):
        """With postcheck_settle_seconds=0 (default), no retry occurs."""
        kernel = ChainingFakeKernel(
            _settings(
                remediation_postcheck_probe_enabled=True,
                postcheck_settle_seconds=0,
                hitl_confirm_timeout=600,
            ),
            postcondition_met=False,
            postcondition_evidence="still crashing",
            probe_evidence="pod not ready",
        )
        plan = _two_step_plan()
        session = "ses-no-settle"
        PLAN_REGISTRY.start(
            session, plan=plan, profile=get_profile("k8s-pod-degradation"),
            goal="recover", parked_step_index=1,
        )
        PLAN_REGISTRY.set_parked_step(session, 1, confirm_id="cf-no-settle")
        outcome = _run(
            chain_next_plan_step(
                kernel, session_id=session, user_name="alice",
                bearer_token="tok", model_id=None,
                executed_confirm_id="cf-no-settle", decision="approve",
            )
        )
        # Only ONE postcheck call (no settling retry)
        assert len(kernel.postcheck_calls) == 1
        # Diverged (fail-closed)
        assert outcome.kind in ("replan", "diverged")
        PLAN_REGISTRY.clear(session)

