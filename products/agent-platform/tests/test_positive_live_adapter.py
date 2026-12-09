"""SPEC-083 offline proofs for the positive-acceptance budget transport.

Three layers, all offline (no provider, no network, no mutation execution):

1. ``ProviderBudgetLease`` / ``BudgetedChatModel`` unit proofs: atomic
   request/token/deadline refusal BEFORE I/O, fail-closed reconciliation
   poisoning, SDK retry pinning, blocking/streaming/structured accounting.
2. ``LivePositiveAdapter`` driven through ``run_positive`` against the REAL
   in-process agent app (real routes, parks, signing seams, durable record
   store) with a scripted agent at the model boundary and captured audit
   events served back through the injected audit-client factory — the same
   fixture posture as the SPEC-081/083 route proofs. This proves the
   transport's acceptance/cleanup logic, NOT live provider acceptance.
3. CLI authorization-file gate: default-blocked, strict pre-I/O parsing,
   token-source requirements.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

E2E_DIR = Path(__file__).resolve().parents[3] / "shared" / "platform-ops" / "e2e"
sys.path.insert(0, str(E2E_DIR))

from provider_budget import (  # noqa: E402
    BudgetExceeded,
    BudgetedChatModel,
    ProviderBudgetLease,
    estimate_input_tokens,
)
import positive_composition as pc  # noqa: E402
from positive_live_adapter import LivePositiveAdapter  # noqa: E402


def _usage(input_tokens=10, output_tokens=5):
    return SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens)


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


# --- 1. lease enforcement -------------------------------------------------


def test_lease_rejects_missing_budgets():
    for args in ((0, 100, 10), (1, 0, 10), (1, 100, 0), (-1, 100, 10),
                 (1.5, 100, 10), (1, 100, -5)):
        with pytest.raises(BudgetExceeded) as err:
            ProviderBudgetLease(*args)
        assert err.value.code == "budget_missing"


def test_lease_request_cap_refuses_before_io():
    lease = ProviderBudgetLease(2, 10000, 60)
    lease.reserve(10)
    lease.reserve(10)
    with pytest.raises(BudgetExceeded) as err:
        lease.reserve(10)
    assert err.value.code == "request_budget_exceeded"
    assert lease.requests == 2


def test_lease_token_reservation_cap_refuses_before_io():
    lease = ProviderBudgetLease(10, 100, 60)
    lease.reserve(60)
    with pytest.raises(BudgetExceeded) as err:
        lease.reserve(50)
    assert err.value.code == "token_budget_exceeded"
    # The refused call never consumed a request slot.
    assert lease.requests == 1


def test_lease_reconcile_replaces_reservation_with_actuals():
    lease = ProviderBudgetLease(10, 100, 60)
    reserved = lease.reserve(80)
    lease.reconcile(reserved, _usage(30, 20))
    assert lease.reserved_tokens == 0
    assert lease.actual_tokens == 50
    # Actuals freed headroom: a second call that the reservation cap would
    # have refused now fits under the cumulative actual cap.
    lease.reserve(90)


def test_lease_missing_usage_poisons_fail_closed():
    lease = ProviderBudgetLease(10, 10000, 60)
    reserved = lease.reserve(100)
    lease.reconcile(reserved, None)
    assert lease.poisoned == "usage_unaccounted"
    with pytest.raises(BudgetExceeded) as err:
        lease.reserve(1)
    assert err.value.code == "usage_unaccounted"


def test_lease_usage_above_reservation_poisons():
    lease = ProviderBudgetLease(10, 10000, 60)
    reserved = lease.reserve(10)
    lease.reconcile(reserved, _usage(50, 50))
    assert lease.poisoned == "usage_above_reservation"
    with pytest.raises(BudgetExceeded):
        lease.reserve(1)


def test_lease_cumulative_actuals_above_cap_poisons():
    lease = ProviderBudgetLease(10, 100, 60)
    for _ in range(2):
        reserved = lease.reserve(60)
        lease.reconcile(reserved, _usage(30, 30))
    assert lease.actual_tokens == 120
    assert lease.poisoned == "token_budget_exceeded"
    with pytest.raises(BudgetExceeded):
        lease.reserve(1)


def test_lease_deadline_refuses_new_calls_and_mid_stream():
    clock = _Clock()
    lease = ProviderBudgetLease(10, 10000, 30, clock=clock)
    lease.reserve(10)
    clock.now += 31
    with pytest.raises(BudgetExceeded) as err:
        lease.reserve(10)
    assert err.value.code == "deadline_exceeded"
    with pytest.raises(BudgetExceeded):
        lease.check_deadline()


def test_lease_closed_refuses_and_release_returns_reservation():
    lease = ProviderBudgetLease(10, 100, 60)
    reserved = lease.reserve(60)
    lease.release(reserved)
    assert lease.reserved_tokens == 0
    assert lease.poisoned is None
    lease.close()
    with pytest.raises(BudgetExceeded) as err:
        lease.reserve(1)
    assert err.value.code == "lease_closed"


def test_lease_concurrent_reservations_never_overshoot_request_cap():
    lease = ProviderBudgetLease(5, 100000, 60)
    granted, refused = [], []
    barrier = threading.Barrier(10)

    def attempt():
        barrier.wait()
        try:
            granted.append(lease.reserve(10))
        except BudgetExceeded as exc:
            refused.append(exc.code)

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(granted) == 5
    assert refused == ["request_budget_exceeded"] * 5
    assert lease.requests == 5


# --- 2. model wrapper accounting ------------------------------------------


class _FakeInner:
    """Duck-typed chat model: blocking, streaming and structured surfaces."""

    def __init__(self, usage=None, stream=False, error=None, max_tokens=None):
        self.max_retries = 3  # the SDK default the wrapper must pin to 0
        self.parameters = SimpleNamespace(max_tokens=max_tokens)
        self.calls = 0
        self._usage = usage
        self._stream = stream
        self._error = error

    async def __call__(self, messages, tools=None, tool_choice=None, **kwargs):
        self.calls += 1
        if self._error is not None:
            raise self._error
        if self._stream:
            return self._chunks()
        return SimpleNamespace(content="ok", usage=self._usage)

    async def _chunks(self):
        yield SimpleNamespace(content="part", usage=None)
        yield SimpleNamespace(content="", usage=self._usage)

    async def generate_structured_output(self, messages, **kwargs):
        self.calls += 1
        if self._error is not None:
            raise self._error
        return SimpleNamespace(structured={"ok": True}, usage=self._usage)


def test_wrapper_pins_sdk_retries_to_zero_and_delegates():
    inner = _FakeInner(usage=_usage())
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)
    assert inner.max_retries == 0
    assert wrapped.parameters is inner.parameters
    with pytest.raises(BudgetExceeded) as err:
        BudgetedChatModel(SimpleNamespace(), lease)
    assert err.value.code == "retry_policy_unsupported"


def test_wrapper_blocking_call_accounts_actuals():
    inner = _FakeInner(usage=_usage(10, 5))
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)
    result = asyncio.run(wrapped([{"content": "hello"}]))
    assert result.content == "ok"
    assert lease.requests == 1
    assert lease.actual_tokens == 15
    assert lease.reserved_tokens == 0
    assert lease.poisoned is None


def test_wrapper_blocking_missing_usage_poisons():
    inner = _FakeInner(usage=None)
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)
    asyncio.run(wrapped([{"content": "hello"}]))
    assert lease.poisoned == "usage_unaccounted"


def test_wrapper_error_releases_reservation_without_poison():
    inner = _FakeInner(error=RuntimeError("provider down"))
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)
    with pytest.raises(RuntimeError):
        asyncio.run(wrapped([{"content": "hello"}]))
    assert lease.reserved_tokens == 0
    assert lease.poisoned is None
    # A failed attempt still consumed its request slot: no free retries.
    assert lease.requests == 1


def test_wrapper_stream_reconciles_on_exhaustion():
    inner = _FakeInner(usage=_usage(20, 8), stream=True)
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)

    async def drive():
        stream = await wrapped([{"content": "hello"}])
        return [chunk async for chunk in stream]

    chunks = asyncio.run(drive())
    assert len(chunks) == 2
    assert lease.actual_tokens == 28
    assert lease.reserved_tokens == 0
    assert lease.poisoned is None


def test_wrapper_stream_closed_early_poisons_unaccounted():
    inner = _FakeInner(usage=_usage(20, 8), stream=True)
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)

    async def drive():
        stream = await wrapped([{"content": "hello"}])
        async for _ in stream:
            await stream.aclose()  # close before the usage chunk arrives
            break

    asyncio.run(drive())
    assert lease.poisoned == "usage_unaccounted"
    with pytest.raises(BudgetExceeded):
        lease.reserve(1)


def test_wrapper_stream_deadline_checked_per_chunk():
    clock = _Clock()
    inner = _FakeInner(usage=_usage(), stream=True)
    lease = ProviderBudgetLease(10, 100000, 30, clock=clock)
    wrapped = BudgetedChatModel(inner, lease)

    async def drive():
        stream = await wrapped([{"content": "hello"}])
        async for _ in stream:
            clock.now += 31  # deadline passes mid-stream
        return None

    with pytest.raises(BudgetExceeded) as err:
        asyncio.run(drive())
    assert err.value.code == "deadline_exceeded"


def test_wrapper_structured_output_accounts_actuals():
    inner = _FakeInner(usage=_usage(12, 6))
    lease = ProviderBudgetLease(10, 100000, 60)
    wrapped = BudgetedChatModel(inner, lease)
    result = asyncio.run(wrapped.generate_structured_output([{"content": "classify"}]))
    assert result.structured == {"ok": True}
    assert lease.actual_tokens == 18
    assert lease.poisoned is None


def test_wrapper_reservation_uses_configured_max_output():
    inner = _FakeInner(usage=_usage(1, 1), max_tokens=8)
    lease = ProviderBudgetLease(10, 100, 60)
    wrapped = BudgetedChatModel(inner, lease)
    # A tiny token cap that the 4096 fallback would overshoot: the wrapper
    # must reserve the configured max_tokens, not the fallback ceiling.
    asyncio.run(wrapped([{"content": "x"}]))
    assert lease.poisoned is None
    assert lease.actual_tokens == 2


def test_estimate_input_tokens_bounds_messages_and_tools():
    messages = [SimpleNamespace(content="abcd"), {"content": "efgh"}]
    tools = [{"name": "k8s.delete_pod"}]
    estimate = estimate_input_tokens(messages, tools)
    assert estimate >= 2 * 16  # per-message framing overhead
    assert estimate_input_tokens(None) == 0
    assert estimate > estimate_input_tokens(messages)


# --- 3. adapter end-to-end against the real app ----------------------------

STAGEABLE = "k8s-pod-degradation"


def _adapter_fixture(monkeypatch, scenarios):
    """Real routes/kernel/parks; scripted agent; captured audit trail.

    Mirrors the SPEC-081/083 real-route fixture: the model boundary is
    scripted (no provider), discovery is patched at both seams, and audit
    events are captured then served back through the adapter's injected
    audit-client factory exactly like the durable query API would.
    """
    from uuid import uuid4

    from agentscope.event import RequireUserConfirmEvent, UserConfirmResultEvent
    from agentscope.message import ToolCallBlock
    from agentscope.permission import PermissionBehavior
    from fastapi.testclient import TestClient

    from agent_service.api.v2 import routes
    from agent_service.app import create_app
    from agent_service.runtime_kernel import AgentKernel
    from agent_service.runtime_settings import RuntimeSettings
    from agent_service.services.agent_role import current_agent_role_value
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
    from agent_service.services.kernel_middleware import GatewayPermissionMiddleware
    from agent_service.services.plan_context import current_plan_step
    from agent_service.tools.gateway_tools import EXECUTION_REQUESTS
    from test_schema_guided_composition import POD_SCHEMA

    kernel = AgentKernel(settings=RuntimeSettings(
        api_key="fixture", tool_gateway_url="http://gateway.invalid",
        remediation_plan_freeform_enabled=True, execution_signing_key="fixture-key",
        execution_admission_enabled=False, target_authorization_enabled=False,
        audit_service_url="http://audit.invalid",
    ))
    tool_name = "k8s.delete_pod"
    tool = SimpleNamespace(name=tool_name.replace(".", "_"), gateway_tool_name=tool_name,
                           gateway_risk_level="write", is_read_only=False)
    permission = GatewayPermissionMiddleware(flow_signer=kernel._sign_flow_execution)
    audits, staged, execution_attempts = [], [], []
    state = {"candidates": list(scenarios[0])}

    class UserMessage:
        def __init__(self, name, content):
            self.name, self.content = name, content

    class ScriptedAgent:
        toolkit = SimpleNamespace(tool_groups=[SimpleNamespace(tools=[tool])])

        async def reply(self, inputs, structured_schema=None):
            properties = (structured_schema or {}).get("properties", {})
            structured = None
            if "steps" in properties:
                structured = {"steps": [
                    dict(candidate, intent="Replace the evidenced unhealthy pod",
                         expected_postcondition=(
                             "Within fixture, the evidenced controller's replacement "
                             "is Ready and service health recovers."))
                    for candidate in state["candidates"]]}
            evidence = "Synthetic read evidence: " + "; ".join(
                f"fixture/{candidate['arguments']['name']} is unhealthy, owned by "
                f"fixture-controller-{i}; fixture-service-{i} health is degraded"
                for i, candidate in enumerate(state["candidates"], 1))
            return SimpleNamespace(content=evidence, structured_output=structured)

        async def reply_stream(self, inputs):
            assert current_agent_role_value() == "executor"
            if isinstance(inputs, UserConfirmResultEvent):
                # Deny-only acceptance: the resume terminal never executes.
                for result in inputs.confirm_results:
                    assert not result.confirmed, "acceptance is deny-only"
                assert not EXECUTION_REQUESTS.get()
                yield {"type": "REPLY_END"}
                return
            context = current_plan_step()
            index = context.step_index if context else 1
            staged.append(index)
            candidate = state["candidates"][index - 1]
            call = ToolCallBlock(id=str(uuid4()), name=tool.name,
                                 input=json.dumps(candidate["arguments"]))

            async def unexpected(**kwargs):
                execution_attempts.append(True)
                raise AssertionError("staging must ASK without invoking a mutation")

            decision = await permission.on_check_permission(
                self, {"tool": tool, "tool_call": call}, unexpected)
            assert decision.behavior == PermissionBehavior.ASK
            yield RequireUserConfirmEvent(reply_id=str(uuid4()), tool_calls=[call])

    agent = ScriptedAgent()

    async def ensure(*args, **kwargs):
        return agent, UserMessage, "fixture"

    async def discover(url, bearer_token=None):
        assert bearer_token == "fixture-owner", "never discover as the approver"
        return [{"name": tool_name, "risk_level": "write", "parameters_schema": POD_SCHEMA}]

    monkeypatch.setattr(kernel, "ensure_agent", ensure)
    monkeypatch.setattr(kernel, "_snapshot_state", lambda *a, **k: None)
    monkeypatch.setattr(routes, "get_runtime_kernel", lambda: kernel)
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", discover)
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discover)
    # orchestration imports the emitter locally at call time, so patching
    # the source module covers every emission seam.
    for module in ("agent_service.runtime_kernel", "agent_service.services.audit_emitter"):
        monkeypatch.setattr(module + ".emit_audit_event",
                            lambda settings, event: audits.append(event))

    class _AuditResponse:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class _AuditClient:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path, params=None):
            assert path == "/api/v1/audit/events"
            events = [event for event in audits
                      if event["event_type"] == (params or {}).get("event_type")]
            return _AuditResponse({"events": events, "next_cursor": None})

    client = TestClient(create_app())
    adapter = LivePositiveAdapter(
        kernel, requester_user="alice", requester_token="fixture-owner",
        approver_user="bob", approver_token="fixture-approver",
        assessor=lambda proposal, preflight: True,
        audit_client_factory=_AuditClient, client_factory=lambda: client)
    return adapter, kernel, audits, staged, execution_attempts, state, client


def _authorization(scenarios):
    return pc.Authorization("offline-fixture", "dashscope", "qwen-plus",
                            40, 1000000, 600, scenarios, "deny/dispose/delete")


@pytest.mark.parametrize("scenario_sizes", [(1,), (2,), (1, 2)])
def test_adapter_run_positive_real_routes_deny_only(monkeypatch, scenario_sizes):
    scenarios = tuple(
        tuple({"tool_name": "k8s.delete_pod",
               "arguments": {"name": f"fixture-pod-{i}", "namespace": "fixture"}}
              for i in range(1, size + 1))
        for size in scenario_sizes)
    # The controller requires exactly the [1, 2] pair; single-size runs use
    # the direct adapter drive below instead.
    if scenario_sizes != (1, 2):
        from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY

        adapter, kernel, audits, staged, attempts, state, client = _adapter_fixture(
            monkeypatch, scenarios)
        authorization = _authorization(scenarios)
        try:
            with adapter.enforced_provider_budget(authorization):
                preflight = adapter.preflight(authorization)
                assert all(preflight.values())
                session = adapter.create_session(authorization)
                state["candidates"] = list(scenarios[0])
                proposal = adapter.compose(session, scenarios[0], authorization)
                assert proposal["source"] == "freeform"
                assert proposal["actions"] == list(scenarios[0])
                if len(scenarios[0]) == 2:
                    assert proposal.get("review_id") and not proposal.get("card")
                    card = adapter.continue_owner_review(session, proposal["review_id"])
                else:
                    assert not proposal.get("review_id")
                    card = proposal["card"]
                assert card["status"] == "pending" and card["calls"] == [scenarios[0][0]]
                adapter.deny(session, card["confirm_id"])
                evidence = adapter.family_evidence(session)
                assert evidence == {"complete": True, "execution_requested": 0,
                                    "execution_completed": 0, "approvals": 0,
                                    "mutation_cards": 1, "pending": 0}
                adapter.dispose_and_delete(session)
            assert attempts == []
            assert not any(event["event_type"] in ("execution_requested", "execution_completed")
                           for event in audits)
        finally:
            CONFIRMATION_REGISTRY._by_session.clear()
            PLAN_REGISTRY._by_session.clear()
            client.close()
        return

    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY

    adapter, kernel, audits, staged, attempts, state, client = _adapter_fixture(
        monkeypatch, scenarios)
    authorization = _authorization(scenarios)

    original_compose = adapter.compose

    def compose(session, expected, auth):
        state["candidates"] = list(expected)
        return original_compose(session, expected, auth)

    adapter.compose = compose
    try:
        proofs = pc.run_positive(adapter, authorization)
        assert [proof["steps"] for proof in proofs] == [1, 2]
        assert [proof["owner_review"] for proof in proofs] == [False, True]
        assert all(proof["denied"] and proof["execution_requested"] == 0
                   for proof in proofs)
        assert attempts == []
        assert staged == [1, 1], "only step 1 of each plan ever stages"
        assert not any(event["event_type"] in ("execution_requested", "execution_completed")
                       for event in audits)
        assert CONFIRMATION_REGISTRY._by_session == {}
        assert PLAN_REGISTRY._by_session == {}
    finally:
        CONFIRMATION_REGISTRY._by_session.clear()
        PLAN_REGISTRY._by_session.clear()
        client.close()


def test_adapter_budget_wraps_every_model_build_and_restores(monkeypatch):
    scenarios = (({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},),) * 1
    adapter, kernel, *_rest, client = _adapter_fixture(monkeypatch, scenarios)
    authorization = _authorization(scenarios + (scenarios[0] + scenarios[0],))
    resolver = kernel._model_resolver
    original = resolver.build_model
    built = []

    def fake_build(model_id=None):
        inner = _FakeInner(usage=_usage())
        built.append(inner)
        return inner

    resolver.build_model = fake_build
    try:
        with adapter.enforced_provider_budget(authorization) as lease:
            wrapped = resolver.build_model()
            assert isinstance(wrapped, BudgetedChatModel)
            assert built[-1].max_retries == 0
            asyncio.run(wrapped([{"content": "hello"}]))
            assert lease.requests == 1
            assert lease.actual_tokens == 15
        assert resolver.build_model is fake_build
        with pytest.raises(BudgetExceeded) as err:
            lease.reserve(1)
        assert err.value.code == "lease_closed"
    finally:
        resolver.build_model = original
        client.close()


def test_adapter_refuses_nonzero_agent_retry_policy(monkeypatch):
    scenarios = (({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},),
                 ({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},
                  {"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-2", "namespace": "fixture"}}))
    adapter, kernel, *_rest, client = _adapter_fixture(monkeypatch, scenarios)
    from dataclasses import replace
    monkeypatch.setattr(kernel, "settings", replace(kernel.settings, model_max_retries=1))
    try:
        with pytest.raises(pc.Blocked) as err:
            with adapter.enforced_provider_budget(_authorization(scenarios)):
                pass
        assert str(err.value) == "retry_policy_unsupported"
    finally:
        client.close()


def test_adapter_without_assessor_cannot_pass_postcondition_gate(monkeypatch):
    scenarios = (({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},),
                 ({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},
                  {"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-2", "namespace": "fixture"}}))
    adapter, kernel, *_rest, client = _adapter_fixture(monkeypatch, scenarios)
    adapter._assessor = None
    try:
        assert adapter.review_postconditions({}, {}) is False
    finally:
        client.close()


def test_adapter_audit_unavailable_blocks_fail_closed(monkeypatch):
    scenarios = (({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},),
                 ({"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},
                  {"tool_name": "k8s.delete_pod",
                   "arguments": {"name": "fixture-pod-2", "namespace": "fixture"}}))
    adapter, kernel, *_rest, client = _adapter_fixture(monkeypatch, scenarios)
    from dataclasses import replace
    monkeypatch.setattr(kernel, "settings", replace(kernel.settings, audit_service_url=None))
    try:
        with pytest.raises(pc.Blocked) as err:
            adapter._audit_client()
        assert str(err.value) == "audit_unavailable"
    finally:
        client.close()


# --- 4. CLI authorization-file gate ----------------------------------------


def _authorization_file(tmp_path, **overrides):
    raw = {
        "environment": "staging", "provider": "dashscope", "model": "qwen-plus",
        "max_requests": 20, "max_tokens": 100000, "seconds": 600,
        "scenarios": [
            [{"tool_name": "k8s.delete_pod",
              "arguments": {"name": "p1", "namespace": "fixture"}}],
            [{"tool_name": "k8s.delete_pod",
              "arguments": {"name": "p1", "namespace": "fixture"}},
             {"tool_name": "k8s.delete_pod",
              "arguments": {"name": "p2", "namespace": "fixture"}}],
        ],
        "cleanup": "deny/dispose/delete",
        "requester_user": "alice", "requester_token_env": "SPEC083_REQUESTER_TOKEN",
        "approver_user": "bob", "approver_token_env": "SPEC083_APPROVER_TOKEN",
    }
    raw.update(overrides)
    path = tmp_path / "authorization.json"
    path.write_text(json.dumps(raw))
    return str(path)


def test_cli_default_remains_blocked_before_io(monkeypatch):
    monkeypatch.setenv("SPEC083_REQUESTER_TOKEN", "x")
    with pytest.raises(SystemExit, match="POSITIVE_COMPOSITION_BLOCKED"):
        pc.main([])
    with pytest.raises(SystemExit, match="POSITIVE_COMPOSITION_BLOCKED"):
        pc.main(["--force"])


def test_cli_malformed_authorization_blocks_pre_io(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", str(bad)])
    assert str(err.value) == "authorization_unreadable"
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", str(tmp_path / "missing.json")])
    assert str(err.value) == "authorization_unreadable"
    path = _authorization_file(tmp_path, unknown_key=True)
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", path])
    assert str(err.value) == "authorization_invalid"
    path = _authorization_file(tmp_path, retries=2)
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", path])
    assert str(err.value) == "retry_policy_unsupported"
    path = _authorization_file(tmp_path, max_tokens=0)
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", path])
    assert str(err.value) == "budget_missing"
    path = _authorization_file(tmp_path, scenarios=[[], []])
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", path])
    assert str(err.value) == "both_scenarios_required"


def test_cli_requires_distinct_token_sources_before_adapter_import(tmp_path, monkeypatch):
    path = _authorization_file(tmp_path)
    monkeypatch.delenv("SPEC083_REQUESTER_TOKEN", raising=False)
    monkeypatch.delenv("SPEC083_APPROVER_TOKEN", raising=False)
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", path])
    assert str(err.value) == "authorization_missing"
    monkeypatch.setenv("SPEC083_REQUESTER_TOKEN", "same")
    monkeypatch.setenv("SPEC083_APPROVER_TOKEN", "same")
    with pytest.raises(pc.Blocked) as err:
        pc.main(["--authorization", path])
    assert str(err.value) == "preflight_distinct_approver"


def test_authorization_file_parses_to_exact_scenarios(tmp_path):
    path = _authorization_file(tmp_path)
    authorization, raw = pc._load_authorization(path)
    assert authorization.provider == "dashscope"
    assert authorization.retries == 0
    assert [len(s) for s in authorization.scenarios] == [1, 2]
    assert authorization.scenarios[0][0] == {
        "tool_name": "k8s.delete_pod",
        "arguments": {"name": "p1", "namespace": "fixture"}}
    assert raw["requester_token_env"] == "SPEC083_REQUESTER_TOKEN"