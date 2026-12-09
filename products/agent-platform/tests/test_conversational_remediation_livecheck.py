"""SPEC-078 R-7 (OQ-6): mocked-I/O proof of the conversational-remediation
live-check pipeline.

The shipped ``conversational-remediation-livecheck.sh`` embeds its ``--live``
pipeline in a ``python3 - <<'PY'`` heredoc. This test extracts that heredoc,
compiles it, and executes it with ``subprocess.run`` (kubectl) and
``urllib.request.build_opener`` (HTTP) mocked, across a success/failure scenario
matrix — so the script's assertion logic (the two-tier chat-route pre-flight, the
R-3/R-5 remediate:stage widening-gate 403, the R-2 diagnosis-only fail-closed, the
point-1 chat_completed attribution, and the point-3 mutation ceiling "a staged
proposal parks with ZERO execution_requested and no auto-approval" — including the
SPEC-081 R-1 Option-C branch where the free-form guardrail refuses the whole plan
with a bounded 422 naming ``tool_not_admitted`` and the leg must prove ZERO parks
and ZERO dispatch instead of a park) and its loud,
secret-free failure path are exercised in the ordinary suite with no cluster, no
network and no paid model call. The gated live leg itself
(``LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN=1``) stays an explicit operator
step, mirroring ``test_remediation_livecheck.py`` (SPEC-077 R-8).

The only surface difference from the SPEC-077 leg: the entry is POST /api/v1/chat
carrying the coupled opt-in ``remediation_intent`` + ``remediation_profile`` flag
(never an ``agent_role``), and the denied role is the ``approver`` — it holds
``chat`` but not ``remediate:stage``, so it proves the gate fires on the *staging
widening*, not merely on chat.
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

SCRIPT = (Path(__file__).resolve().parents[3]
          / "shared/platform-ops/e2e/conversational-remediation-livecheck.sh")
TOKEN = "fixture-admin-token"
DENIED_TOKEN = "fixture-denied-token"

# The stageable profile the paid leg stages one proposal for, and the
# diagnosis-only profile that must fail closed at the trigger (R-2).
STAGEABLE = "k8s-pod-degradation"
DIAGNOSIS_ONLY = "servicenow-incident"
# The approver holds chat but NOT remediate:stage — the role that proves the
# conversational widening is gated on the staging action specifically (R-3/R-5).
DENIED_ROLE = "approver"

# Scenarios that set the gated paid leg.
_PARK_FAILURES = {"missing-card", "foreign-card", "resolved-card", "empty-card", "wrong-owner", "read-card"}
_CLEANUP = {"cleanup-expired", "cleanup-already-denied", "cleanup-deny-failed",
            "cleanup-unresolved", "cleanup-reparked", "cleanup-unexpected-approval",
            "cleanup-dispatch", "cleanup-foreign-decision"}
_DRIVE = {"live-drive", "mutation-detected", "policy-gate-open", "failclosed-open",
          "approval-detected", "cleanup-failed", *_PARK_FAILURES, *_CLEANUP}
# The Option-C fail-closed branch: the stageable turn answers 422. Only the
# documented tool_not_admitted refusal with ZERO parks and ZERO dispatch is a
# success; a wrong code, a parked card, or any dispatch must still fail loudly.
_REFUSAL = {"refusal-branch", "refusal-wrong-code", "refusal-parked", "refusal-dispatch"}
_REFUSAL_EMPTY = _REFUSAL - {"refusal-parked"}
_DRIVE |= _REFUSAL
_SUCCESS = {"live-preflight", "live-drive", "cleanup-expired", "cleanup-already-denied",
            "refusal-branch"}


def _pipeline_source() -> str:
    text = SCRIPT.read_text()
    return text.split("python3 - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]


class _Response:
    def __init__(self, body, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.headers: dict[str, str] = {}

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *args) -> bool:
        return False

    def read(self) -> bytes:
        raw = self._body if isinstance(self._body, str) else json.dumps(self._body)
        return raw.encode()


@pytest.mark.parametrize("scenario", [
    "live-preflight", "live-drive", "missing-agent-route", "missing-gateway-route",
    "mutation-detected", "policy-gate-open", "failclosed-open", "agent-pod-down",
    "approval-detected", "cleanup-failed", *sorted(_PARK_FAILURES), *sorted(_CLEANUP),
    *sorted(_REFUSAL),
])
def test_conversational_remediation_livecheck_pipeline(
    scenario, monkeypatch, capsys
) -> None:
    compiled = compile(_pipeline_source(), str(SCRIPT), "exec")
    created: list[str] = []
    deleted: list[str] = []
    chat_calls: list[dict] = []
    counter = [0]
    disposed: list[str] = []

    def open_request(request, timeout):
        parts = urlsplit(request.full_url)
        path, query = parts.path, parse_qs(parts.query)
        method = request.get_method()
        if path == "/api/v1/auth/token":
            # The drive leg mints a platform-admin (chat + remediate:stage to
            # trigger + audit:read to prove the ceiling) and an approver (chat but
            # no remediate:stage) for the R-3/R-5 widening-gate assertion.
            roles = json.loads(request.data)["roles"]
            if roles == ["platform-admin"]:
                return _Response({"access_token": TOKEN})
            if roles == [DENIED_ROLE]:
                return _Response({"access_token": DENIED_TOKEN})
            raise AssertionError("unexpected token mint roles: %r" % (roles,))
        if path == "/api/v1/sessions" and method == "POST":
            counter[0] += 1
            sid = "ses-conv-%d" % counter[0]
            created.append(sid)
            return _Response({"session_id": sid})
        if path.startswith("/api/v1/sessions/") and method == "GET":
            assert not deleted, "parking must be checked before cleanup"
            sid = path.rsplit("/", 1)[-1]
            if scenario in _REFUSAL_EMPTY:
                # The fail-closed refusal parked nothing (refusal-parked keeps the
                # fabricated card so the ZERO-parks assertion must catch it).
                return _Response({"confirmations": []})
            card = {"session_id": sid, "confirm_id": "cf-1", "status": "pending",
                    "owner_user_id": "luban-conversational-livecheck",
                    "decision": None, "decider_user_id": None,
                    "pending_calls": [{"tool_name": "k8s.restart_service", "risk_level": "write"}]}
            if disposed:
                card.update(status="denied", decision="deny",
                            decider_user_id="luban-conversational-livecheck")
                if scenario == "cleanup-expired":
                    card.update(status="expired", decision=None, decider_user_id=None)
                if scenario == "cleanup-unresolved":
                    card.update(status="pending", decision=None, decider_user_id=None)
                if scenario == "cleanup-unexpected-approval":
                    card.update(status="approved", decision="approve")
                if scenario == "cleanup-reparked":
                    return _Response({"confirmations": [card, {
                        **card, "confirm_id": "cf-2", "status": "pending", "decision": None,
                    }]})
            if scenario == "foreign-card":
                card["session_id"] = "unrelated"
            if scenario == "resolved-card":
                card["status"] = "approved"
            if scenario == "empty-card":
                card["pending_calls"] = []
            if scenario == "wrong-owner":
                card["owner_user_id"] = "someone-else"
            if scenario == "read-card":
                card["pending_calls"][0]["risk_level"] = "read"
            return _Response({"confirmations": [] if scenario == "missing-card" else [card]})
        if path == "/api/v1/chat/confirm" and method == "POST":
            payload = json.loads(request.data)
            assert payload == {"session_id": created[0], "confirm_id": "cf-1", "decision": "deny"}
            assert request.headers["Authorization"] == "Bearer " + TOKEN
            assert not disposed, "cleanup must not retry decisions or follow a new proposal"
            if scenario == "cleanup-deny-failed":
                return _Response({}, status=502)
            disposed.append(payload["confirm_id"])
            if scenario == "cleanup-expired":
                return _Response({"detail": "confirmation expired"}, status=410)
            if scenario == "cleanup-already-denied":
                return _Response({"detail": {"reason": "already_resolved"}}, status=409)
            return _Response('data: {"type":"confirmation_result","status":"denied"}\n\n')
        if path.startswith("/api/v1/sessions/") and method == "DELETE":
            if not disposed and scenario not in {"missing-card", "resolved-card", *_REFUSAL_EMPTY}:
                return _Response({"detail": "session has a parked confirmation"}, status=409)
            deleted.append(path.rsplit("/", 1)[-1])
            return _Response({}, status=500 if scenario == "cleanup-failed" else 200)
        if path == "/api/v1/chat" and method == "POST":
            payload = json.loads(request.data)
            auth = request.headers.get("Authorization", "")
            denied = auth == "Bearer " + DENIED_TOKEN
            # The conversational entry is opt-in and coupled: every drive call
            # carries remediation_intent + a profile, and NEVER an agent_role
            # (SPEC-073 R-3 — the role stays process-local, off the wire).
            assert payload.get("remediation_intent") is True
            assert payload.get("remediation_profile")
            assert "agent_role" not in payload
            prof = payload["remediation_profile"]
            chat_calls.append({"profile": prof, "denied": denied,
                               "session_id": payload.get("session_id")})
            if denied:
                # R-3/R-5 deny-by-default widening gate: chat but no
                # remediate:stage → 403 naming the staging action, before any proxy
                # or model call (unless the gate is open).
                if scenario == "policy-gate-open":
                    return _Response({"session_id": payload.get("session_id"),
                                      "content": "staged::leak", "status": "ok"},
                                     status=200)
                return _Response({"detail": {"action": "remediate:stage"}},
                                 status=403)
            if prof == DIAGNOSIS_ONLY:
                # R-2 fail-closed: a diagnosis-only profile is refused 4xx with no
                # executor turn (unless the guard is open).
                if scenario == "failclosed-open":
                    return _Response({"content": "staged::leak", "status": "ok"},
                                     status=200)
                return _Response({"detail": "profile %s is diagnosis-only" % prof},
                                 status=422)
            # Stageable + authorized → the one billable conversational turn either
            # parks (200) or is refused fail-closed by the R-1 free-form guardrail
            # (422, the Option-C branch). Only tool_not_admitted is the documented
            # refusal code; refusal-wrong-code proves any other 422 still fails.
            if scenario in _REFUSAL:
                code = ("some_other_code" if scenario == "refusal-wrong-code"
                        else "tool_not_admitted")
                return _Response({"detail": "remediation plan refused: %s" % code},
                                 status=422)
            return _Response({"session_id": payload.get("session_id"),
                              "request_id": "req-1",
                              "content": "staged::%s" % prof,
                              "status": "partial", "model": None}, status=200)
        if path == "/api/v1/audit/events" and method == "GET":
            sid = query.get("session_id", [""])[0]
            event_type = query.get("event_type", [""])[0]
            if event_type == "chat_completed":
                return _Response({"events": [{
                    "event_type": "chat_completed", "session_id": sid,
                }], "next_cursor": None})
            if event_type in ("confirmation_decided", "execution_completed"):
                events = ([{"event_type": event_type, "session_id": created[0]}]
                          if scenario == "approval-detected" and event_type == "confirmation_decided" else [])
                if disposed and event_type == "confirmation_decided" and not events:
                    if scenario != "cleanup-expired":
                        events = [{"event_type": event_type, "session_id": created[0],
                                   "outcome": "deny", "details": {
                                       "confirm_id": "other" if scenario == "cleanup-foreign-decision" else "cf-1",
                                       "decision": "deny"}}]
                if disposed and scenario == "cleanup-dispatch" and event_type == "execution_completed":
                    events = [{"event_type": event_type, "session_id": created[0]}]
                return _Response({"events": events, "next_cursor": None})
            if event_type == "execution_requested":
                # POINT 3 sensitivity: the script queries this event type
                # cluster-wide (no session_id) and prefix-matches the session
                # family, including isolated diagnostic turns. Fabricate
                # the mutation under a DERIVED id so the test proves the
                # prefix match catches it — an exact parent-scoped query would miss
                # this and pass vacuously.
                if scenario in ("mutation-detected", "refusal-dispatch"):
                    parent = next(c["session_id"] for c in chat_calls
                                  if c["session_id"])
                    events = [{"event_type": "execution_requested",
                               "session_id": parent + "::orch::staging"}]
                else:
                    events = []
                return _Response({"events": events, "next_cursor": None})
        raise AssertionError(
            "unexpected livecheck request: %s %s" % (method, request.full_url))

    def fake_run(command, **kwargs):
        assert command[0] == "kubectl" and "exec" in command
        joined = " ".join(command)
        if scenario == "agent-pod-down" and "deployment/agent-service" in joined:
            return SimpleNamespace(returncode=1, stdout="", stderr="pod not running")
        if "curl" in command:
            url = command[-1]  # the http_code -w prints is the probe's stdout
            if url.endswith("/api/v2/chat"):
                code = "404" if scenario == "missing-agent-route" else "401"
            elif url.endswith("/api/v1/chat"):
                code = "404" if scenario == "missing-gateway-route" else "401"
            else:
                raise AssertionError("unexpected probe url: %s" % url)
            return SimpleNamespace(returncode=0, stdout=code, stderr="")
        raise AssertionError("unexpected kubectl invocation: %r" % (command,))

    monkeypatch.setenv("NAMESPACE", "dev-luban-aiops")
    monkeypatch.setenv("GATEWAY_URL", "http://gw.invalid")
    monkeypatch.setenv("IDENTITY_URL", "http://id.invalid")
    if scenario in _DRIVE:
        monkeypatch.setenv(
            "LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN", "1")
    else:
        monkeypatch.delenv(
            "LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN", raising=False)
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *a, **k: SimpleNamespace(open=open_request))
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)

    if scenario in _SUCCESS:
        exec(compiled, {"__name__": "__main__"})
        out = capsys.readouterr().out
        if scenario == "live-preflight":
            assert "CONVERSATIONAL_REMEDIATION_LIVECHECK_LIVE_OK" in out
            # The pre-flight never mints a token, opens a session, or drives a
            # conversational turn — it only probes the two chat routes (no model
            # call).
            assert chat_calls == [] and created == [] and deleted == []
        else:
            assert "CONVERSATIONAL_REMEDIATION_LIVECHECK_TURN_OK" in out
            # Three intent-chat calls: (2a) the denied-role widening gate, (2b) the
            # diagnosis-only fail-closed, (2c) the one authorized paid park.
            assert len(chat_calls) == 3
            assert chat_calls[0]["denied"] is True
            assert (chat_calls[1]["profile"] == DIAGNOSIS_ONLY
                    and chat_calls[1]["denied"] is False)
            assert (chat_calls[2]["profile"] == STAGEABLE
                    and chat_calls[2]["session_id"])
            # Only the paid turn opens a session, and it is cleaned up.
            assert len(created) == 1 and deleted == created
            if scenario == "refusal-branch":
                # The Option-C branch proves the ceiling by refusal: no card was
                # parked, nothing was denied, and the session still got deleted.
                assert "REFUSAL_PROOF:" in out and "PARK_PROOF:" not in out
                assert disposed == []
                assert out.index("REFUSAL_PROOF:") < out.index("CLEANUP_PROOF:")
            else:
                assert disposed == ["cf-1"]
                assert out.index("PARK_PROOF:") < out.index("CLEANUP_PROOF:")
    else:
        with pytest.raises(SystemExit) as excinfo:
            exec(compiled, {"__name__": "__main__"})
        assert excinfo.value.code == 1
        err = capsys.readouterr().err
        assert "CONVERSATIONAL_REMEDIATION_LIVECHECK_FAILED" in err
        # Each sensitivity scenario must be named as the specific ceiling it broke.
        if scenario == "mutation-detected":
            assert "execution_requested" in err or "auto-dispatch" in err
        if scenario == "policy-gate-open":
            assert "403" in err or "remediate:stage" in err
        if scenario == "failclosed-open":
            assert "4xx" in err or "fail-closed" in err
        if scenario == "refusal-wrong-code":
            assert "tool_not_admitted" in err
        if scenario == "refusal-parked":
            assert "ZERO parks" in err
        if scenario == "refusal-dispatch":
            assert "execution_requested" in err
        assert TOKEN not in err and DENIED_TOKEN not in err  # secret-free failure


@pytest.mark.parametrize("receipt_mode,postcondition_met,second_decision", [
    ("succeeded", True, "deny"), ("missing", True, "deny"), ("failed", True, "deny"),
    ("digest_mismatch", True, "deny"), ("succeeded", False, "deny"),
    ("succeeded", True, "approve"),
    ("deny_first_one", True, "deny"), ("deny_first_two", True, "deny"),
    ("missing_owner", True, "deny"),
])
def test_local_two_step_plan_requires_receipt_and_fresh_postcondition(
    monkeypatch, receipt_mode, postcondition_met, second_decision,
):
    """SPEC-081 R-11: real routes/parks/signing, test-only legacy receipt fixture.

    No worker or network mutation runs here. Receipt persistence is the mocked
    worker boundary, not proof of receipt verification or durable acceptance;
    the execution-runtime cross-product campaign supplies that separate proof.
    Only explicit fixture decisions approve a step. Step 2 remains independently
    parked until its own denial or approval; an SDK terminal cannot advance it.
    """
    from datetime import datetime, timezone
    from uuid import uuid4

    from agentscope.event import RequireUserConfirmEvent, UserConfirmResultEvent
    from agentscope.message import ToolCallBlock
    from agentscope.permission import PermissionBehavior
    from fastapi.testclient import TestClient

    from agent_service.api.v2 import routes
    from agent_service.app import create_app
    from agent_service.runtime_kernel import AgentKernel
    from agent_service.runtime_settings import RuntimeSettings
    from agent_service.services import execution_records, kernel_executions
    from agent_service.services.agent_role import current_agent_role_value
    from agent_service.services.confirmation_records import CONFIRMATION_RECORD_STORE
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
    from agent_service.services.kernel_middleware import GatewayPermissionMiddleware
    from agent_service.services.plan_context import current_plan_step
    from agent_service.tools.gateway_tools import EXECUTION_REQUESTS

    kernel = AgentKernel(settings=RuntimeSettings(
        api_key="fixture", tool_gateway_url="http://gateway.invalid",
        remediation_plan_freeform_enabled=True, execution_signing_key="fixture-key",
        execution_admission_enabled=False, target_authorization_enabled=False,
    ))
    records = execution_records.InMemoryExecutionRecordStore()
    monkeypatch.setattr(execution_records, "EXECUTION_RECORD_STORE", records)
    monkeypatch.setattr(kernel_executions, "EXECUTION_RECORD_STORE", records)
    candidates = [dict(
        tool_name="test.increment", arguments={"step": i},
        intent=f"Increment fixture counter for step {i}",
        expected_postcondition=f"Counter increment {i} observed",
    ) for i in ((1,) if receipt_mode == "deny_first_one" else (1, 2))]
    if receipt_mode.startswith("deny_first"):
        for i, candidate in enumerate(candidates, 1):
            candidate.update(
                tool_name="k8s.delete_pod",
                arguments={"name": f"fixture-pod-{i}", "namespace": "fixture"},
                # Keep the exact target in arguments and diagnosis. Repeating it
                # as a bare intent token triggers the existing staging prompt's
                # secret-literal heuristic; that display limitation is not schema
                # validation and must not be bypassed by weakening redaction.
                intent="Replace the evidenced unhealthy pod",
                expected_postcondition=(
                    f"Within fixture, fixture-controller-{i}'s replacement is Ready "
                    f"and fixture-service-{i} health recovers."
                ),
            )
    tool_name = candidates[0]["tool_name"]
    tool = SimpleNamespace(name=tool_name.replace(".", "_"), gateway_tool_name=tool_name,
                           gateway_risk_level="write", is_read_only=False)
    permission = GatewayPermissionMiddleware(flow_signer=kernel._sign_flow_execution)
    audits, staged, approved, postchecks, diagnoses = [], [], [], [], []

    class UserMessage:
        def __init__(self, name, content):
            self.name, self.content = name, content

    class ScriptedAgent:
        toolkit = SimpleNamespace(tool_groups=[SimpleNamespace(tools=[tool])])

        async def reply(self, inputs, structured_schema=None):
            properties = (structured_schema or {}).get("properties", {})
            structured = None
            if "steps" in properties:
                structured = {"steps": candidates}
            elif "met" in properties:
                assert len(approved) == 1
                assert records.load_for_session(session)[0]["status"] == "succeeded"
                postchecks.append(current_plan_step())
                structured = {"met": postcondition_met,
                              "evidence": "Deterministic post-execution observation"}
            elif current_agent_role_value() == "diagnostician":
                diagnoses.append(len(approved))
            evidence = "Deterministic diagnosis fixture"
            if receipt_mode.startswith("deny_first"):
                evidence = "Synthetic read evidence: " + "; ".join(
                    f"fixture/fixture-pod-{i} is unhealthy, owned by fixture-controller-{i}; "
                    f"fixture-service-{i} health is degraded"
                    for i in range(1, len(candidates) + 1)
                )
            return SimpleNamespace(content=evidence, structured_output=structured)

        async def reply_stream(self, inputs):
            assert current_agent_role_value() == "executor"
            if isinstance(inputs, UserConfirmResultEvent):
                assert len(inputs.confirm_results) == 1
                for result in inputs.confirm_results:
                    if not result.confirmed:
                        assert not EXECUTION_REQUESTS.get()
                        continue
                    envelope = EXECUTION_REQUESTS.get()[result.tool_call.id]
                    assert envelope["owner_user_id"] == "alice"
                    assert envelope["decider_user_id"] == "bob"
                    assert envelope["approval_kind"] == "action"
                    assert not {"agent_role", "plan_id", "step_index"} & envelope.keys()
                    approved.append(dict(envelope))
                    if receipt_mode != "missing":
                        # This test-only fixture substitutes for a completed worker
                        # result. It is never exposed through an API or runtime flag.
                        records.save_receipt(envelope["confirm_id"], envelope["call_id"], {
                            "status": "failed" if receipt_mode == "failed" else "succeeded",
                            "completed_at": datetime.now(timezone.utc).isoformat(),
                        }, digest_match=receipt_mode != "digest_mismatch")
                # Even this terminal must be withheld if receipt validation fails.
                yield {"type": "REPLY_END"}
                return
            context = current_plan_step()
            assert context is not None or receipt_mode == "deny_first_one"
            assert CONFIRMATION_REGISTRY.peek_parked(session) is None
            index = context.step_index if context else 1
            staged.append(index)
            call = ToolCallBlock(id=str(uuid4()), name=tool.name,
                                 input=json.dumps(candidates[index - 1]["arguments"]))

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
        from test_schema_guided_composition import POD_SCHEMA
        schema = POD_SCHEMA if receipt_mode.startswith("deny_first") else {
            "type": "object", "properties": {"step": {"type": "integer"}},
            "required": ["step"], "additionalProperties": False,
        }
        return [{"name": tool_name, "risk_level": "write", "parameters_schema": schema}]

    monkeypatch.setattr(kernel, "ensure_agent", ensure)
    monkeypatch.setattr(kernel, "_snapshot_state", lambda *a, **k: None)
    monkeypatch.setattr(routes, "get_runtime_kernel", lambda: kernel)
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", discover)
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discover)
    for module in ("agent_service.runtime_kernel", "agent_service.services.audit_emitter"):
        monkeypatch.setattr(module + ".emit_audit_event", lambda settings, event: audits.append(event))

    def frames(response):
        assert response.status_code == 200, response.text
        result = [json.loads(line[6:]) for line in response.text.splitlines()
                  if line.startswith("data: ")]
        assert result and all("agent_role" not in frame for frame in result)
        return result

    def requested():
        return [event for event in audits if event["event_type"] == "execution_requested"]

    client = TestClient(create_app())
    headers = {"X-User-ID": "alice", "Authorization": "Bearer fixture-owner",
               "X-Request-ID": "spec083-route-proof"}
    created = client.post("/api/v2/sessions", headers=headers)
    assert created.status_code == 201
    session = created.json()["session_id"]

    def history():
        return routes.SESSION_STORE.load_plan_exports(routes.get_session(session))

    try:
        review = frames(client.get("/api/v2/chat/stream", headers=headers, params={
            "session_id": session,
            "message": ("Recover the evidenced unhealthy fixture pods in order"
                        if receipt_mode.startswith("deny_first") else "increment the fixture twice"),
            "remediation_intent": "true", "remediation_profile": STAGEABLE,
        }))[-1]
        composition = [e for e in audits if e["details"].get("phase") == "remediation_composition"]
        assert composition[-1]["details"]["plan_source"] == "freeform"
        assert composition[-1]["request_id"] == "spec083-route-proof"
        if receipt_mode == "deny_first_one":
            first = review
            assert first["type"] == "confirmation_request"
            assert "plan_id" not in first
        else:
            assert review["type"] == "clarification_request"
            assert approved == staged == requested() == []
            assert [s.arguments for s in PLAN_REGISTRY.get(session).plan.steps] == [c["arguments"] for c in candidates]
            first = frames(client.post(f"/api/v2/sessions/{session}/clarification/answer",
                headers=headers, json={"clarification_id": review["clarification_id"], "answers": [{
                    "question": review["questions"][0]["question"], "selected": ["Continue"],
                }]}))[-1]
            assert first["type"] == "confirmation_request" and first["step_index"] == 1
            assert first["step_count"] == 2
        assert len(first["pending_calls"]) == 1
        assert first["pending_calls"][0]["tool_name"] == tool_name
        if receipt_mode.startswith("deny_first"):
            assert first["pending_calls"][0]["parameters"] == candidates[0]["arguments"]
        else:
            # Unknown test-tool parameters are masked on the wire; raw parked
            # calls remain exact for signing. Do not weaken display redaction.
            assert first["pending_calls"][0]["parameters"] == {"step": "***"}
        parked = CONFIRMATION_REGISTRY.peek_parked(session)
        assert parked.pending_calls_payload()[0]["parameters"] == candidates[0]["arguments"]
        assert staged == [1] and approved == requested() == []
        assert records.load_for_session(session) == []
        pending = CONFIRMATION_RECORD_STORE.load_pending_for_session(session)
        assert pending["confirm_id"] == first["confirm_id"] and pending["decision"] is None
        assert diagnoses and set(diagnoses) == {0}
        assert history() == [], "review/Continue/park are not terminal exports"

        def confirm(card, decision):
            return client.post("/api/v2/chat/confirm", headers={
                "X-User-ID": "bob", "Authorization": "Bearer fixture-approver",
            }, json={
                "session_id": session, "confirm_id": card["confirm_id"], "decision": decision,
            })

        if receipt_mode.startswith("deny_first"):
            frames(confirm(first, "deny"))
            assert approved == requested() == []
            assert records.load_for_session(session) == []
            assert staged == [1]
            assert PLAN_REGISTRY.get(session) is None
            assert CONFIRMATION_REGISTRY.peek_parked(session) is None
            return

        if receipt_mode == "missing_owner":
            parked.requester_delegated_token = None
        resumed = frames(confirm(first, "approve"))
        assert len(approved) == len(requested()) == len(records.load_for_session(session)) == 1
        assert approved[0]["confirm_id"] == first["confirm_id"]
        if receipt_mode == "missing_owner":
            assert resumed[-1]["type"] == "error"
            assert "missing_identity" in resumed[-1]["message"]
            assert postchecks == [] and set(diagnoses) == {0} and staged == [1]
            assert PLAN_REGISTRY.get(session) is None
            assert CONFIRMATION_REGISTRY.peek_parked(session) is None
            return
        if receipt_mode != "succeeded":
            assert resumed[-1]["type"] == "error"
            assert not any(f["type"] in {"confirmation_request", "message_end"} for f in resumed)
            assert postchecks == [] and set(diagnoses) == {0} and staged == [1]
            assert PLAN_REGISTRY.get(session) is None
            assert CONFIRMATION_REGISTRY.peek_parked(session) is None
            snapshot = history()[0]
            assert snapshot["outcome"] == "failed"
            assert [s["execution"] for s in snapshot["steps"]] == ["unknown", "not_executed"]
            assert all(s["postcondition"] == "not_checked" for s in snapshot["steps"])
            return

        assert len(postchecks) == 1 and postchecks[0].step_index == 1
        assert set(diagnoses) == {0, 1}, "fresh diagnosis must follow the receipt"
        if not postcondition_met:
            assert resumed[-1]["type"] == "clarification_request"
            assert not any(f["type"] == "confirmation_request" for f in resumed)
            assert staged == [1] and PLAN_REGISTRY.get(session).diverged
            replan = resumed[-1]
            assert history()[0]["outcome"] == "diverged"
            frames(client.post(f"/api/v2/sessions/{session}/clarification/answer", headers=headers,
                json={"clarification_id": replan["clarification_id"], "answers": [{
                    "question": replan["questions"][0]["question"], "selected": ["Stop"],
                }]}))
        else:
            second = resumed[-1]
            assert second["type"] == "confirmation_request" and second["step_index"] == 2
            assert second["plan_id"] == first["plan_id"] and second["step_count"] == 2
            assert second["confirm_id"] != first["confirm_id"] and len(second["pending_calls"]) == 1
            assert staged == [1, 2]
            pending = CONFIRMATION_RECORD_STORE.load_pending_for_session(session)
            assert pending["confirm_id"] == second["confirm_id"]
            assert pending["decision"] is None and pending["decider_user_id"] is None
            before = records.load_for_session(session)
            assert confirm(first, "approve").status_code == 409
            park = CONFIRMATION_REGISTRY.peek_parked(session)
            assert park.confirm_id == second["confirm_id"] and not park.claimed
            assert records.load_for_session(session) == before
            assert history() == []
            resolved = frames(confirm(second, second_decision))
            assert resolved[-1]["type"] == "message_end"
            if second_decision == "deny":
                assert records.load_for_session(session) == before
            else:
                assert len(records.load_for_session(session)) == 2
        assert PLAN_REGISTRY.get(session) is None
        assert CONFIRMATION_REGISTRY.peek_parked(session) is None
        expected_count = 2 if second_decision == "approve" else 1
        assert len(approved) == len(requested()) == expected_count
        snapshot, = history()
        assert snapshot["plan_id"] == first["plan_id"]
        assert snapshot["outcome"] == ("aborted" if not postcondition_met else
                                       "completed" if second_decision == "approve" else "denied")
        assert [s["execution"] for s in snapshot["steps"]] == [
            "completed", "completed" if second_decision == "approve" else "not_executed"]
        assert [s["postcondition"] for s in snapshot["steps"]] == [
            "confirmed" if postcondition_met else "not_confirmed", "not_checked"]
        assert len(postchecks) == 1, "final execution must not invent a postcondition check"
    finally:
        CONFIRMATION_REGISTRY._by_session.pop(session, None)
        PLAN_REGISTRY.clear(session)
        client.delete("/api/v2/sessions/" + session, headers=headers)
        client.close()


def _positive_module():
    import importlib.util
    import sys
    name = "positive_composition_acceptance"
    spec = importlib.util.spec_from_file_location(name, SCRIPT.with_name("positive_composition.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("fault", [None, "budget", "whole_catalog_compatible",
    "target_owner_health_evidence", "freeform_enabled", "distinct_approver",
    "no_winning_template", "provider_compatible", "declared", "template", "refusal",
    "actions", "postconditions", "review", "card", "deny", "complete",
    "execution_requested", "execution_completed", "approvals", "mutation_cards", "pending"])
def test_positive_mode_mocked_state_machine(fault):
    from contextlib import contextmanager
    m = _positive_module()
    one = {"tool_name": "k8s.delete_pod", "arguments": {"name": "p1", "namespace": "fixture"}}
    two = {"tool_name": "k8s.delete_pod", "arguments": {"name": "p2", "namespace": "fixture"}}
    authorization = m.Authorization("offline", "fixture", "fixture", 20, 100000, 120,
                                    ((one,), (one, two)), "deny/dispose/delete")
    calls = []
    class Adapter:
        @contextmanager
        def enforced_provider_budget(self, authorization):
            calls.append("budget")
            if fault == "budget":
                raise m.Blocked("budget_unavailable")
            yield
        def preflight(self, authorization):
            calls.append("preflight")
            return {key: key != fault for key in ("whole_catalog_compatible",
                "target_owner_health_evidence", "freeform_enabled", "distinct_approver",
                "no_winning_template", "provider_compatible")}
        def create_session(self, authorization):
            calls.append("create")
            return "fixture"
        def compose(self, session, expected, authorization):
            calls.append("compose")
            self.expected = expected
            return {"source": fault if fault in {"declared", "template", "refusal"} else "freeform",
                "actions": [] if fault == "actions" else list(expected),
                "review_id": "review" if len(expected) == 2 and fault != "review" else None,
                "card": self.card() if len(expected) == 1 else None}
        def review_postconditions(self, *args):
            return fault != "postconditions"
        def card(self):
            return {"confirm_id": "card", "status": "pending",
                    "calls": [] if fault == "card" else [self.expected[0]]}
        def continue_owner_review(self, *args):
            calls.append("continue_owner_review")
            return self.card()
        def deny(self, *args):
            calls.append("deny")
            if fault == "deny":
                raise m.Blocked("deny_failed")
        def family_evidence(self, session):
            result = dict(complete=True, execution_requested=0, execution_completed=0,
                          approvals=0, mutation_cards=1, pending=0)
            if fault in result:
                result[fault] = False if fault == "complete" else result[fault] + 1
            return result
        def dispose_and_delete(self, session):
            calls.append("cleanup")
    if fault:
        with pytest.raises(m.Blocked):
            m.run_positive(Adapter(), authorization)
    else:
        proofs = m.run_positive(Adapter(), authorization)
        assert [p["steps"] for p in proofs] == [1, 2]
        assert calls.count("continue_owner_review") == 1
        assert calls.count("deny") == 2
    assert calls.count("create") == calls.count("cleanup")
    assert "approve" not in calls


def test_positive_cli_has_no_flag_or_filename_authorization_bypass(monkeypatch):
    m = _positive_module()
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("no I/O before budget enforcement")
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(urllib.request, "build_opener", forbidden)
    monkeypatch.setenv("LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN", "1")
    with pytest.raises(SystemExit, match="POSITIVE_COMPOSITION_BLOCKED"):
        m.main()
    assert attempts == []
