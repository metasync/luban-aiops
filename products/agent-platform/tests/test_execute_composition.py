"""SPEC-084 offline proofs for the approve-and-execute acceptance harness.

Three layers, all offline (no cluster, no network, no paid call):

1. Authorization cross-rejection: the deny-only loader rejects ANY ``mode``
   field; the execute loader requires ``mode: "execute"`` and enforces the
   same field discipline. CLI gates block before any I/O.
2. Non-billable execution-posture preflight: worker readiness, dispatch
   configuration, deployed-bundle fingerprint match, and the delivered
   tier-2 engine's approver grants — evaluated against the REAL committed
   dev-k8s policy bundle.
3. ``run_execute`` driven against the REAL in-process agent app (real
   routes, parks, signing seams, durable record store, chain/probe seam)
   with a scripted agent at the model boundary and a scripted worker
   handoff double (OQ-5). Real signed dispatch is proven only by the live
   leg; this proves the controller's exactly-once and fail-closed logic.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
E2E_DIR = ROOT / "shared" / "platform-ops" / "e2e"
sys.path.insert(0, str(E2E_DIR))

import execute_composition as ec  # noqa: E402
import positive_composition as pc  # noqa: E402
from positive_live_adapter import LivePositiveAdapter  # noqa: E402

DEV_K8S_BUNDLE = ROOT / "shared/platform-ops/gitops/dev-k8s/base/shared/policy.yaml"


# --- 1. authorization cross-rejection --------------------------------------


def _execute_file(tmp_path, **overrides):
    raw = {
        "mode": "execute",
        "environment": "dev-k8s", "provider": "dashscope", "model": "qwen-plus",
        "max_requests": 60, "max_tokens": 400000, "seconds": 1200,
        "scenarios": [
            [{"tool_name": "k8s.delete_pod",
              "arguments": {"name": "p1", "namespace": "fixture"}}],
            [{"tool_name": "k8s.delete_pod",
              "arguments": {"name": "p1", "namespace": "fixture"}},
             {"tool_name": "k8s.delete_pod",
              "arguments": {"name": "p2", "namespace": "fixture"}}],
        ],
        "cleanup": "dispose/delete/restore",
        "requester_user": "alice", "requester_token_env": "SPEC084_REQUESTER_TOKEN",
        "approver_user": "bob", "approver_token_env": "SPEC084_APPROVER_TOKEN",
    }
    raw.update(overrides)
    path = tmp_path / "execute-authorization.json"
    path.write_text(json.dumps(raw))
    return str(path)


@pytest.mark.parametrize("mode", ["execute", "deny"])
def test_deny_loader_rejects_any_mode_field(tmp_path, mode):
    # The deny-only allowed-field set has no "mode": unknown-field discipline
    # rejects the execute authorization class before any field is trusted.
    path = _execute_file(tmp_path, mode=mode)
    with pytest.raises(pc.Blocked) as err:
        pc._load_authorization(path)
    assert str(err.value) == "authorization_invalid"


@pytest.mark.parametrize("overrides", [
    {"mode": "deny"}, {"mode": "EXECUTE"}, {"mode": True}, {"mode": None},
])
def test_execute_loader_rejects_non_execute_mode(tmp_path, overrides):
    path = _execute_file(tmp_path, **overrides)
    with pytest.raises(pc.Blocked) as err:
        ec._load_execute_authorization(path)
    assert str(err.value) == "authorization_mode_invalid"


def test_execute_loader_rejects_missing_mode(tmp_path):
    raw = json.loads(Path(_execute_file(tmp_path)).read_text())
    del raw["mode"]
    path = tmp_path / "no-mode.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(pc.Blocked) as err:
        ec._load_execute_authorization(str(path))
    assert str(err.value) == "authorization_mode_invalid"
    # The same mode-less file IS a valid deny-only authorization: the two
    # classes are disjoint, never interchangeable.
    authorization, _raw = pc._load_authorization(str(path))
    assert authorization.retries == 0


def test_execute_loader_field_discipline_matches_deny_only(tmp_path):
    cases = [
        ({"unknown_key": True}, "authorization_invalid"),
        ({"retries": 2}, "retry_policy_unsupported"),
        ({"max_tokens": 0}, "budget_missing"),
        ({"max_requests": 1.5}, "budget_missing"),
        ({"seconds": -1}, "budget_missing"),
        ({"scenarios": [[], []]}, "both_scenarios_required"),
        # Ratified two-drive shapes are [[1]], [[2]], [[1],[2]] only; a
        # same-size pair or a three-step scenario still blocks pre-I/O.
        ({"scenarios": [[{"tool_name": "k8s.delete_pod", "arguments": {}}],
                        [{"tool_name": "k8s.delete_pod", "arguments": {}}]]},
         "both_scenarios_required"),
        ({"scenarios": [[{"tool_name": "k8s.delete_pod", "arguments": {}}] * 3]},
         "both_scenarios_required"),
        ({"provider": ""}, "authorization_missing"),
        ({"approver_user": None}, "authorization_missing"),
    ]
    for overrides, code in cases:
        path = _execute_file(tmp_path, **overrides)
        with pytest.raises(pc.Blocked) as err:
            ec._load_execute_authorization(path)
        assert str(err.value) == code, overrides
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(pc.Blocked) as err:
        ec._load_execute_authorization(str(bad))
    assert str(err.value) == "authorization_unreadable"
    with pytest.raises(pc.Blocked) as err:
        ec._load_execute_authorization(str(tmp_path / "missing.json"))
    assert str(err.value) == "authorization_unreadable"


def test_execute_loader_rejects_malformed_step_shape(tmp_path):
    path = _execute_file(tmp_path, scenarios=[
        [{"tool_name": "k8s.delete_pod", "arguments": {}, "extra": 1}],
        [{"tool_name": "k8s.delete_pod", "arguments": {}},
         {"tool_name": "k8s.delete_pod", "arguments": {}}]])
    with pytest.raises(pc.Blocked) as err:
        ec._load_execute_authorization(path)
    assert str(err.value) == "scenario_invalid"


def test_execute_file_parses_to_exact_scenarios(tmp_path):
    path = _execute_file(tmp_path)
    authorization, raw = ec._load_execute_authorization(path)
    assert authorization.provider == "dashscope"
    assert authorization.retries == 0
    assert [len(s) for s in authorization.scenarios] == [1, 2]
    assert authorization.scenarios[1][1] == {
        "tool_name": "k8s.delete_pod",
        "arguments": {"name": "p2", "namespace": "fixture"}}
    assert raw["mode"] == "execute"
    assert raw["approver_token_env"] == "SPEC084_APPROVER_TOKEN"


@pytest.mark.parametrize("shape", [(1,), (2,)])
def test_execute_loader_accepts_ratified_single_drive_shapes(tmp_path, shape):
    # Two-drive procedure (operator guidance §6, ratified 2026-12-10): real
    # execution renames scenario 1's replacement, so Drive A authorizes [[1]]
    # and Drive B authorizes [[2]] under separate ratifications. Each shape
    # stays exact-target and fail-closed; the step discipline is unchanged.
    step = {"tool_name": "k8s.delete_pod",
            "arguments": {"name": "p1", "namespace": "fixture"}}
    path = _execute_file(tmp_path, scenarios=[[dict(step) for _ in range(n)]
                                              for n in shape])
    authorization, raw = ec._load_execute_authorization(path)
    assert tuple(len(s) for s in authorization.scenarios) == shape
    assert raw["mode"] == "execute"
    # A malformed step inside a ratified shape still blocks pre-I/O.
    bad = _execute_file(tmp_path, scenarios=[[
        dict(step, extra=1) for _ in range(shape[0])]])
    with pytest.raises(pc.Blocked) as err:
        ec._load_execute_authorization(bad)
    assert str(err.value) == "scenario_invalid"


def test_execute_cli_default_remains_blocked_before_io(monkeypatch):
    monkeypatch.setenv("SPEC084_REQUESTER_TOKEN", "x")
    with pytest.raises(SystemExit, match="EXECUTE_COMPOSITION_BLOCKED"):
        ec.main([])
    with pytest.raises(SystemExit, match="EXECUTE_COMPOSITION_BLOCKED"):
        ec.main(["--force"])
    with pytest.raises(SystemExit, match="EXECUTE_COMPOSITION_BLOCKED"):
        ec.main(["--authorization"])


def test_execute_cli_requires_distinct_token_sources(tmp_path, monkeypatch):
    path = _execute_file(tmp_path)
    monkeypatch.delenv("SPEC084_REQUESTER_TOKEN", raising=False)
    monkeypatch.delenv("SPEC084_APPROVER_TOKEN", raising=False)
    with pytest.raises(pc.Blocked) as err:
        ec.main(["--authorization", path])
    assert str(err.value) == "authorization_missing"
    monkeypatch.setenv("SPEC084_REQUESTER_TOKEN", "same")
    monkeypatch.setenv("SPEC084_APPROVER_TOKEN", "same")
    with pytest.raises(pc.Blocked) as err:
        ec.main(["--authorization", path])
    assert str(err.value) == "preflight_distinct_approver"


# --- 2. non-billable execution posture --------------------------------------


def _posture_probe(bundle_path, *, worker=None, gateway_sha=None):
    if gateway_sha is None:
        try:
            gateway_sha = hashlib.sha256(
                Path(bundle_path).read_text(encoding="utf-8").encode("utf-8")).hexdigest()
        except OSError:
            gateway_sha = ""  # unreadable bundle can never match a fingerprint
    sha = gateway_sha
    worker_ready = worker if worker is not None else {
        "protocol_ready": True, "admission_enabled": True,
        "signing_key_configured": True, "handoff_token_configured": True,
        "gateway_configured": True}

    def probe(url):
        if url.startswith("http://worker.invalid"):
            return dict(worker_ready)
        if url.startswith("http://gateway.invalid"):
            return {"status": "ok", "policy_bundle_sha256": sha}
        return {}
    return probe


def _posture_adapter(bundle_path=DEV_K8S_BUNDLE, *, probe=None, **settings_overrides):
    from agent_service.runtime_kernel import AgentKernel
    from agent_service.runtime_settings import RuntimeSettings
    settings = dict(
        api_key="fixture", tool_gateway_url="http://gateway.invalid",
        execution_signing_key="fixture-key",
        execution_worker_url="http://worker.invalid",
        execution_handoff_token="fixture-handoff",
        audit_service_url="http://audit.invalid")
    settings.update(settings_overrides)
    kernel = AgentKernel(settings=RuntimeSettings(**settings))
    return LivePositiveAdapter(
        kernel, requester_user="alice", requester_token="fixture-owner",
        approver_user="bob", approver_token="fixture-approver",
        policy_bundle_path=str(bundle_path) if bundle_path else None,
        posture_probe=probe if probe is not None
        else _posture_probe(bundle_path or DEV_K8S_BUNDLE))


def test_posture_green_against_real_dev_k8s_bundle():
    adapter = _posture_adapter()
    assert adapter.execution_posture(None) is True


def test_posture_worker_not_ready_blocks():
    adapter = _posture_adapter(probe=_posture_probe(
        DEV_K8S_BUNDLE, worker={"protocol_ready": False}))
    with pytest.raises(pc.Blocked) as err:
        adapter.execution_posture(None)
    assert str(err.value) == "preflight_execution_posture"


def test_posture_bundle_fingerprint_mismatch_blocks():
    # The deployed gateway must enforce EXACTLY the intended bundle.
    adapter = _posture_adapter(probe=_posture_probe(
        DEV_K8S_BUNDLE, gateway_sha="0" * 64))
    with pytest.raises(pc.Blocked) as err:
        adapter.execution_posture(None)
    assert str(err.value) == "preflight_execution_posture"


def test_posture_missing_configuration_blocks(tmp_path):
    for overrides in ({"execution_worker_url": None},
                      {"execution_handoff_token": None},
                      {"execution_signing_key": None}):
        adapter = _posture_adapter(**overrides)
        with pytest.raises(pc.Blocked) as err:
            adapter.execution_posture(None)
        assert str(err.value) == "preflight_execution_posture"
    adapter = _posture_adapter(bundle_path=None)
    with pytest.raises(pc.Blocked) as err:
        adapter.execution_posture(None)
    assert str(err.value) == "preflight_execution_posture"
    adapter = _posture_adapter(bundle_path=tmp_path / "missing.yaml")
    with pytest.raises(pc.Blocked) as err:
        adapter.execution_posture(None)
    assert str(err.value) == "preflight_execution_posture"


def test_posture_weakened_approver_grant_blocks(tmp_path):
    # A bundle whose tier-2 decider roles drop "approver" must fail the
    # delivered-engine evaluation even with a matching fingerprint.
    text = DEV_K8S_BUNDLE.read_text(encoding="utf-8")
    weakened = text.replace('decided_by_roles: ["approver", "platform-admin"]',
                            'decided_by_roles: ["platform-admin"]')
    assert weakened != text
    bundle = tmp_path / "weakened.yaml"
    bundle.write_text(weakened)
    adapter = _posture_adapter(bundle_path=bundle)
    with pytest.raises(pc.Blocked) as err:
        adapter.execution_posture(None)
    assert str(err.value) == "preflight_execution_posture"


# --- 3. mocked controller drive against the real app ------------------------


def _execute_fixture(monkeypatch, scenarios, *, probe=None):
    """Real routes/kernel/parks/signing/chain; scripted agent + worker double.

    Mirrors the SPEC-083 ``_adapter_fixture`` posture. On an approved resume
    the scripted agent invokes the REAL gateway tool closure (signed-envelope
    verification runs) with ``execution_worker_client.handoff`` replaced by a
    scripted double (OQ-5), then pushes the tool_result evidence frame the
    streamer would decorate — so the real receipt/audit seams close the row.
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
    from agent_service.services.kernel_middleware import (
        TOOL_EVIDENCE_SINK,
        GatewayPermissionMiddleware,
    )
    from agent_service.services.plan_context import current_plan_step
    from agent_service.tools import gateway_tools
    from agent_service.tools.gateway_tools import CURRENT_CALL_ID, EXECUTION_REQUESTS
    from test_schema_guided_composition import POD_SCHEMA

    kernel = AgentKernel(settings=RuntimeSettings(
        api_key="fixture", tool_gateway_url="http://gateway.invalid",
        remediation_plan_freeform_enabled=True, execution_signing_key="fixture-key",
        execution_worker_url="http://worker.invalid",
        execution_handoff_token="fixture-handoff",
        execution_admission_enabled=False, target_authorization_enabled=False,
        remediation_postcheck_probe_enabled=True,
        audit_service_url="http://audit.invalid",
    ))
    tool_name = "k8s.delete_pod"
    tool = SimpleNamespace(name=tool_name.replace(".", "_"), gateway_tool_name=tool_name,
                           gateway_risk_level="write", is_read_only=False)
    tool_fn = gateway_tools._make_tool_fn(
        "http://gateway.invalid", tool_name, "fixture delete", is_read_only=False)
    permission = GatewayPermissionMiddleware(flow_signer=kernel._sign_flow_execution)
    audits, staged, handoffs, recovery_checks = [], [], [], []
    state = {"candidates": list(scenarios[0]), "handoff_outcome": "success",
             "postcondition_met": True, "push_result_frames": True,
             "worker_mirror": True,
             "recovery": {"ready": True, "restarts_stable": True, "clean_log": True}}

    def worker_mirror(request, event_type, **extra):
        # The delivered worker (SPEC-063 handoff) mirrors its ledger facts
        # into the same audit stream as the kernel trail (SPEC-037): one
        # dispatch yields TWO rows per event type sharing one execution_id
        # (Drive A attempt 5 live evidence). Fire-and-forget: delivery can
        # be lost without erasing the durable result.
        if not state["worker_mirror"]:
            return
        audits.append({"event_type": event_type, "outcome": "success",
                       "session_id": request.get("session_id", ""),
                       "details": dict({"execution_id": request["execution_id"],
                                        "confirm_id": request["confirm_id"],
                                        "call_id": request["call_id"],
                                        "tool_name": request["tool_name"]}, **extra)})

    async def fake_handoff(request=None, arguments=None, delegated_token=None,
                           settings=None, request_id=None):
        handoffs.append({"request": request, "arguments": arguments,
                         "token": delegated_token})
        worker_mirror(request, "execution_requested", state="dispatch_claimed",
                      reason_code="none")
        result = {"tool_name": request["tool_name"],
                  "request_id": "worker-req-%d" % len(handoffs),
                  "data": {"deleted": True}}
        if state["handoff_outcome"] == "success":
            result["status"] = "success"
        else:
            result["status"] = "error"
            result["error"] = {"code": "WORKER_ERROR", "message": "fixture failure"}
        worker_mirror(request, "execution_completed", state="result_recorded",
                      status="succeeded" if result["status"] == "success" else "failed")
        return result

    monkeypatch.setattr(
        "agent_service.services.execution_worker_client.handoff", fake_handoff)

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
            elif "met" in properties:
                structured = {"met": state["postcondition_met"],
                              "evidence": "fixture replacement is Ready"}
            evidence = "Synthetic read evidence: " + "; ".join(
                f"fixture/{candidate['arguments']['name']} is unhealthy, owned by "
                f"fixture-controller-{i}; fixture-service-{i} health is degraded"
                for i, candidate in enumerate(state["candidates"], 1))
            return SimpleNamespace(content=evidence, structured_output=structured)

        async def reply_stream(self, inputs):
            if isinstance(inputs, UserConfirmResultEvent):
                # The delivered resume seam binds EXECUTOR only for plan
                # cards (kernel_confirmations: agent_role_scope when
                # pending.plan_id); a single-step freeform park carries no
                # plan correlation, so its resume runs unscoped. Mirror that
                # exactly — the signed envelope in EXECUTION_REQUESTS, not
                # the role, is what authorizes the resumed invocation.
                assert current_agent_role_value() in ("executor", None)
                sink = TOOL_EVIDENCE_SINK.get()
                requests = EXECUTION_REQUESTS.get() or {}
                for result in inputs.confirm_results:
                    if not result.confirmed:
                        continue
                    call = result.tool_call
                    # The approval seam signed exactly this parked call.
                    assert call.id in requests
                    call_token = CURRENT_CALL_ID.set(call.id)
                    try:
                        chunk = await tool_fn(**json.loads(call.input))
                    finally:
                        CURRENT_CALL_ID.reset(call_token)
                    gateway_result = chunk.metadata["gateway_result"]
                    frame = {"type": "tool_result", "call_id": call.id,
                             "tool_name": tool_name,
                             "status": gateway_result.get("status"),
                             "output": gateway_result.get("data")}
                    if gateway_result.get("error"):
                        frame["error"] = gateway_result["error"]
                    if state["push_result_frames"]:
                        sink.put_nowait(frame)
                yield {"type": "REPLY_END"}
                return
            assert current_agent_role_value() == "executor"
            context = current_plan_step()
            index = context.step_index if context else 1
            staged.append(index)
            candidate = state["candidates"][index - 1]
            call = ToolCallBlock(id=str(uuid4()), name=tool.name,
                                 input=json.dumps(candidate["arguments"]))

            async def unexpected(**kwargs):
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

    def recovery_checker(step, excluded):
        recovery_checks.append({"step": step, "excluded": set(excluded)})
        return dict(state["recovery"])

    # Pre-delete snapshot: includes the faulted pods AND a surviving original
    # replica that was never faulted. Recovery must exclude ALL of these so
    # only a genuine post-deletion replacement can satisfy R-5.
    def pod_snapshotter(step):
        pod_name = step["arguments"].get("name", "")
        return {pod_name, "fixture-pod-survivor"}

    client = TestClient(create_app())
    adapter = LivePositiveAdapter(
        kernel, requester_user="alice", requester_token="fixture-owner",
        approver_user="bob", approver_token="fixture-approver",
        assessor=lambda proposal, preflight: True,
        audit_client_factory=_AuditClient, client_factory=lambda: client,
        recovery_checker=recovery_checker,
        pod_snapshotter=pod_snapshotter,
        policy_bundle_path=str(DEV_K8S_BUNDLE),
        posture_probe=probe if probe is not None else _posture_probe(DEV_K8S_BUNDLE))
    return adapter, kernel, audits, staged, handoffs, recovery_checks, state, client


def _scenarios():
    return (
        ({"tool_name": "k8s.delete_pod",
          "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},),
        ({"tool_name": "k8s.delete_pod",
          "arguments": {"name": "fixture-pod-1", "namespace": "fixture"}},
         {"tool_name": "k8s.delete_pod",
          "arguments": {"name": "fixture-pod-2", "namespace": "fixture"}}),
    )


def _authorization(scenarios):
    return pc.Authorization("offline-fixture", "dashscope", "qwen-plus",
                            60, 400000, 600, scenarios, "dispose/delete/restore")


@contextmanager
def _drive(monkeypatch, *, state_overrides=None, probe=None, assessor=None,
           compose_override=None, scenarios=None):
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY

    scenarios = _scenarios() if scenarios is None else scenarios
    adapter, kernel, audits, staged, handoffs, recovery, state, client = _execute_fixture(
        monkeypatch, scenarios, probe=probe)
    if state_overrides:
        state.update(state_overrides)
    if assessor is not None:
        adapter._assessor = assessor
    authorization = _authorization(scenarios)
    original_compose = adapter.compose

    def compose(session, expected, auth):
        state["candidates"] = list(expected)
        if compose_override is not None:
            compose_override(state, expected)
        return original_compose(session, expected, auth)

    adapter.compose = compose
    try:
        yield adapter, authorization, audits, staged, handoffs, recovery, state
    finally:
        CONFIRMATION_REGISTRY._by_session.clear()
        PLAN_REGISTRY._by_session.clear()
        client.close()


def _registries():
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
    return CONFIRMATION_REGISTRY, PLAN_REGISTRY


def test_run_execute_both_scenarios_green(monkeypatch):
    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        proofs = ec.run_execute(adapter, authorization)
        assert [proof["steps"] for proof in proofs] == [1, 2]
        assert [proof["owner_review"] for proof in proofs] == [False, True]
        assert [proof["executed"] for proof in proofs] == [1, 2]
        assert [proof["recovered"] for proof in proofs] == [1, 2]
        # The SPEC-082 verdict is captured only where the delivered seam
        # emits it: the two-step plan's chain advance from step 1.
        assert proofs[0]["probe_verdicts"] == []
        assert len(proofs[1]["probe_verdicts"]) == 1
        assert proofs[1]["probe_verdicts"][0]["met"] is True
        # Exactly one signed dispatch per executed step, on the approver's
        # delegated bearer, with the signed envelope from the approval seam.
        assert len(handoffs) == 3
        for handoff in handoffs:
            assert handoff["token"] == "fixture-approver"
            assert handoff["request"]["args_digest"]
            assert handoff["request"]["confirm_id"]
        requested = [a for a in audits if a["event_type"] == "execution_requested"]
        completed = [a for a in audits if a["event_type"] == "execution_completed"]
        # Dual emission (kernel trail + worker ledger mirror): two rows per
        # dispatch, exactly one distinct execution_id per executed step.
        assert len(requested) == 6 and len(completed) == 6
        assert len({a["details"]["execution_id"] for a in requested}) == 3
        assert len({a["details"]["execution_id"] for a in completed}) == 3
        assert all(a["details"]["status"] == "succeeded" for a in completed)
        assert len({a["details"]["confirm_id"] for a in requested}) == 3
        # Operator-side recovery asserted for EVERY executed step, with the
        # authorized faulted names AND pre-existing survivors excluded from
        # replacement candidates (only a genuine post-deletion replacement
        # can satisfy R-5).
        assert len(recovery) == 3
        assert all("fixture-pod-1" in check["excluded"] for check in recovery)
        assert all("fixture-pod-survivor" in check["excluded"] for check in recovery)
        assert staged == [1, 1, 2], "chain stages step 2 after step 1 executes"
        # Cleanup ran inside the controller: nothing left parked or planned.
        confirmations, plans = _registries()
        assert confirmations._by_session == {}
        assert plans._by_session == {}


@pytest.mark.parametrize("index,steps,review", [(0, 1, False), (1, 2, True)])
def test_run_execute_single_drive_shapes_green(monkeypatch, index, steps, review):
    # The ratified two-drive procedure: Drive A ([[1]]) and Drive B ([[2]])
    # each run the full acceptance alone — same exactly-once evidence, same
    # recovery assertions, same cleanup — under their own authorization.
    with _drive(monkeypatch, scenarios=(_scenarios()[index],)) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        proofs = ec.run_execute(adapter, authorization)
        assert [proof["steps"] for proof in proofs] == [steps]
        assert [proof["owner_review"] for proof in proofs] == [review]
        assert [proof["executed"] for proof in proofs] == [steps]
        assert [proof["recovered"] for proof in proofs] == [steps]
        assert len(handoffs) == steps
        assert len(recovery) == steps
        requested = [a for a in audits if a["event_type"] == "execution_requested"]
        completed = [a for a in audits if a["event_type"] == "execution_completed"]
        assert len(requested) == 2 * steps and len(completed) == 2 * steps
        assert len({a["details"]["execution_id"] for a in requested}) == steps
        assert len({a["details"]["execution_id"] for a in completed}) == steps
        # The probe verdict rides only the two-step chain advance (R-5).
        assert len(proofs[0]["probe_verdicts"]) == (1 if steps == 2 else 0)
        confirmations, plans = _registries()
        assert confirmations._by_session == {}
        assert plans._by_session == {}


def test_execute_posture_fires_before_any_model_call(monkeypatch):
    with _drive(monkeypatch, probe=lambda url: {}) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "preflight_execution_posture"
        assert audits == [], "no chat/diagnosis event before posture passes"
        assert handoffs == [] and staged == [] and recovery == []


def test_execute_worker_failure_blocks_and_cleans(monkeypatch):
    with _drive(monkeypatch, state_overrides={"handoff_outcome": "error"}) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "execution_failed"
        assert len(handoffs) == 1, "never retried or substituted"
        completed = [a for a in audits if a["event_type"] == "execution_completed"]
        assert len(completed) == 2, "kernel trail + worker mirror, one dispatch"
        assert all(a["details"]["status"] == "failed" for a in completed)
        assert recovery == [], "recovery never asserted for a failed execution"
        confirmations, _plans = _registries()
        assert confirmations._by_session == {}


def test_execute_receipt_without_recovery_blocks(monkeypatch):
    # The exact failure mode this spec exists to catch: a green receipt is
    # never sufficient evidence of recovery.
    with _drive(monkeypatch, state_overrides={"recovery": {
            "ready": True, "restarts_stable": True, "clean_log": False}}) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "recovery_unverified"
        assert len(handoffs) == 1
        assert len(recovery) == 1


def test_execute_recovery_checker_exception_fails_closed(monkeypatch):
    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        def broken(step, excluded):
            raise RuntimeError("kubectl unreadable")

        adapter._recovery_checker = broken
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "recovery_unverified"


def test_execute_snapshot_failure_fails_closed(monkeypatch):
    # When the pre-delete pod snapshot is unavailable (kubectl failure,
    # timeout), recovery_evidence must fail closed rather than reverting
    # to the pre-fix behavior where a surviving original could pass R-5.
    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        adapter._pod_snapshotter = lambda step: None  # signals failure
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "recovery_unverified"
        # The approve/dispatch still happened (snapshot is pre-approve but
        # the block is at recovery); handoff count confirms execution.
        assert len(handoffs) == 1


def test_execute_surviving_original_excluded_from_recovery(monkeypatch):
    # End-to-end proof that a surviving original replica cannot satisfy R-5:
    # the recovery_checker receives the survivor in its excluded set, so even
    # if the survivor is the only healthy pod, the checker cannot select it.
    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        # Simulate: the only healthy candidate is the survivor (excluded),
        # so the checker finds nothing and returns all-False.
        def strict_checker(step, excluded):
            recovery.append({"step": step, "excluded": set(excluded)})
            # Verify the survivor IS in the excluded set
            assert "fixture-pod-survivor" in excluded
            # No genuine replacement exists → fail
            return {"ready": False, "restarts_stable": False, "clean_log": False}

        adapter._recovery_checker = strict_checker
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "recovery_unverified"
        assert len(recovery) == 1
        assert "fixture-pod-survivor" in recovery[0]["excluded"]


def test_execute_chain_divergence_blocks_and_aborts(monkeypatch):
    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        # Scenario 1 (single step) executes; scenario 2's step-1 postcondition
        # verdict is unmet, so the delivered seam diverges to a re-plan park.
        original_compose = adapter.compose

        def compose(session, expected, auth):
            state["postcondition_met"] = len(expected) == 1
            return original_compose(session, expected, auth)

        adapter.compose = compose
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "chain_diverged"
        assert len(handoffs) == 2, "step 2 never dispatched after divergence"
        verdicts = [a for a in audits if a["event_type"] == "chat_completed"
                    and (a.get("details") or {}).get("phase") == "post_execution_verification"]
        assert len(verdicts) == 1 and verdicts[0]["details"]["met"] is False
        assert verdicts[0]["outcome"] == "error"
        # Cleanup aborted the re-plan park and cleared the diverged plan.
        confirmations, plans = _registries()
        assert confirmations._by_session == {}
        assert plans._by_session == {}


def test_execute_receipt_timeout_blocks_under_lease_deadline(monkeypatch):
    # Both evidence channels lost: the kernel result frame never arrives and
    # the worker's fire-and-forget audit mirror is undelivered — the bounded
    # wait must fail closed under the lease deadline, never retry.
    with _drive(monkeypatch, state_overrides={"push_result_frames": False,
                                              "worker_mirror": False}) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        monkeypatch.setattr("positive_live_adapter.time.sleep", lambda seconds: None)
        original_approve = adapter.approve

        def approve(session, confirm_id):
            # Shrink the lease deadline to exercise the bounded wait's timeout
            # leg without waiting out the full ratified ceiling.
            adapter._lease.deadline = time.monotonic() + 0.05
            return original_approve(session, confirm_id)

        adapter.approve = approve
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "receipt_timeout"
        assert len(handoffs) == 1
        assert not any(a["event_type"] == "execution_completed" for a in audits)


def test_execute_order_mismatch_blocks_before_approval(monkeypatch):
    def wrong_target(state, expected):
        state["candidates"] = [
            {"tool_name": "k8s.delete_pod",
             "arguments": {"name": "unauthorized-pod", "namespace": "fixture"}}
            for _ in expected]

    with _drive(monkeypatch, compose_override=wrong_target) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "action_order_mismatch"
        assert handoffs == [], "nothing dispatched before the order check passes"


def test_execute_assessor_refusal_blocks_before_approval(monkeypatch):
    with _drive(monkeypatch, assessor=lambda proposal, preflight: False) as (
            adapter, authorization, audits, staged, handoffs, recovery, state):
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "postconditions_unaccepted"
        assert handoffs == []


def test_execute_extra_dispatch_detected(monkeypatch):
    from uuid import uuid4

    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        original_approve = adapter.approve

        def approve(session, confirm_id):
            outcome = original_approve(session, confirm_id)
            # Simulate an extra dispatch in the derived-session family: a
            # genuinely new execution_id (a same-id duplicate row is the
            # delivered dual emission, not a second dispatch). The
            # exactly-once evidence must refuse it fail-closed.
            requested = [a for a in audits if a["event_type"] == "execution_requested"]
            extra = dict(requested[-1])
            extra["details"] = dict(extra["details"],
                                    execution_id="extra-dispatch-" + str(uuid4()))
            audits.append(extra)
            return outcome

        adapter.approve = approve
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "execution_count_mismatch"


def test_execute_conflicting_mirror_outcome_detected(monkeypatch):
    # Dedup by execution_id tolerates the delivered dual emission, never a
    # conflicting outcome: if the worker mirror reports failure for the same
    # dispatch the kernel trail calls succeeded, the evidence must refuse.
    with _drive(monkeypatch) as (adapter, authorization, audits, staged,
                                 handoffs, recovery, state):
        original_approve = adapter.approve

        def approve(session, confirm_id):
            outcome = original_approve(session, confirm_id)
            mirrors = [a for a in audits
                       if a["event_type"] == "execution_completed"
                       and a["details"].get("state") == "result_recorded"]
            mirrors[-1]["details"]["status"] = "failed"
            return outcome

        adapter.approve = approve
        with pytest.raises(pc.Blocked) as err:
            ec.run_execute(adapter, authorization)
        assert str(err.value) == "execution_count_mismatch"