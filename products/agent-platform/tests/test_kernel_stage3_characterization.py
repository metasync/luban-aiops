"""Stage-3 characterization gate: the ExecutionDispatcher seam.

These pins snapshot the *execution-orchestration* seam (SPEC-037/051/063) as it
behaves today, driven entirely through the public ``AgentKernel`` surface, so
the Stage-3 extraction of ``ExecutionDispatcher`` (``_execution_recovery`` /
``_resolve_run_id`` / ``_bind_guard`` / ``_prepare_executions`` /
``_persist_execution_request`` / ``_sign_flow_execution`` /
``_execution_duration_ms`` / ``_emit_execution_event``) into
``services/kernel_executions.py`` is provably byte-identical.

Every pin is written to hold *before and after* the move, and each patches only
a "move-safe" seam:

* ``agent_service.runtime_kernel.emit_audit_event`` — the long-standing audit
  patch surface (mirrors ``test_runtime_kernel._capture_flow_audits``). The
  emitter must keep resolving it through the ``runtime_kernel`` namespace so a
  test that patches it still intercepts execution audits after the move. This
  is the exact hazard class Stage 2 hit with ``AGENT_STATE_STORE``.
* instance-level ``monkeypatch.setattr(kernel, "_emit_execution_event"/...)`` —
  proves the moved methods route their sibling calls back through the kernel,
  so an instance patch on the kernel stays authoritative (the same invariant
  ``test_delegated_identity`` relies on for ``_execution_recovery``).
* read-through state ``kernel._recovery`` / ``kernel._recovery_built`` — owned by
  the collaborator after the move, still readable on the kernel.

The rich business behavior of this seam is already pinned end to end in
``test_runtime_kernel`` / ``test_hitl_confirmations``; this file adds the
wiring-focused net that guards the relocation itself.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import asyncio
import json

import pytest

from agentscope.message import ToolCallBlock

from agent_service.runtime_kernel import AgentKernel
from agent_service.runtime_settings import RuntimeSettings
from agent_service.services.execution_protocol import ProtocolError
from agent_service.services.execution_records import EXECUTION_RECORD_STORE
from agent_service.services.execution_recovery import ExecutionRecovery
from agent_service.services.execution_run_guard import RunGuard
from agent_service.services.execution_signing import REASON_SIGNING_UNAVAILABLE
from agent_service.services.hitl_confirmations import (
    CONFIRMATION_REGISTRY,
    PLAN_REGISTRY,
)
from agent_service.services.orchestration import chain_next_plan_step
from agent_service.services.runbooks import get_profile
from test_conversational_remediation import (
    ChainingFakeKernel,
    _two_step_plan,
    _settings as _conv_settings,
)

FLOW_SIGNING_KEY = "test-flow-execution-key"


def _kernel(**overrides) -> AgentKernel:
    kwargs = dict(
        api_key="test-key",
        execution_signing_key=FLOW_SIGNING_KEY,
        browser_flow_approval_ttl=900,
    )
    kwargs.update(overrides)
    return AgentKernel(settings=RuntimeSettings(**kwargs))


def _capture_audits(monkeypatch) -> list:
    """Capture audit events through the runtime_kernel patch surface."""
    events: list = []

    def fake_emit(settings, event):
        events.append(event)

    monkeypatch.setattr("agent_service.runtime_kernel.emit_audit_event", fake_emit)
    return events


def _register(session_id, *tool_calls, risk_levels=None):
    return CONFIRMATION_REGISTRY.register(
        session_id,
        "alice",
        "reply-1",
        list(tool_calls),
        600,
        risk_levels=(
            {call.name: "write" for call in tool_calls}
            if risk_levels is None
            else risk_levels
        ),
    )


class _FakeRunRecovery:
    """Stand-in for ExecutionRecovery's run-minting surface (no DB)."""

    def __init__(self, *, run_id="run-minted", raise_on_create=None):
        self._run_id = run_id
        self._raise = raise_on_create
        self.create_calls: list = []

    def create_run(self, session_id, owner_user_id):
        self.create_calls.append((session_id, owner_user_id))
        if self._raise is not None:
            raise self._raise
        return self._run_id


# --- the audit patch-surface hazard (the Stage-2 AGENT_STATE_STORE class) ---


def test_emit_execution_event_uses_runtime_kernel_audit_patch_surface(monkeypatch):
    """``_emit_execution_event`` must be intercepted by patching
    ``agent_service.runtime_kernel.emit_audit_event`` — the emitter resolves the
    symbol through the kernel module namespace, not a captured local binding."""
    audits = _capture_audits(monkeypatch)
    kernel = _kernel()

    kernel._emit_execution_event(
        "execution_requested",
        "success",
        {"confirm_id": "conf-1", "call_id": "call-1"},
        "req-1",
        "ses-1",
        "alice",
    )

    assert len(audits) == 1
    event = audits[0]
    assert event["event_type"] == "execution_requested"
    assert event["outcome"] == "success"
    assert event["request_id"] == "req-1"
    assert event["session_id"] == "ses-1"
    assert event["subject"] == "alice"
    assert event["details"] == {"confirm_id": "conf-1", "call_id": "call-1"}


# --- recovery factory + read-through state ---


def test_execution_recovery_inert_and_state_read_through_when_disabled():
    """SPEC-063 R-2a: disabled admission yields no store; ``_recovery`` /
    ``_recovery_built`` stay readable on the kernel and never flip."""
    kernel = AgentKernel(settings=RuntimeSettings(api_key=None))
    assert kernel.settings.execution_admission_enabled is False
    assert kernel._execution_recovery() is None
    assert kernel._execution_recovery() is None
    assert kernel._recovery_built is False
    assert kernel._recovery is None


def test_execution_recovery_builds_caches_and_reads_through_when_enabled():
    kernel = AgentKernel(
        settings=RuntimeSettings(
            api_key=None,
            execution_signing_key="signing-key-1",
            execution_admission_enabled=True,
            execution_state_db_url="postgres://agent@ledger:5432/exec",
            execution_admission_epoch="epoch-7",
        )
    )
    recovery = kernel._execution_recovery()
    assert isinstance(recovery, ExecutionRecovery)
    # Cached: a second call returns the same instance, built once.
    assert kernel._execution_recovery() is recovery
    assert kernel._recovery_built is True
    assert kernel._recovery is recovery


# --- durable run identity + guard ---


def test_resolve_run_id_inherits_mints_and_fails_closed():
    kernel = AgentKernel(settings=RuntimeSettings(api_key=None))

    # A reused flow authority inherits its originating run without minting.
    inheriting = _FakeRunRecovery()
    assert (
        kernel._resolve_run_id(
            inheriting, "ses-1", "alice", flow_approval=SimpleNamespace(run_id="run-origin")
        )
        == "run-origin"
    )
    assert inheriting.create_calls == []

    # A new human root turn mints one via the ledger.
    minting = _FakeRunRecovery(run_id="run-new")
    assert kernel._resolve_run_id(minting, "ses-1", "alice") == "run-new"
    assert minting.create_calls == [("ses-1", "alice")]

    # A failed mint yields no identity: the lane fails closed, never re-mints.
    failing = _FakeRunRecovery(raise_on_create=ProtocolError("store_unavailable"))
    assert kernel._resolve_run_id(failing, "ses-1", "alice") is None


def test_bind_guard_carries_the_resolved_run_identity():
    kernel = AgentKernel(settings=RuntimeSettings(api_key=None))
    guard = kernel._bind_guard(_FakeRunRecovery(), "run-1", "ses-1", "alice")
    assert isinstance(guard, RunGuard)
    assert guard.run_id == "run-1"
    assert guard.identity.session_id == "ses-1"
    assert guard.identity.owner_user_id == "alice"


# --- per-action signing site (_prepare_executions) ---


def test_prepare_executions_denial_constructs_nothing(monkeypatch):
    audits = _capture_audits(monkeypatch)
    kernel = _kernel()
    pending = _register("ses-deny", ToolCallBlock(id="call-1", name="k8s.restart_service", input="{}"))

    requests, rejection = kernel._prepare_executions(
        pending, "bob-approver", False, "req-9", "ses-deny"
    )

    assert requests == {}
    assert rejection is None
    assert audits == []


def test_prepare_executions_missing_key_rejects_batch_and_audits_deny(monkeypatch):
    audits = _capture_audits(monkeypatch)
    kernel = _kernel(execution_signing_key=None)
    pending = _register(
        "ses-nokey", ToolCallBlock(id="call-1", name="k8s.restart_service", input='{"namespace": "ops"}')
    )

    requests, rejection = kernel._prepare_executions(
        pending, "bob-approver", True, "req-9", "ses-nokey"
    )

    assert requests == {}
    assert rejection == REASON_SIGNING_UNAVAILABLE
    assert [a["event_type"] for a in audits] == ["execution_rejected"]
    assert audits[0]["outcome"] == "deny"
    assert audits[0]["details"]["call_id"] == "call-1"
    assert audits[0]["details"]["reason"] == REASON_SIGNING_UNAVAILABLE


def test_prepare_executions_routes_emit_and_persist_back_through_kernel(monkeypatch):
    """The signed batch must call ``_emit_execution_event`` and
    ``_persist_execution_request`` *through the kernel instance*, so an
    instance-level patch stays authoritative after the move (the dispatcher
    routes sibling calls back via ``self._kernel``)."""
    kernel = _kernel()
    emitted: list = []
    persisted: list = []
    monkeypatch.setattr(
        kernel, "_emit_execution_event", lambda *a, **k: emitted.append(a)
    )
    monkeypatch.setattr(
        kernel, "_persist_execution_request", lambda req: persisted.append(req)
    )
    pending = _register(
        "ses-route", ToolCallBlock(id="call-1", name="k8s.restart_service", input='{"namespace": "ops"}')
    )

    requests, rejection = kernel._prepare_executions(
        pending, "bob-approver", True, "req-9", "ses-route"
    )

    assert rejection is None
    assert set(requests) == {"call-1"}
    # One durable write and one execution_requested audit, both via the kernel.
    assert len(persisted) == 1
    assert persisted[0]["call_id"] == "call-1"
    assert [call[0] for call in emitted] == ["execution_requested"]


def test_abort_after_step_one_keeps_one_execution_requested_and_durable_request(
    monkeypatch,
):
    """SPEC-081 R-6 (the abort-side of the R-3 composite-approval guard).

    Step 1 passes through the real signing/request-persistence seam, while the
    chain uses mocked post-execution state. Aborting step 2 leaves exactly one
    execution_requested event and one stored request. This does not execute a
    worker or persist a completed receipt; the separate execution-runtime
    test_plan_per_step_approval_preserves_completed_receipt covers that proof.
    """
    kernel = _kernel()
    audits = _capture_audits(monkeypatch)
    session = "ses-abort-step1"

    # Step 1 parks as a real signable mutating confirmation, correlated to a
    # two-step plan cursor parked on step 1 (R-2/R-4).
    step1 = _register(
        session,
        ToolCallBlock(
            id="call-1", name="k8s.restart_deploy", input='{"namespace": "ops"}'
        ),
    )
    PLAN_REGISTRY.start(
        session, plan=_two_step_plan(), profile=get_profile("k8s-pod-degradation"),
        goal="fix checkout", parked_step_index=1,
    )
    PLAN_REGISTRY.set_parked_step(session, 1, confirm_id=step1.confirm_id)

    # Sign step 1 -> one execution_requested and one stored request, not a receipt.
    requests, rejection = kernel._prepare_executions(
        step1, "bob-approver", True, "req-1", session
    )
    assert rejection is None
    assert set(requests) == {"call-1"}
    assert [event["event_type"] for event in audits] == ["execution_requested"]
    assert len(EXECUTION_RECORD_STORE.load_for_session(session)) == 1

    # Mock the post-execution check to exercise step-2 staging independently of
    # worker execution. The chain only parks; it does not sign or dispatch.
    from test_conversational_remediation import _fake_discover
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", _fake_discover)
    chain_kernel = ChainingFakeKernel(_conv_settings(remediation_plan_freeform_enabled=True), postcondition_met=True)
    staged = asyncio.run(
        chain_next_plan_step(
            chain_kernel, session_id=session, user_name="alice", bearer_token="tok",
            model_id=None, executed_confirm_id=step1.confirm_id, decision="approve",
        )
    )
    assert staged.kind == "staged"
    assert chain_kernel.dispatches == []
    # Staging step 2 emitted no execution event and wrote no receipt.
    assert [event["event_type"] for event in audits] == ["execution_requested"]
    assert len(EXECUTION_RECORD_STORE.load_for_session(session)) == 1

    # Operator aborts at step 2 (deny) -> the plan clears, nothing further stages
    # or dispatches, and the signed seam is never re-entered.
    step2_confirm_id = staged.frame["confirm_id"]
    abort = asyncio.run(
        chain_next_plan_step(
            chain_kernel, session_id=session, user_name="alice", bearer_token="tok",
            model_id=None, executed_confirm_id=step2_confirm_id, decision="deny",
        )
    )
    assert abort.kind == "none"
    assert chain_kernel.dispatches == []
    assert PLAN_REGISTRY.get(session) is None

    # Pin the evidence boundary: one request remains; no completed receipt exists.
    assert [event["event_type"] for event in audits] == ["execution_requested"]
    records = EXECUTION_RECORD_STORE.load_for_session(session)
    assert len(records) == 1
    assert records[0]["status"] == "requested"
    assert records[0]["receipt"] is None
    PLAN_REGISTRY.clear(session)


class TestPlanApprovalGuard:
    """SPEC-081 R-3: an SDK proposal cannot widen one reviewed plan step."""

    @pytest.fixture(autouse=True)
    def isolate(self):
        CONFIRMATION_REGISTRY._by_session.clear()
        PLAN_REGISTRY._by_session.clear()
        yield
        CONFIRMATION_REGISTRY._by_session.clear()
        PLAN_REGISTRY._by_session.clear()

    @pytest.mark.parametrize("proposal", ["batch", "empty", "tool", "arguments", "unscheduled",
                                          "missing-plan", "stale-plan", "skip-step", "invalid-json"])
    def test_invalid_plan_park_is_rejected_before_any_card(self, proposal):
        from agentscope.event import RequireUserConfirmEvent
        from agent_service.services.confirmation_records import CONFIRMATION_RECORD_STORE
        from agent_service.services.plan_context import PlanStepContext, plan_step_scope

        session = f"plan-guard-{proposal}"
        plan = _two_step_plan()
        PLAN_REGISTRY.start(session, plan=plan, profile=get_profile("k8s-pod-degradation"),
                            goal="fix checkout", parked_step_index=1)
        step = plan.steps[0]
        call = ToolCallBlock(id="first", name=step.tool_name, input=json.dumps(step.arguments))
        calls = [call]
        if proposal == "batch":
            calls.append(ToolCallBlock(id="second", name=plan.steps[1].tool_name, input="{}"))
        elif proposal == "empty":
            calls = []
        elif proposal == "tool":
            call.name = plan.steps[1].tool_name
        elif proposal == "arguments":
            call.input = '{"namespace":"other"}'
        elif proposal == "invalid-json":
            call.input = "invalid"
        elif proposal == "missing-plan":
            PLAN_REGISTRY.clear(session)
        context = (None if proposal == "unscheduled" else
                   PlanStepContext("stale" if proposal == "stale-plan" else plan.plan_id,
                                   2 if proposal == "skip-step" else 1, 2, plan.summary))
        with plan_step_scope(context), pytest.raises(ValueError, match="plan step"):
            _kernel()._build_confirmation_frame(
                RequireUserConfirmEvent(reply_id="reply", tool_calls=calls), session, "alice")
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert CONFIRMATION_RECORD_STORE.load_for_session(session) == []
        assert EXECUTION_RECORD_STORE.load_for_session(session) == []

    @pytest.mark.parametrize("index", [1, 2])
    def test_exact_scheduled_step_parks_one_action_with_canonical_tool_name(self, index):
        from agentscope.event import RequireUserConfirmEvent
        from agent_service.services.plan_context import PlanStepContext, plan_step_scope

        session = f"plan-valid-{index}"
        plan = _two_step_plan()
        active = PLAN_REGISTRY.start(session, plan=plan, profile=get_profile("k8s-pod-degradation"),
                                     goal="fix checkout")
        if index == 2:
            active.parked_confirm_id = "completed-step-1"
        step = plan.steps[index - 1]
        name = step.tool_name.replace(".", "_")
        toolkit = SimpleNamespace(tool_groups=[SimpleNamespace(tools=[SimpleNamespace(
            name=name, gateway_tool_name=step.tool_name, gateway_risk_level="write")])])
        with plan_step_scope(PlanStepContext(plan.plan_id, index, 2, plan.summary)):
            frame = _kernel()._build_confirmation_frame(RequireUserConfirmEvent(
                reply_id="reply", tool_calls=[ToolCallBlock(id="call", name=name,
                                                            input=json.dumps(step.arguments))]),
                session, "alice", toolkit)
        assert frame["approval_kind"] == "action"
        assert frame["step_index"] == index
        assert len(frame["pending_calls"]) == 1
        assert frame["pending_calls"][0]["tool_name"] == step.tool_name
        assert EXECUTION_RECORD_STORE.load_for_session(session) == []

    def test_sdk_repark_cannot_bypass_chain_and_clears_cursor(self, monkeypatch):
        from agentscope.event import RequireUserConfirmEvent
        from test_hitl_confirmations import FakeAgent, _patch_agent

        session = "plan-unscheduled-resume"
        kernel = _kernel()
        plan = _two_step_plan()
        active = PLAN_REGISTRY.start(session, plan=plan, profile=get_profile("k8s-pod-degradation"),
                                     goal="fix checkout")
        pending = _register(session, ToolCallBlock(id="first", name=plan.steps[0].tool_name, input="{}"))
        pending.plan_id = plan.plan_id
        active.parked_confirm_id = pending.confirm_id
        _patch_agent(monkeypatch, kernel, FakeAgent(events=[RequireUserConfirmEvent(
            reply_id="extra", tool_calls=[ToolCallBlock(id="extra", name=plan.steps[1].tool_name, input="{}")])]))
        claimed = CONFIRMATION_REGISTRY.claim(session, pending.confirm_id, 600)

        async def resume():
            return [frame async for frame in kernel.resume_confirmation(
                session, claimed, "approve", "bob", "req", owner_user_name="alice")]

        frames = asyncio.run(resume())
        assert frames[-1]["type"] == "error"
        assert all(f.get("type") != "confirmation_request" for f in frames)
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        assert len(EXECUTION_RECORD_STORE.load_for_session(session)) == 1

    @pytest.mark.parametrize("status,digest_match", [
        ("requested", None), ("failed", True), ("timeout", True),
        ("unknown", True), ("succeeded", False),
    ])
    def test_sdk_terminal_without_completed_matching_receipt_clears_plan(self, monkeypatch, status, digest_match):
        from test_hitl_confirmations import FakeAgent, _patch_agent

        kernel = _kernel()
        session = f"plan-incomplete-{status}"
        plan = _two_step_plan()
        active = PLAN_REGISTRY.start(session, plan=plan, profile=get_profile("k8s-pod-degradation"),
                                     goal="fix checkout")
        pending = _register(session, ToolCallBlock(id="call", name=plan.steps[0].tool_name, input="{}"))
        pending.plan_id, pending.step_index, pending.step_count = plan.plan_id, 1, 2
        active.parked_confirm_id = pending.confirm_id
        _patch_agent(monkeypatch, kernel, FakeAgent(events=[{"type": "REPLY_END"}]))
        monkeypatch.setattr(EXECUTION_RECORD_STORE, "load_for_session", lambda _: [{
            "confirm_id": pending.confirm_id, "status": status, "digest_match": digest_match,
            "receipt": {"status": status},
        }])
        events = _capture_audits(monkeypatch)
        claimed = CONFIRMATION_REGISTRY.claim(session, pending.confirm_id, 600)

        async def resume():
            return [f async for f in kernel.resume_confirmation(
                session, claimed, "approve", "bob", "req", owner_user_name="alice")]

        frames = asyncio.run(resume())
        assert frames[-1]["type"] == "error"
        assert PLAN_REGISTRY.get(session) is None
        requested = [e for e in events if e["event_type"] == "execution_requested"]
        assert len(requested) == 1
        assert requested[0]["details"]["plan_id"] == plan.plan_id
        assert requested[0]["details"]["step_index"] == 1
        assert requested[0]["agent_role"] == "executor"
        assert not any(f.get("type") == "confirmation_request" for f in frames)

    @pytest.mark.parametrize("mode", ["absent", "projection", "failed", "stopped", "original"])
    def test_durable_plan_requires_in_lane_original_not_recovery(self, monkeypatch, mode):
        from test_hitl_confirmations import FakeAgent, _patch_agent
        from agent_service.services.execution_protocol import VerifiedOriginal, _ORIGINAL_AUTHORITY
        from agent_service.tools.gateway_tools import EXECUTION_AUDIT_CONTEXT

        kernel = _kernel()
        session = f"plan-original-{mode}"
        plan = _two_step_plan()
        active = PLAN_REGISTRY.start(session, plan=plan, profile=get_profile("k8s-pod-degradation"), goal="fix")
        pending = _register(session, ToolCallBlock(id="call", name=plan.steps[0].tool_name, input="{}"))
        pending.plan_id, pending.run_id = plan.plan_id, "run-test"
        active.parked_confirm_id = pending.confirm_id
        envelope = {"call_id": "call"}
        monkeypatch.setattr(kernel, "_prepare_executions", lambda *a, **k: ({"call": envelope}, None))
        monkeypatch.setattr(kernel, "_execution_recovery", lambda: object())
        monkeypatch.setattr(kernel, "_bind_guard", lambda *a: SimpleNamespace(stopped=lambda: mode == "stopped"))
        monkeypatch.setattr(kernel, "_observe_original_step_origin", lambda *a: None)

        class Agent(FakeAgent):
            async def reply_stream(self, inputs):
                if mode != "absent":
                    payload = {"result": {"status": "error" if mode == "failed" else "success"}}
                    original = (payload if mode == "projection" else
                                VerifiedOriginal(_ORIGINAL_AUTHORITY, payload, "req", "req"))
                    EXECUTION_AUDIT_CONTEXT.get()["observe_original"](envelope, original, "req")
                yield {"type": "REPLY_END"}

        _patch_agent(monkeypatch, kernel, Agent())
        claimed = CONFIRMATION_REGISTRY.claim(session, pending.confirm_id, 600)

        async def resume():
            return [f async for f in kernel.resume_confirmation(
                session, claimed, "approve", "bob", "req", owner_user_name="alice")]

        frames = asyncio.run(resume())
        assert any(f.get("type") == "error" for f in frames) is (mode != "original")
        assert (PLAN_REGISTRY.get(session) is None) is (mode != "original")

    @pytest.mark.parametrize("plan_scoped", [True, False])
    def test_only_plan_resume_restores_executor_and_withholds_flow_authority(self, monkeypatch, plan_scoped):
        from agent_service.services.agent_role import current_agent_role_value
        from agent_service.services.flow_approvals import FLOW_APPROVALS, FLOW_CONTEXTS
        from test_hitl_confirmations import FakeAgent, _patch_agent

        session = "plan-browser-guard"
        kernel = _kernel()
        observed = []

        class Agent(FakeAgent):
            async def reply_stream(self, inputs):
                observed.append(current_agent_role_value())
                await asyncio.sleep(0)
                observed.append(current_agent_role_value())
                yield {"type": "REPLY_END"}

        _patch_agent(monkeypatch, kernel, Agent())
        FLOW_CONTEXTS.record(session, {"skill_id": "sample", "origin": "https://admin.test",
                                       "title": "Browser flow", "risk_class": "write"})
        pending = _register(session, ToolCallBlock(id="browser", name="web.click", input='{"ref":1}'))
        pending.plan_id = "plan-browser" if plan_scoped else None
        pending.browser_flow = FLOW_CONTEXTS.get(session).summary()
        pending.staged_by_role = "executor"
        claimed = CONFIRMATION_REGISTRY.claim(session, pending.confirm_id, 600)

        async def resume():
            before = current_agent_role_value()
            frames = [f async for f in kernel.resume_confirmation(
                session, claimed, "approve", "bob-approver", "req", owner_user_name="alice")]
            assert current_agent_role_value() == before
            return frames

        try:
            frames = asyncio.run(resume())
            assert frames[0]["status"] == "approved"
            assert observed == (["executor", "executor"] if plan_scoped else [None, None])
            assert (FLOW_APPROVALS.get(session) is None) is plan_scoped
        finally:
            FLOW_CONTEXTS.clear(session)
            FLOW_APPROVALS.clear(session)


# --- flow-unlock signing site (_sign_flow_execution) ---


def test_sign_flow_execution_refuses_a_non_browser_write():
    """SPEC-055 R-5: the signer enforces its own "one browser write" scope
    ahead of every side effect, so a non-browser name parks (returns None)."""
    kernel = _kernel()
    tool_call = ToolCallBlock(id="call-infra", name="k8s.restart_service", input="{}")
    assert kernel._sign_flow_execution(tool_call, "k8s.restart_service") is None


# --- receipt timing helper ---


def test_execution_duration_ms_computes_whole_ms_and_zero_on_bad_input():
    kernel = _kernel()
    started = datetime.now(timezone.utc) - timedelta(seconds=2)
    request = {"requested_at": started.strftime("%Y-%m-%dT%H:%M:%SZ")}
    duration = kernel._execution_duration_ms(request)
    assert isinstance(duration, int)
    assert 0 <= duration < 60_000

    # Missing / malformed timestamps degrade to 0, never raise.
    assert kernel._execution_duration_ms({}) == 0
    assert kernel._execution_duration_ms({"requested_at": "not-a-timestamp"}) == 0
