"""Drive the real agent invocation seam against a live worker, without an LLM.

This probe launches the *actual* product code paths that a resumed mutating turn
exercises when durable admission is enabled:

* ``gateway_tools._make_tool_fn`` -> ``tool_fn`` -> ``_invoke_v3``
* ``execution_invocation.coordinate_v3_invocation`` (register -> handoff_original
  -> durably accept -> mint the single-use secret-release permit)
* ``ToolEvidenceMiddleware.on_acting`` including the SPEC-063 R-4 secret-release
  permit gate (``_permit_secret_release``).

Nothing about policy/HITL or the middleware release seam is mocked away; the only
substitution is the model, replaced by one deterministic scripted tool call. Only
bounded, safe facts leave this process (counts, closed enums, ids, digests) — never
raw tool output, secret material, or exception text — so the parent test can assert
on them and write an allowlisted evidence record.

It is the cross-product sibling of ``agent_ledger_probe.py`` (pure ledger ops) and
``agent_release_probe.py`` (middleware release predicate in isolation).
"""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from types import SimpleNamespace
from uuid import uuid4

os.environ["OTEL_SDK_DISABLED"] = "true"
logging.disable(logging.CRITICAL)

from agentscope.message import ToolCallBlock
from agentscope.tool import ToolResponse

from agent_service.services.execution_protocol import ProtocolError, iso
from agent_service.services.execution_recovery import ExecutionRecovery
from agent_service.services.execution_run_guard import CURRENT_RUN_GUARD, bind_run
from agent_service.services.execution_signing import build_requests, sign_envelope
from agent_service.services.execution_worker_client import handoff_original
from agent_service.services.hitl_confirmations import ConfirmationRegistry
from agent_service.services.kernel_middleware import (
    PENDING_RELEASE_DELIVERIES, RELEASE_PERMITS, TOOL_EVIDENCE_SINK,
    ToolEvidenceMiddleware,
)
from agent_service.tools.gateway_tools import (
    DELEGATED_TOKEN, EXECUTION_AUDIT_CONTEXT, EXECUTION_REQUESTS, _make_tool_fn,
)

# Launched as a script, so its own directory is already sys.path[0]; the explicit
# insert also keeps this import working under ``python -m``. host_clock is
# stdlib-only at import time, so sharing it costs the agent venv nothing.
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_clock


def _settings(data):
    return SimpleNamespace(
        execution_signing_key=data["key"],
        execution_handoff_token=data["key"],
        execution_worker_url=data.get("worker_url", ""),
        execution_worker_timeout_seconds=data.get("timeout", 10),
        execution_gateway_url=data.get("gateway_url", ""),
    )


def _sign(data, recovery, run_id, session_id, owner, decider, call_id):
    """Sign one action envelope through the real preparation path."""
    tool_name = data.get("tool_name", "test.increment")
    parameters = data.get("parameters", {})
    pending = ConfirmationRegistry().register(
        session_id, owner, "probe-reply",
        [ToolCallBlock(id=call_id, name=tool_name, input=json.dumps(parameters))], 600)
    envelope = build_requests(pending, decider, data["key"], run_id=run_id,
                              admission_epoch=data["epoch"], lifetime_seconds=900)[0]
    # Admission compares requested_at against the DATABASE clock, so a
    # host-stamped requested_at reads as request_not_yet_valid on a live
    # cross-product run. Measure that offset instead of budgeting for it. This
    # probe runs in its own interpreter under the agent venv, so it cannot
    # inherit the harness-wide clock and measures against its own dsn, which is
    # the live store; the outage legs pass an unreachable recovery_dsn instead.
    # Lifetime stays under the 900s max.
    offset = host_clock.measure(host_clock.dsn_query(data["dsn"]))
    database_now = datetime.now(timezone.utc) + timedelta(seconds=offset)
    backdated = database_now - timedelta(seconds=data.get("backdate_seconds", 30))
    envelope["requested_at"] = iso(backdated)
    envelope["expires_at"] = iso(backdated + timedelta(seconds=600))
    envelope["signature"] = sign_envelope(envelope, data["key"])
    return envelope, tool_name, parameters


async def _invoke(data):
    log_probe = None
    if data.get("canaries"):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from support.processes import CanaryLogProbe
        log_probe = CanaryLogProbe(data["canaries"])
        log_probe.install()
    dsn = data.get("recovery_dsn", data["dsn"])
    recovery = ExecutionRecovery(dsn, data["key"], data["epoch"], admission_enabled=True)
    session_id = data.get("session_id") or str(uuid4())
    owner = data.get("owner_user_id", "test-owner")
    decider = data.get("decider_user_id", "test-decider")
    call_id = data.get("call_id") or str(uuid4())
    attempt_request_id = data.get("attempt_request_id", "agent-original")
    # The disposable harness uses one token for the handoff auth, the signing
    # key, and the gateway/target auth, so the delegated credential defaults to
    # it (mirroring support.ledger.body). A test may still override it.
    delegated = data.get("delegated_token", data["key"])
    read_only = bool(data.get("read_only"))

    run_id = data.get("run_id")
    execution_id = None
    if read_only:
        # A read-tier call keeps its existing direct gateway path: no run, no
        # admission, no ledger. F-18 proves reads stay available during an outage.
        envelope = None
        tool_name = data.get("tool_name", "test.increment")
        parameters = data.get("parameters", {})
        guard = None
    else:
        if run_id is None:
            run_id = recovery.create_run(session_id, owner)
        envelope, tool_name, parameters = _sign(data, recovery, run_id, session_id,
                                                owner, decider, call_id)
        execution_id = envelope["execution_id"]
        guard = bind_run(recovery, session_id, owner, run_id=run_id)
        if data.get("pre_stopped"):
            guard.durable_stop("run_stopped")

    settings = _settings(data)
    observe_original = None
    trace = None
    if data.get("authoring"):
        from agent_service import runtime_kernel
        from agent_service.services.authoring_trace import PostgresAuthoringTraceStore, make_trace_step
        trace = PostgresAuthoringTraceStore(data["dsn"])
        trace.initialize()
        assert trace.append_step(make_trace_step(
            session_id=session_id, tool_name=tool_name, args=parameters,
            execution_id=execution_id, confirm_id=envelope["confirm_id"],
            captured_at=envelope["requested_at"]))
        runtime_kernel.AUTHORING_TRACE_STORE = trace
        from agent_service.runtime_settings import RuntimeSettings
        kernel = runtime_kernel.AgentKernel(settings=RuntimeSettings(execution_signing_key=data["key"]))
        observe_original = kernel._observe_original_step_origin
    # F-23 replay: prime the claim+receipt through the *real* coordinator steps
    # (register, then one durable handoff) so the middleware pass below re-hands
    # the same envelope and the worker answers metadata-only (status_only). The
    # agent then classifies metadata_replay -> uncertainty, mints no permit, and
    # the held delivery is never released. Inert unless ``replay`` is requested.
    if data.get("replay") and guard is not None:
        guard.recovery.register(envelope, attempt_request_id)
        await handoff_original(envelope, parameters, delegated, settings, attempt_request_id)
    frames = []

    class Sink:
        async def put(self, frame):
            frames.append(frame)

    held = {"delivery_id": data.get("delivery_id") or str(uuid4()), "channel": "portal_copy",
            "expires_at": "2099-01-01T00:00:00Z"}
    tool_fn = _make_tool_fn(data.get("gateway_url") or data.get("worker_url", ""),
                            tool_name, "probe tool", is_read_only=read_only)
    call = ToolCallBlock(id=call_id, name=tool_name, input=json.dumps(parameters))
    agent = SimpleNamespace(toolkit=SimpleNamespace(tool_groups=[
        SimpleNamespace(tools=[SimpleNamespace(name=tool_name, gateway_tool_name=tool_name)])]))

    original_results = []
    signing_input = json.dumps(parameters, sort_keys=True)

    async def next_handler(**_kwargs):
        chunk = await tool_fn(**parameters)
        if data.get("canaries"):
            original_results.append((chunk.metadata or {}).get("gateway_result"))
        # F-23 release_race: the tool durably succeeded and _invoke_v3 stashed a
        # real single-use permit, but a stop lands before the middleware emits the
        # held delivery. The permit gate re-checks the latch immediately before
        # emission, so the reveal is barred and the permit burns unconsumed.
        if data.get("stop_before_release") and guard is not None:
            guard.mark_stopped("wait_expired")
        yield ToolResponse(content=chunk.content, metadata=chunk.metadata)

    permits: dict = {}
    tokens = [
        (TOOL_EVIDENCE_SINK, TOOL_EVIDENCE_SINK.set(Sink())),
        (PENDING_RELEASE_DELIVERIES, PENDING_RELEASE_DELIVERIES.set([held] if data.get("held") else [])),
        (RELEASE_PERMITS, RELEASE_PERMITS.set(permits)),
        (DELEGATED_TOKEN, DELEGATED_TOKEN.set(delegated)),
        (EXECUTION_REQUESTS, EXECUTION_REQUESTS.set({call_id: envelope} if envelope else {})),
        (EXECUTION_AUDIT_CONTEXT, EXECUTION_AUDIT_CONTEXT.set({
            "settings": settings, "request_id": attempt_request_id,
            "observe_original": observe_original,
            "confirm_id": envelope["confirm_id"] if envelope else None,
            "session_id": session_id, "owner_user_id": owner, "decider_user_id": decider})),
    ]
    if guard is not None:
        tokens.append((CURRENT_RUN_GUARD, CURRENT_RUN_GUARD.set(guard)))
    try:
        async for _ in ToolEvidenceMiddleware().on_acting(agent, {"tool_call": call}, next_handler):
            pass
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)

    result_frame = next((f for f in frames if f.get("type") == "tool_result"), {})
    release_count = sum(1 for f in frames if f.get("type") == "secret_delivery")
    facts = {
        "run_id": run_id, "execution_id": execution_id, "call_id": call_id,
        "session_id": session_id, "request_id": attempt_request_id,
        "frame_status": result_frame.get("status"),
        "error_code": (result_frame.get("error") or {}).get("code"),
        "release_count": release_count,
        "permit_remaining": len(permits),
        "guard_stopped": bool(guard.stopped()) if guard is not None else False,
    }
    if trace is not None:
        from agent_service.services.skill_graduation import revalidate_blast_radius
        steps = trace.load_for_session(session_id)
        assert len(steps) == 1
        assert "origin-query-canary" not in json.dumps(steps)
        facts["origin_recorded"] = steps[0]["flow_origin"] == "https://admin.test"
        facts["graduable"] = revalidate_blast_radius(
            steps, target="https://admin.test",
            recovery_page=recovery.owner_session_recovery(session_id, owner)).graduable
    if execution_id is not None:
        view = recovery.lookup(execution_id)
        facts.update({
            "recovery_availability": view["availability"],
            "recovery_state": view["state"],
            "recovery_run_stopped": view["run_stopped"],
            "receipt_status": (view.get("receipt") or {}).get("status"),
            "target_verification_required": view["target_verification_required"],
            "observation_kinds": sorted({f["kind"] for f in view["observations"]}),
        })
    if log_probe is not None:
        from agent_service.services.execution_signing import canonical_digest
        facts.update(
            frames_canary_free=not any(value in json.dumps(frames) for value in data["canaries"]),
            logs_canary_free=log_probe.leaked == 0, logs_scanned=log_probe.seen,
            signing_input_unchanged=json.dumps(parameters, sort_keys=True) == signing_input,
            args_digest_matches=envelope["args_digest"] == canonical_digest(parameters),
            original_digest_matches=(view["receipt"] is None or (
                len(original_results) == 1 and canonical_digest(original_results[0]) == view["receipt"]["outcome_digest"])),
        )
    return facts


def _plan_product_paths():
    products = Path(__file__).resolve().parents[4]
    for product in ("platform-gateway", "audit-service"):
        sys.path.insert(0, str(products / product / "src"))


async def _recover_plan_audit(data):
    """Reconstruct only from PostgreSQL, with no live plan or captured events."""
    _plan_product_paths()
    from audit_service.schemas.audit import AuditQuery
    from audit_service.services.audit_store import PostgresAuditStore

    store = PostgresAuditStore(data["dsn"])
    events, cursor = [], None
    while True:
        page = await store.query(AuditQuery(session_id=data["session_id"]), cursor, 3)
        events.extend(e for e in page.events if e.details.get("plan_id") == data["plan_id"])
        cursor = page.next_cursor
        if cursor is None:
            break
    await store.close()
    steps = []
    for index in (1, 2):
        chain = [e for e in events if e.details.get("step_index") == index]
        assert chain and all(e.details["step_count"] == 2 and e.details["stage"] == 1 for e in chain)
        confirmations = {e.details["confirm_id"] for e in chain if e.details.get("confirm_id")}
        assert len(confirmations) == 1
        staged = [e for e in chain if e.details.get("phase") == "staging"]
        assert len(staged) == 1 and staged[0].agent_role == "executor"
        assert staged[0].username == "alice"
        decisions = [e for e in chain if e.event_type == "confirmation_decided"]
        blocked = [e for e in decisions if e.details.get("blocked")]
        assert len(blocked) == 1 and blocked[0].outcome == "deny"
        assert blocked[0].details["blocked_reason"] == "self_approval"
        applied = [e for e in decisions if not e.details.get("blocked")]
        assert len(applied) == 1 and applied[0].username == "bob"
        assert all(e.agent_role is None for e in decisions)
        requested = [e for e in chain if e.event_type == "execution_requested"]
        completed = [e for e in chain if e.event_type == "execution_completed"]
        approved = applied[0].details["decision"] == "approve"
        assert len(requested) == len(completed) == int(approved)
        if approved:
            assert requested[0].details["execution_id"] == completed[0].details["execution_id"]
            assert all(e.agent_role == "executor" and e.username == "bob" for e in requested + completed)
        diagnosis = [e for e in chain if e.details.get("phase") == "post_execution_diagnosis"]
        if index == 1:
            assert {e.event_type for e in diagnosis} == {"chat_started", "chat_completed"}
            assert all(e.agent_role == "diagnostician" and e.username == "alice" for e in diagnosis)
        steps.append({"step_index": index, "confirm_id": next(iter(confirmations)),
                      "decision": applied[0].details["decision"], "executions": len(completed)})
    assert steps[0]["confirm_id"] != steps[1]["confirm_id"]
    return {"steps": steps, "audit_reconstructed": True}


def _plan(data):
    """SPEC-081: scripted SDK, real review/confirm routes, signer and worker.

    Discovery and diagnosis are deterministic fixture inputs. Permission ASK,
    park/claim, per-step orchestration, signed invocation and Postgres receipt
    acceptance are product code. The gateway approval service bridges to the
    real internal agent routes via an in-process HTTP transport. Token validation
    and outer route policy admission remain covered by the gateway product suite.
    """
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from fastapi import HTTPException
    import httpx
    _plan_product_paths()
    from agent_service.app import create_app
    from functools import partial
    import prometheus_client
    # These products normally have separate processes and metric registries.
    # Keep real counters, isolated while importing the gateway into this probe.
    gateway_metrics = prometheus_client.CollectorRegistry()
    with (patch.object(prometheus_client, "Counter", partial(prometheus_client.Counter, registry=gateway_metrics)),
          patch.object(prometheus_client, "Histogram", partial(prometheus_client.Histogram, registry=gateway_metrics))):
        from platform_gateway.core.config import PlatformGatewaySettings
        from platform_gateway.schemas.api import IdentityContext
        from platform_gateway.services import gateway_service
    from audit_service.schemas.audit import AuditEvent
    from audit_service.services.audit_store import PostgresAuditStore
    from agentscope.event import RequireUserConfirmEvent, UserConfirmResultEvent
    from agentscope.message import ToolCallState
    from agentscope.permission import PermissionBehavior, PermissionDecision
    from agent_service.runtime_kernel import AgentKernel
    from agent_service.runtime_settings import RuntimeSettings
    from agent_service.services import execution_signing
    from agent_service.services.agent_role import current_agent_role_value
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
    from agent_service.services.kernel_middleware import GatewayPermissionMiddleware
    from agent_service.services.plan_context import current_plan_step

    kernel = AgentKernel(settings=RuntimeSettings(
        api_key="fixture", tool_gateway_url=data["gateway_url"],
        remediation_plan_freeform_enabled=True, execution_signing_key=data["key"],
        execution_worker_url=data["worker_url"], execution_handoff_token=data["key"],
        execution_worker_timeout_seconds=20, execution_admission_enabled=True,
        execution_state_db_url=data["dsn"], execution_admission_epoch=data["epoch"]))
    recovery = kernel._execution_recovery()
    candidates = [dict(tool_name="test.increment", arguments={"step": i},
                       intent=f"Increment fixture counter for step {i}",
                       expected_postcondition=f"Counter increment {i} observed") for i in (1, 2)]
    tool = SimpleNamespace(name="test_increment", gateway_tool_name="test.increment",
                           gateway_risk_level="write", is_read_only=False)
    permission = GatewayPermissionMiddleware(flow_signer=kernel._sign_flow_execution)
    envelopes, audits, staging_roles = [], [], []
    kernel_errors = []
    remember_error = kernel.remember_error

    def capture_error(exc, *args):
        import traceback
        location = traceback.extract_tb(exc.__traceback__)[-1]
        kernel_errors.append((type(exc).__name__, Path(location.filename).name, location.lineno))
        return remember_error(exc, *args)
    offset = host_clock.measure(host_clock.dsn_query(data["dsn"]))

    def database_now():
        # Inject the measured clock only; production build_requests still signs
        # the complete envelope once, with no post-signature envelope mutation.
        return iso(datetime.now(timezone.utc) + timedelta(seconds=offset - 2))

    async def discover(*args, **kwargs):
        return [{"name": "test.increment", "risk_level": "write", "parameters_schema": {
            "type": "object", "properties": {"step": {"type": "integer"}},
            "required": ["step"], "additionalProperties": False,
        }}]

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
                assert len(envelopes) == 1
                assert recovery.lookup(envelopes[0]["execution_id"])["receipt"]["status"] == "succeeded"
                structured = {"met": True, "evidence": "deterministic postcondition fixture"}
            return SimpleNamespace(content="deterministic diagnosis fixture", structured_output=structured)

        async def reply_stream(self, inputs):
            if isinstance(inputs, UserConfirmResultEvent):
                assert current_agent_role_value() == "executor"
                assert len(inputs.confirm_results) == 1
                for result in inputs.confirm_results:
                    if not result.confirmed:
                        continue
                    call = result.tool_call
                    call.state = ToolCallState.ALLOWED

                    async def allowed(**kwargs):
                        return PermissionDecision(behavior=PermissionBehavior.ALLOW, message="Confirmed fixture call")

                    decision = await permission.on_check_permission(
                        self, {"tool": tool, "tool_call": call}, allowed)
                    assert decision.behavior == PermissionBehavior.ALLOW
                    envelope = EXECUTION_REQUESTS.get()[call.id]
                    assert envelope["approval_kind"] == "action"
                    assert envelope["owner_user_id"] == "alice"
                    assert envelope["decider_user_id"] == "bob"
                    assert not {"agent_role", "plan_id", "step_index"} & envelope.keys()
                    envelopes.append(dict(envelope))
                    fn = _make_tool_fn(data["gateway_url"], "test.increment", "fixture", is_read_only=False)

                    async def execute(**kwargs):
                        chunk = await fn(**json.loads(call.input))
                        yield ToolResponse(content=chunk.content, metadata=chunk.metadata)

                    async for _ in ToolEvidenceMiddleware().on_acting(self, {"tool_call": call}, execute):
                        pass
                yield {"type": "REPLY_END"}
            else:
                context = current_plan_step()
                assert context is not None
                staging_roles.append(current_agent_role_value())
                call = ToolCallBlock(id=str(uuid4()), name=tool.name,
                                     input=json.dumps(candidates[context.step_index - 1]["arguments"]))

                async def unexpected(**kwargs):
                    raise AssertionError("fixture write must ASK")

                decision = await permission.on_check_permission(
                    self, {"tool": tool, "tool_call": call}, unexpected)
                assert decision.behavior == PermissionBehavior.ASK
                yield RequireUserConfirmEvent(reply_id=str(uuid4()), tool_calls=[call])

    agent = ScriptedAgent()

    async def ensure(*args, **kwargs):
        return agent, UserMessage, "fixture"

    app = create_app()
    client = TestClient(app)
    headers = {"X-User-ID": "alice", "Authorization": f"Bearer {data['key']}"}

    def frames(response):
        assert response.status_code == 200
        return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]

    def requested_count():
        return sum(event["event_type"] == "execution_requested" for event in audits)

    phase = "setup"
    try:
        with (patch("agent_service.api.v2.routes.get_runtime_kernel", lambda: kernel),
              patch.object(kernel, "ensure_agent", ensure),
              patch.object(kernel, "remember_error", capture_error),
              patch.object(kernel, "_snapshot_state", lambda *a, **k: None),
              patch("agent_service.tools.gateway_tools.discover_tools", discover),
              patch("agent_service.tools.gateway_tools.discover_composition_tools", discover),
              patch.object(execution_signing, "_utc_now_iso", database_now),
              patch("agent_service.runtime_kernel.emit_audit_event", lambda settings, event: audits.append(event)),
              patch("agent_service.services.audit_emitter.emit_audit_event", lambda settings, event: audits.append(event)),
              patch.object(gateway_service, "emit_audit_event", lambda settings, event: audits.append(event))):
            phase = "review"
            created = client.post("/api/v2/sessions", headers=headers)
            assert created.status_code == 201
            session = created.json()["session_id"]
            review = frames(client.get("/api/v2/chat/stream", headers=headers, params={
                "session_id": session, "message": "increment the fixture twice",
                "remediation_intent": "true", "remediation_profile": "k8s-pod-degradation"}))[-1]
            assert review["type"] == "clarification_request"
            assert requested_count() == 0 and envelopes == [] and staging_roles == []
            phase = "continue"
            first = frames(client.post(f"/api/v2/sessions/{session}/clarification/answer", headers=headers,
                json={"clarification_id": review["clarification_id"], "answers": [{
                    "question": review["questions"][0]["question"], "selected": ["Continue"]}]}))[-1]
            assert first["type"] == "confirmation_request" and first["step_index"] == 1
            assert len(first["pending_calls"]) == 1 and requested_count() == 0

            async def fetch_pending(settings, request_id, user_id, session_id):
                response = client.get("/api/v2/chat/pending-confirmation",
                                      params={"session_id": session_id},
                                      headers={**headers, "X-User-ID": user_id})
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                return response.json()

            async def open_confirm(settings, request_id, user_id, session_id, confirm_id,
                                   decision, delegated_token, **kwargs):
                response = client.post("/api/v2/chat/confirm",
                    headers={**headers, "X-User-ID": user_id, "X-Request-ID": request_id},
                    json={"session_id": session_id, "confirm_id": confirm_id, "decision": decision})
                # Starlette may use httpx2; preserve the transport exception
                # family the product's httpx client maps at this boundary.
                httpx.Response(response.status_code, content=response.content,
                    request=httpx.Request("POST", "http://agent.test/api/v2/chat/confirm")).raise_for_status()

                async def stream():
                    for line in response.text.splitlines():
                        if line.startswith("data: "):
                            yield line + "\n\n"
                return stream()

            def confirm(card, decision, user="bob"):
                async def bridge():
                    with (patch.object(gateway_service.agent_client, "fetch_pending_confirmation", fetch_pending),
                          patch.object(gateway_service.agent_client, "open_chat_confirm_stream", open_confirm)):
                        try:
                            response = await gateway_service.chat_confirm(
                                PlatformGatewaySettings(), str(uuid4()),
                                IdentityContext(subject=user, username=user, roles=["approver"]),
                                session, card["confirm_id"], decision, data["key"])
                            content = "".join([chunk async for chunk in response.body_iterator])
                            return httpx.Response(200, text=content)
                        except HTTPException as exc:
                            return httpx.Response(exc.status_code)
                return asyncio.run(bridge())

            phase = "approve-first"
            assert confirm(first, "approve", user="alice").status_code == 403
            assert requested_count() == 0
            second = frames(confirm(first, "approve"))[-1]
            assert second["type"] == "confirmation_request" and second["step_index"] == 2
            assert second["confirm_id"] != first["confirm_id"]
            assert second["plan_id"] == first["plan_id"]
            assert len(second["pending_calls"]) == 1
            assert requested_count() == len(envelopes) == 1
            before = recovery.lookup(envelopes[0]["execution_id"])["receipt"]
            assert before["status"] == "succeeded"
            phase = "stale-first"
            assert confirm(first, "approve").status_code == 409
            assert CONFIRMATION_REGISTRY.peek_parked(session).confirm_id == second["confirm_id"]
            assert not CONFIRMATION_REGISTRY.peek_parked(session).claimed
            assert requested_count() == 1
            phase = "second-decision"
            assert confirm(second, "approve", user="alice").status_code == 403
            assert requested_count() == 1
            decision = data.get("plan_decision", "deny")
            terminal = frames(confirm(second, decision))[-1]
            assert terminal["type"] == "message_end"
            expected = 1 if decision == "deny" else 2
            assert requested_count() == len(envelopes) == expected
            assert PLAN_REGISTRY.get(session) is None
            assert CONFIRMATION_REGISTRY.peek_parked(session) is None
            assert staging_roles == ["executor", "executor"]
            assert recovery.lookup(envelopes[0]["execution_id"])["receipt"] == before
            assert confirm(second, "approve").status_code in (404, 409)
            views = [recovery.lookup(e["execution_id"]) for e in envelopes]
            assert all(v["receipt"]["status"] == "succeeded" for v in views)
            assert all({"claim_committed", "worker_result", "response_accepted"}
                       <= {f["kind"] for f in v["observations"]} for v in views)
            phase = "persist-audit"

            async def persist_audit():
                store = PostgresAuditStore(data["dsn"])
                await store.initialize()
                events = [AuditEvent.model_validate(event) for event in audits]
                assert await store.add(events) == len(events)
                await store.close()
            asyncio.run(persist_audit())
            return {"execution_ids": [e["execution_id"] for e in envelopes],
                    "session_id": session, "plan_id": first["plan_id"],
                    "requested_count": requested_count(), "receipt_status": "succeeded",
                    "receipt_preserved": True, "plan_cleared": True, "staged_steps": len(staging_roles)}
    except Exception as exc:
        import traceback
        # Bounded code location only, never raw exception text or response data.
        location = traceback.extract_tb(exc.__traceback__)[-1]
        return {"ok": False, "phase": phase, "error_type": type(exc).__name__,
                "failure_file": Path(location.filename).name, "failure_line": location.lineno,
                "kernel_errors": kernel_errors[-3:]}
    finally:
        client.close()


def main(data):
    operation = data.get("operation", "invoke")
    if operation == "recover_plan_audit":
        return asyncio.run(_recover_plan_audit(data))
    if operation == "plan":
        return _plan(data)
    if operation == "invoke":
        return asyncio.run(_invoke(data))
    if operation == "recover":
        recovery = ExecutionRecovery(data.get("recovery_dsn", data["dsn"]), data["key"],
                                     data["epoch"], admission_enabled=True)
        view = recovery.lookup(data["execution_id"])
        return {"recovery_availability": view["availability"], "recovery_state": view["state"],
                "recovery_run_stopped": view["run_stopped"],
                "receipt_status": (view.get("receipt") or {}).get("status"),
                "target_verification_required": view["target_verification_required"],
                "observation_kinds": sorted({f["kind"] for f in view["observations"]})}
    raise AssertionError("unsupported probe operation")


if __name__ == "__main__":
    import sys
    try:
        result = {"ok": True, **main(json.load(sys.stdin))}
    except ProtocolError as exc:
        result = {"ok": False, "reason": exc.reason}
    result["pid"] = os.getpid()
    print(json.dumps(result))
