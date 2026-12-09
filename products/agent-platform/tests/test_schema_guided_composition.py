"""SPEC-083 production-path proofs; all discovery/provider replies are offline."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent_service.runtime_kernel import BlockingReply
from agent_service.runtime_settings import RuntimeSettings
from agent_service.services import orchestration as orch
from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
from agent_service.services.runbooks import get_profile

POD_SCHEMA = {
    "type": "object", "properties": {
        "name": {"type": "string"}, "namespace": {"type": "string"},
    }, "required": ["name"],
}
DEFINITIONS = [{"name": "k8s.delete_pod", "risk_level": "write",
                "description": "Delete one pod", "parameters_schema": POD_SCHEMA}]
STEP = {"tool_name": "k8s.delete_pod", "arguments": {"name": "bad-pod", "namespace": "fixture"},
        "intent": "replace the unhealthy pod",
        "expected_postcondition": "Within fixture, the evidenced controller's replacement is Ready and service health recovers."}


@pytest.fixture(autouse=True)
def no_external_io(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("forbidden external I/O")

    monkeypatch.setattr("httpx.AsyncClient", forbidden)
    monkeypatch.setattr("httpx.Client", forbidden)
    monkeypatch.setattr("agent_service.tools.gateway_tools.invoke_gateway_tool", forbidden)
    yield attempts
    PLAN_REGISTRY._by_session.clear()
    CONFIRMATION_REGISTRY._by_session.clear()
    assert attempts == [], "a caught exception must not hide attempted I/O"


class Kernel:
    def __init__(self, artifact):
        self.settings = RuntimeSettings(api_key="offline", tool_gateway_url="https://invalid.example",
                                        remediation_plan_freeform_enabled=True)
        self.artifact = artifact
        self.calls = []
        self.reviews = []

    async def reply_text(self, **kwargs):
        self.calls.append(kwargs)
        return BlockingReply("offline", self.artifact)

    def build_plan_review_frame(self, *args, **kwargs):
        self.reviews.append(kwargs)
        return None


async def discover(*args, **kwargs):
    return deepcopy(DEFINITIONS)


def setup_entry(monkeypatch, *, partial=False):
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_tools", discover)
    # The strict production seam is added after the behavioral red run.
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discover, raising=False)

    async def diagnose(*args, **kwargs):
        return orch.DiagnosisResult("k8s-pod-degradation", "recover fixture", "completed evidence",
                                    (), 3, 20, partial)

    monkeypatch.setattr(orch, "run_bounded_diagnosis", diagnose)


def entry(kernel, **kwargs):
    return orch.run_conversational_remediation(
        kernel, profile=get_profile("k8s-pod-degradation"), goal="recover fixture",
        session_id="s83", user_name="alice", bearer_token="owner-token", **kwargs,
    )


@pytest.mark.parametrize("artifact,partial", [
    ({"steps": [dict(STEP, arguments={"pod_name": "bad-pod"})]}, False),
    (None, False), ({}, False), ({"steps": []}, False),
    ({"steps": [STEP]}, True),
])
def test_attempted_tier2_never_falls_back_or_stages_invalid_output(monkeypatch, artifact, partial):
    setup_entry(monkeypatch, partial=partial)
    kernel = Kernel(artifact)
    try:
        result = asyncio.run(entry(kernel))
    except orch.FreeFormStepRejected:
        result = None
    assert not [c for c in kernel.calls if not c["read_only"]]
    assert not kernel.reviews
    assert result is None or result.plan is None
    assert PLAN_REGISTRY.get("s83") is None
    assert CONFIRMATION_REGISTRY.peek_parked("s83") is None
    if partial:
        assert kernel.calls == []


from agent_service.services.remediation_composition import (
    CATALOG_BYTES, OUTPUT_BYTES, PROMPT_BYTES, RAW_BYTES, SCHEMA_BYTES,
    CompositionRejected, build_catalog, bounded_json, proposal_prompt,
    redact_composition_artifact, sanitize_schema,
)


def catalog(schema=None):
    return build_catalog([dict(DEFINITIONS[0], parameters_schema=schema or POD_SCHEMA)])


def test_real_delete_pod_schema_and_no_key_repair():
    c = catalog()
    assert c.validate({"steps": [STEP]}) == (STEP,)
    assert c.validate({"steps": [dict(STEP, arguments={"name": "p"})]})
    for args in ({"pod": "p"}, {"pod_name": "p"}, {}, {"name": 2}, {"name": {"name": "p"}}):
        with pytest.raises(CompositionRejected):
            c.validate({"steps": [dict(STEP, arguments=args)]})


@pytest.mark.parametrize("node,good,bad", [
    ({"type": "string", "minLength": 2, "maxLength": 3}, "ab", "a"),
    ({"type": "integer", "minimum": 1, "maximum": 2}, 1, 3),
    ({"type": "number", "exclusiveMinimum": 1, "exclusiveMaximum": 3}, 2.5, 3),
    ({"type": "boolean"}, True, 1), ({"type": "null"}, None, False),
    ({"type": "string", "enum": ["a", "b"]}, "a", "c"),
    ({"type": "integer", "const": 3}, 3, 2),
    ({"type": "array", "items": {"type": "string"}, "minItems": 1,
      "maxItems": 2, "uniqueItems": True}, ["a"], ["a", "a"]),
    ({"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"],
      "additionalProperties": False, "minProperties": 1, "maxProperties": 1}, {"x": 1}, {"x": 1, "y": 2}),
    ({"type": "object", "additionalProperties": {"type": "integer"}}, {"x": 1}, {"x": "bad"}),
])
def test_supported_schema_constraints(node, good, bad):
    c = catalog({"type": "object", "properties": {"value": node}, "required": ["value"]})
    assert c.validate({"steps": [dict(STEP, arguments={"value": good})]})
    with pytest.raises(CompositionRejected, match="invalid_arguments"):
        c.validate({"steps": [dict(STEP, arguments={"value": bad})]})


@pytest.mark.parametrize("keyword,value", [
    ("$ref", "https://invalid.example/schema"), ("$defs", {}), ("definitions", {}),
    ("pattern", ".*"), ("patternProperties", {}), ("format", "uri"),
    ("allOf", []), ("anyOf", []), ("oneOf", []), ("not", {}),
    ("if", {}), ("then", {}), ("else", {}), ("unknown", True),
    ("dependentRequired", {}), ("unevaluatedProperties", False), ("$id", "urn:x"),
])
def test_unsupported_assertions_fail_entire_catalog(keyword, value):
    with pytest.raises(CompositionRejected):
        build_catalog(DEFINITIONS + [{"name": "other", "risk_level": "admin",
            "parameters_schema": {"type": "object", keyword: value}}])


@pytest.mark.parametrize("schema", [True, False, {}, {"type": ["object", "null"]},
    {"type": "string"}, {"type": "object", "properties": {"x": True}},
    {"type": "object", "properties": {"x": {}}},
    {"type": "object", "required": "x"},
    {"type": "object", "minProperties": -1},
    {"type": "object", "properties": {"x": {"type": "string", "minLength": "a"}}},
])
def test_malformed_schemas(schema):
    with pytest.raises(CompositionRejected):
        sanitize_schema(schema)


def test_annotations_stripped_without_changing_additional_properties():
    schema = deepcopy(POD_SCHEMA)
    schema.update(description="secret", title="secret", default={}, examples=[{}], **{"$comment": "secret"})
    schema["properties"]["name"]["default"] = "invented"
    assert sanitize_schema(schema) == POD_SCHEMA
    assert catalog(schema).validate({"steps": [dict(STEP, arguments={"name": "p", "extra": 1})]})
    schema["additionalProperties"] = False
    with pytest.raises(CompositionRejected):
        catalog(schema).validate({"steps": [dict(STEP, arguments={"name": "p", "extra": 1})]})


@pytest.mark.parametrize("definitions", [
    DEFINITIONS * 2, [dict(DEFINITIONS[0], risk_level="unknown")],
    [{"name": "x", "parameters_schema": POD_SCHEMA}],
    [dict(DEFINITIONS[0], name=" x")], [dict(DEFINITIONS[0], name="x" * 129)],
    [dict(DEFINITIONS[0], description="x" * 513)],
    [dict(DEFINITIONS[0], name=str(i)) for i in range(65)],
    [{"name": str(i), "risk_level": "read"} for i in range(257)],
])
def test_catalog_rejects_ambiguous_or_oversized_metadata(definitions):
    with pytest.raises(CompositionRejected):
        build_catalog(definitions)


def test_read_schemas_are_not_mutation_subset_and_catalog_is_copied():
    definitions = deepcopy(DEFINITIONS)
    definitions.append({"name": "read", "risk_level": "read", "parameters_schema": {"$ref": "remote"}})
    c = build_catalog(definitions)
    definitions[0]["parameters_schema"]["required"].append("other")
    assert c.names == frozenset({"k8s.delete_pod"})
    assert c.validate({"steps": [STEP]})


@pytest.mark.parametrize("artifact", [None, {}, {"steps": "bad"}, {"steps": [None]},
    {"steps": [STEP], "extra": 1}, {"steps": [dict(STEP, extra=1)]},
    {"steps": [dict(STEP, intent=" ")]}, {"steps": [dict(STEP, expected_postcondition="")]},
    {"steps": [dict(STEP, tool_name="k8s.get_pod")]},
    {"steps": [dict(STEP, tool_name="unknown")]}, {"steps": [STEP] * 6},
    {"steps": [STEP, dict(STEP, arguments={})]},
    {"steps": [dict(STEP, intent="a" * 513)]},
    {"steps": [dict(STEP, expected_postcondition="a" * 2049)]},
])
def test_entire_artifact_is_validated_before_any_normalization(artifact):
    with pytest.raises(CompositionRejected):
        catalog().validate(artifact)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), {1: "x"}, (1,), b"x", object(),
    {"x": [1] * 129}, {"x": "a" * 32769}])
def test_bounded_json_rejects_non_json_and_size(value):
    with pytest.raises(CompositionRejected):
        bounded_json(value, 32768)


def test_depth_cycles_nodes_and_utf8_bounds():
    cycle = []; cycle.append(cycle)
    deep = 0
    for _ in range(14):
        deep = [deep]
    for value in (cycle, deep, [[1] * 128 for _ in range(128)], "π" * 17000):
        with pytest.raises(CompositionRejected):
            bounded_json(value, 32768)


@pytest.mark.parametrize("mode,outcome", [("empty", "ineligible"), ("failure", "unavailable"),
    ("invalid", "invalid"), ("no-token", "ineligible"), ("partial", "ineligible"),
    ("flag", "ineligible"), ("provider", "unavailable"), ("no-proposal", "no_proposal")])
def test_typed_terminal_outcomes(monkeypatch, mode, outcome):
    setup_entry(monkeypatch)
    kernel = Kernel({"steps": []})
    if mode == "provider":
        async def failed(**kwargs):
            return BlockingReply("private provider error", failure_code="provider_unavailable")
        kernel.reply_text = failed
    async def discovery(*args, **kwargs):
        if mode == "failure":
            raise RuntimeError("private details")
        return [] if mode == "empty" else [{}] if mode == "invalid" else deepcopy(DEFINITIONS)
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discovery)
    if mode == "flag":
        from dataclasses import replace
        kernel.settings = replace(kernel.settings, remediation_plan_freeform_enabled=False)
    result = asyncio.run(orch.compose_remediation_candidates(
        kernel, profile=get_profile("k8s-pod-degradation"), goal="recover",
        diagnosis=orch.DiagnosisResult("p", "g", "d", (), 3, 20, mode == "partial"),
        session_id="s83", user_name="alice", bearer_token=None if mode == "no-token" else "owner",
    ))
    assert result.outcome == outcome
    assert "private" not in result.code
    if mode not in {"provider", "no-proposal"}:
        assert kernel.calls == []


def test_deadline_and_parent_cancellation(monkeypatch):
    setup_entry(monkeypatch)
    async def exercise(cancel):
        entered = asyncio.Event()
        kernel = Kernel(None)
        async def wait(**kwargs):
            entered.set()
            await asyncio.Event().wait()
        kernel.reply_text = wait
        kwargs = dict(profile=get_profile("k8s-pod-degradation"), goal="g",
            diagnosis=orch.DiagnosisResult("p", "g", "d", (), 3, 20, False),
            session_id="s83", user_name="alice", bearer_token="owner")
        task = asyncio.create_task(orch.compose_remediation_candidates(
            kernel, deadline=asyncio.get_running_loop().time() + (10 if cancel else .01), **kwargs))
        await entered.wait()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert (await task).code == "composition_timeout"
        assert PLAN_REGISTRY.get("s83") is None
    asyncio.run(exercise(False))
    asyncio.run(exercise(True))


def test_concurrent_token_catalogs_and_prompts_are_isolated(monkeypatch):
    async def discovery(url, token):
        await asyncio.sleep(0)
        return [dict(DEFINITIONS[0], name=token)]
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discovery)
    async def exercise():
        kernels = [Kernel({"steps": [dict(STEP, tool_name=token)]}) for token in ("one", "two")]
        results = await asyncio.gather(*(orch.compose_remediation_candidates(k,
            profile=get_profile("k8s-pod-degradation"), goal="g",
            diagnosis=orch.DiagnosisResult("p", "g", "d", (), 1, 20, False),
            session_id=token, user_name=token, bearer_token=token) for k, token in zip(kernels, ("one", "two"))))
        assert [r.names for r in results] == [frozenset({"one"}), frozenset({"two"})]
        for kernel, token in zip(kernels, ("one", "two")):
            call, = kernel.calls
            assert call["response_schema"]["properties"]["steps"]["items"]["properties"]["tool_name"]["enum"] == [token]
            assert call["read_only"] and call["bearer_token"] == token
            assert call["structured_redactor"] is redact_composition_artifact
            assert "Pod -> ReplicaSet -> Deployment" in call["message"]
            assert "Missing UID" in call["message"]
    asyncio.run(exercise())


@pytest.mark.parametrize("change", ["removed", "schema", "invalid", "failure", "flag", "disposed"])
@pytest.mark.parametrize("boundary", ["single", "review", "chain"])
def test_current_catalog_drift_blocks_each_staging_boundary(monkeypatch, change, boundary):
    from dataclasses import replace
    from test_conversational_remediation import ChainingFakeKernel
    setup_entry(monkeypatch)
    kernel = ChainingFakeKernel(Kernel(None).settings, plan_steps=[STEP] * (1 if boundary == "single" else 2))
    initial_catalog_calls = []
    drift_calls = []

    async def drift(url, token):
        drift_calls.append(token)
        if change == "failure":
            raise RuntimeError("private transport details")
        if change == "flag":
            kernel.settings = replace(kernel.settings, remediation_plan_freeform_enabled=False)
        if change == "disposed":
            PLAN_REGISTRY.clear("s83")
        if change == "removed":
            return []
        if change == "invalid":
            return [dict(DEFINITIONS[0], parameters_schema={"$ref": "remote"})]
        if change == "schema":
            return [dict(DEFINITIONS[0], parameters_schema={"type": "object", "required": ["new"]})]
        return deepcopy(DEFINITIONS)

    async def initial(url, token):
        initial_catalog_calls.append(token)
        if boundary == "single" and len(initial_catalog_calls) > 1:
            return await drift(url, token)
        return deepcopy(DEFINITIONS)

    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", initial)
    if boundary == "single":
        if change == "disposed":
            # No registry exists for a single step; disposal races are tested below
            # on the existing multi-step cursor, not a new single-step registry.
            return
        with pytest.raises(orch.FreeFormStepRejected):
            asyncio.run(entry(kernel))
    else:
        result = asyncio.run(entry(kernel))
        assert result.plan.source == "freeform" and kernel.staging_calls == []
        review_id = result.clarification_request["clarification_id"]
        CONFIRMATION_REGISTRY.claim("s83", review_id, kernel.settings.hitl_confirm_timeout)
        if boundary == "chain":
            asyncio.run(orch.stage_reviewed_plan(kernel, session_id="s83", review_confirm_id=review_id,
                user_name="alice", bearer_token="fresh-owner"))
        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", drift)
        if boundary == "review":
            with pytest.raises(orch.FreeFormStepRejected):
                asyncio.run(orch.stage_reviewed_plan(kernel, session_id="s83", review_confirm_id=review_id,
                    user_name="alice", bearer_token="fresh-owner"))
            assert CONFIRMATION_REGISTRY.peek_parked("s83") is None
        else:
            active = PLAN_REGISTRY.get("s83")
            outcome = asyncio.run(orch.chain_next_plan_step(kernel, session_id="s83", user_name="alice",
                bearer_token="fresh-owner", model_id=None, executed_confirm_id=active.parked_confirm_id,
                decision="approve"))
            assert outcome.kind in {"diverged", "none"}
        assert drift_calls == ["fresh-owner"]
    assert len(kernel.staging_calls) == (1 if boundary == "chain" else 0)
    assert PLAN_REGISTRY.get("s83") is None
    assert kernel.dispatches == []


def test_review_revalidates_remainder_and_rejects_retry(monkeypatch):
    from dataclasses import replace
    from test_conversational_remediation import ChainingFakeKernel
    setup_entry(monkeypatch)
    kernel = ChainingFakeKernel(replace(Kernel(None).settings, remediation_plan_max_steps=1),
        plan_steps=[STEP, dict(STEP, arguments={"name": "second"})])
    result = asyncio.run(entry(kernel))
    assert len(result.plan.remainder) == 1
    review_id = result.clarification_request["clarification_id"]
    CONFIRMATION_REGISTRY.claim("s83", review_id, kernel.settings.hitl_confirm_timeout)
    async def discovery(*args):
        return [dict(DEFINITIONS[0], parameters_schema={"type": "object", "properties": {
            "name": {"type": "string", "const": "bad-pod"}}})]
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discovery)
    with pytest.raises(orch.FreeFormStepRejected, match="invalid_arguments"):
        asyncio.run(orch.stage_reviewed_plan(kernel, session_id="s83", review_confirm_id=review_id,
            user_name="alice", bearer_token="current-owner"))
    with pytest.raises(ValueError, match="no longer active"):
        asyncio.run(orch.stage_reviewed_plan(kernel, session_id="s83", review_confirm_id=review_id,
            user_name="alice", bearer_token="current-owner"))
    assert kernel.staging_calls == []


@pytest.mark.parametrize("steps", [1, 2])
def test_positive_exact_staging_and_advisory_review(monkeypatch, steps):
    from test_conversational_remediation import ChainingFakeKernel
    setup_entry(monkeypatch)
    kernel = ChainingFakeKernel(Kernel(None).settings, plan_steps=[STEP] * steps)
    result = asyncio.run(entry(kernel))
    assert result.plan.source == "freeform"
    assert [s.arguments for s in result.plan.steps] == [STEP["arguments"]] * steps
    if steps == 2:
        assert kernel.staging_calls == []
        review_id = result.clarification_request["clarification_id"]
        CONFIRMATION_REGISTRY.claim("s83", review_id, kernel.settings.hitl_confirm_timeout)
        result = asyncio.run(orch.stage_reviewed_plan(kernel, session_id="s83", review_confirm_id=review_id,
            user_name="alice", bearer_token="owner-token"))
    call, = kernel.staging_calls
    assert "name='bad-pod'" in call.message
    assert "namespace='fixture'" in call.message
    assert result.staging_reply.confirmation_request is not None
    assert kernel.dispatches == []
    assert (PLAN_REGISTRY.get("s83") is not None) == (steps == 2)
    if steps == 2:
        asyncio.run(orch.chain_next_plan_step(kernel, session_id="s83", user_name="alice",
            bearer_token="owner-token", model_id=None,
            executed_confirm_id=result.staging_reply.confirmation_request["confirm_id"], decision="deny"))
        assert PLAN_REGISTRY.get("s83") is None
        assert len(kernel.staging_calls) == 1


def test_outcome_evidence_excludes_raw_content(monkeypatch, caplog):
    import json
    import logging
    setup_entry(monkeypatch)
    events = []
    monkeypatch.setattr("agent_service.services.audit_emitter.emit_audit_event", lambda s, e: events.append(e))
    kernel = Kernel({"steps": [dict(STEP, arguments={"pod": "private-password"})]})
    with caplog.at_level(logging.INFO), pytest.raises(orch.FreeFormStepRejected):
        asyncio.run(entry(kernel, request_id="request-proof"))
    records = [r for r in caplog.records if "remediation composition:" in r.getMessage()]
    assert len(records) == 1
    assert "outcome=invalid" in records[0].getMessage()
    assert "request_id=request-proof" in records[0].getMessage()
    assert events[0]["request_id"] == "request-proof"
    assert events[0]["agent_role"] == "executor"
    assert "catalog_count=1" in records[0].getMessage()
    assert "private-password" not in str(records[0].__dict__) + json.dumps(events)
    assert events[0]["event_type"] == "chat_completed"
    assert "arguments" not in events[0]["details"]


@pytest.mark.parametrize("mode", ["unconfigured", "failure"])
def test_kernel_failure_marker_preserves_unpacking(monkeypatch, mode):
    from agent_service.runtime_kernel import AgentKernel
    kernel = AgentKernel(settings=RuntimeSettings(api_key=None if mode == "unconfigured" else "offline"))
    async def failed(*args, **kwargs):
        raise RuntimeError("private-provider-details")
    monkeypatch.setattr(kernel, "ensure_agent", failed)
    reply = asyncio.run(kernel.reply_text("proposal", "s83::orch::planning", "alice", read_only=True))
    content, structured = reply
    assert content and structured is None
    assert reply.failure_code == ("provider_unconfigured" if mode == "unconfigured" else "provider_unavailable")


@pytest.mark.parametrize("body,status,code", [
    (b'[]', 200, None), (b'{}', 200, "invalid_catalog"),
    (b'[{"name":"x","name":"y"}]', 200, "invalid_catalog"),
    (b'[NaN]', 200, "invalid_catalog"), (b'[]', 503, "http"),
    (b' ' * (256 * 1024 + 1), 200, "discovery_byte_limit"),
])
def test_strict_discovery_streaming_and_no_retry(monkeypatch, body, status, code):
    import httpx
    from agent_service.tools.gateway_tools import discover_composition_tools
    seen = []
    class Response:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        def raise_for_status(self):
            if status != 200:
                raise httpx.HTTPStatusError("private", request=None, response=None)
        async def aiter_bytes(self, chunk_size):
            for start in range(0, len(body), chunk_size):
                yield body[start:start + chunk_size]
    class Client:
        def __init__(self, **kwargs):
            assert kwargs == {"timeout": 10.0, "follow_redirects": False}
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        def stream(self, method, url, headers):
            seen.append((method, url, headers))
            return Response()
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    if code:
        with pytest.raises(httpx.HTTPStatusError if code == "http" else CompositionRejected):
            asyncio.run(discover_composition_tools("https://invalid.example", "owner"))
    else:
        assert asyncio.run(discover_composition_tools("https://invalid.example", "owner")) == []
    assert seen == [("GET", "https://invalid.example/api/v2/tools", {"Authorization": "Bearer owner"})]


def test_discovery_deadline_and_missing_identity(monkeypatch):
    from agent_service.tools.gateway_tools import discover_composition_tools
    with pytest.raises(CompositionRejected, match="missing_identity"):
        asyncio.run(discover_composition_tools("https://invalid.example"))
    setup_entry(monkeypatch)
    async def slow(*args):
        await asyncio.Event().wait()
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", slow)
    monkeypatch.setattr(orch, "DISCOVERY_SECONDS", .01)
    kernel = Kernel({"steps": [STEP]})
    result = asyncio.run(entry(kernel))
    assert "composition_timeout" in result.narrative
    assert kernel.calls == []


@pytest.mark.parametrize("limit", [SCHEMA_BYTES, CATALOG_BYTES, OUTPUT_BYTES, PROMPT_BYTES, RAW_BYTES])
def test_serialized_utf8_byte_limit_is_exact_and_stable(limit):
    assert len(bounded_json("a" * (limit - 2), limit).encode()) == limit
    with pytest.raises(CompositionRejected, match="^byte_limit$"):
        bounded_json("a" * (limit - 1), limit)
    with pytest.raises(CompositionRejected, match="^byte_limit$"):
        bounded_json("π" * (limit // 2), limit)


def test_surface_byte_limits_do_not_truncate_or_strip_into_validity():
    with pytest.raises(CompositionRejected, match="byte_limit"):
        sanitize_schema(dict(POD_SCHEMA, description="a" * SCHEMA_BYTES))
    with pytest.raises(CompositionRejected, match="byte_limit"):
        build_catalog([dict(DEFINITIONS[0], unused="a" * RAW_BYTES)])
    schema = {"type": "object", "properties": {"value": {
        "type": "string", "enum": [str(i) + "a" * 700 for i in range(10)],
    }}}
    with pytest.raises(CompositionRejected, match="byte_limit"):
        build_catalog([dict(DEFINITIONS[0], name=str(i), parameters_schema=schema) for i in range(10)])
    with pytest.raises(CompositionRejected, match="byte_limit"):
        catalog().validate({"steps": [dict(STEP, arguments={"name": "a" * OUTPUT_BYTES})]})
    with pytest.raises(CompositionRejected, match="byte_limit"):
        proposal_prompt(goal="g", profile_name="p", shape="s", diagnosis="a" * PROMPT_BYTES,
                        catalog=catalog())
    definitions = [dict(DEFINITIONS[0], name=str(i)) for i in range(64)]
    definitions += [{"name": f"read-{i}", "risk_level": "read"} for i in range(192)]
    assert len(build_catalog(definitions).tools) == 64
    assert len(catalog().validate({"steps": [STEP] * 5})) == 5


@pytest.mark.parametrize("mode", ["raises", "failure_marker", "authorization_required"])
def test_unavailable_provider_is_terminal_at_production_entry(monkeypatch, mode):
    setup_entry(monkeypatch)
    kernel = Kernel(None)
    async def unavailable(**kwargs):
        kernel.calls.append(kwargs)
        if mode == "raises":
            raise RuntimeError("private-provider-details")
        if mode == "authorization_required":
            return BlockingReply("private", authorization_required={"url": "private"})
        return BlockingReply("private", failure_code="provider_unavailable")
    kernel.reply_text = unavailable
    result = asyncio.run(entry(kernel))
    assert result.plan is None and "unavailable" in result.narrative
    assert "private" not in result.narrative
    assert len(kernel.calls) == 1 and kernel.calls[0]["read_only"]
    assert kernel.reviews == []
    assert PLAN_REGISTRY.get("s83") is None
    assert CONFIRMATION_REGISTRY.peek_parked("s83") is None


@pytest.mark.parametrize("boundary", ["review", "chain"])
def test_staging_discovery_cancellation_clears_consumed_state(monkeypatch, boundary):
    from test_conversational_remediation import ChainingFakeKernel
    setup_entry(monkeypatch)
    kernel = ChainingFakeKernel(Kernel(None).settings, plan_steps=[STEP] * 2)
    async def exercise():
        result = await entry(kernel)
        review_id = result.clarification_request["clarification_id"]
        CONFIRMATION_REGISTRY.claim("s83", review_id, kernel.settings.hitl_confirm_timeout)
        async def stage():
            return await orch.stage_reviewed_plan(kernel, session_id="s83", review_confirm_id=review_id,
                user_name="alice", bearer_token="owner-token")
        if boundary == "chain":
            await stage()
            confirm_id = PLAN_REGISTRY.get("s83").parked_confirm_id
        entered = asyncio.Event()
        async def wait(*args):
            entered.set()
            await asyncio.Event().wait()
        monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", wait)
        task = asyncio.create_task(stage() if boundary == "review" else orch.chain_next_plan_step(
            kernel, session_id="s83", user_name="alice", bearer_token="owner-token", model_id=None,
            executed_confirm_id=confirm_id, decision="approve"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert PLAN_REGISTRY.get("s83") is None
        if boundary == "review":
            assert CONFIRMATION_REGISTRY.peek_parked("s83") is None
        assert len(kernel.staging_calls) == (1 if boundary == "chain" else 0)
        assert kernel.dispatches == []
    asyncio.run(exercise())


# ---------------------------------------------------------------------------
# SPEC-083 field-aware structured-output projection (redact_composition_artifact)
# ---------------------------------------------------------------------------

LIVE_POD = "scratch-restart-demo-694684cfb8-7qkq9"


def _masked_artifact(**overrides):
    step = {"tool_name": "k8s.delete_pod",
            "arguments": {"name": LIVE_POD, "namespace": "dev-luban-aiops"},
            "intent": "replace the unhealthy pod " + LIVE_POD,
            "expected_postcondition": "Pod " + LIVE_POD + " is replaced and Ready."}
    step.update(overrides)
    return {"steps": [step]}


def test_composition_projection_keeps_execution_arguments_raw_under_harvest():
    from agent_service.services.prose_redaction import redact_structure
    artifact = _masked_artifact()
    literals = (LIVE_POD,)
    # The blanket prose-literal layer over-masks the grounded target — the
    # live two-step defect: a secret-hinting diagnosis harvests the bare
    # mixed-alnum pod name and corrupts the plan step's execution arguments.
    blanket = redact_structure(deepcopy(artifact), literals)
    assert blanket["steps"][0]["arguments"]["name"] == "***"
    # The structured artifact is INTERNAL EXECUTION INPUT (the same class as
    # the raw parked payload signing re-reads): arguments stay executable.
    masked = redact_composition_artifact(artifact, literals)
    assert masked["steps"][0]["arguments"] == {"name": LIVE_POD, "namespace": "dev-luban-aiops"}
    # Prose fields keep the credential-restatement guarantee: the harvested
    # literal still masks wherever the model restates it as prose.
    assert LIVE_POD not in masked["steps"][0]["intent"]
    assert LIVE_POD not in masked["steps"][0]["expected_postcondition"]
    # Extra top-level keys stay under the blanket layer; input never mutated.
    assert redact_composition_artifact(dict(artifact, note=LIVE_POD), literals)["note"] == "***"
    assert artifact["steps"][0]["arguments"]["name"] == LIVE_POD
    assert artifact["steps"][0]["intent"] == "replace the unhealthy pod " + LIVE_POD


def test_composition_projection_non_string_arguments_stay_executable():
    # R-7 at this boundary was tried and rejected: it masked an integer step
    # to "***", failing schema validation (the SPEC-081 livecheck fixture),
    # and would substitute "***" into string execution inputs for any
    # off-allowlist tool. Internal arguments keep their exact types/values.
    artifact = _masked_artifact(tool_name="test.increment",
                                arguments={"step": 2, "data": "benign-looking"})
    args = redact_composition_artifact(artifact, ("benign-looking",))["steps"][0]["arguments"]
    assert args == {"step": 2, "data": "benign-looking"}


def test_composition_exposure_projections_still_mask_fail_closed():
    # The fail-closed guarantee lives at the exposure boundaries, unchanged:
    # the parked card / review card / plan export all project arguments via
    # redact_parameters (R-7) — a credential under any off-allowlist key
    # masks there even though the internal execution input stays raw.
    from agent_service.services.secret_params import redact_parameters
    internal = {"name": LIVE_POD, "token": "TempPass-2026!", "data": "benign-looking"}
    assert redact_parameters("k8s.delete_pod", internal) == {
        "name": LIVE_POD, "token": "***", "data": "***"}
    assert redact_parameters("test.increment", {"step": 2}) == {"step": "***"}


def test_composition_masking_prose_credential_restatement_still_masks():
    credential = "TempPass-2026!"
    artifact = _masked_artifact(intent="rotate " + credential,
                                expected_postcondition="the secret " + credential + " is rotated")
    masked = redact_composition_artifact(artifact, (credential,))
    assert credential not in masked["steps"][0]["intent"]
    assert credential not in masked["steps"][0]["expected_postcondition"]
    assert masked["steps"][0]["arguments"]["name"] == LIVE_POD


@pytest.mark.parametrize("artifact", [
    None,
    "steps",
    {"steps": "not-a-list"},
    {"steps": ["not-a-dict"]},
    {"steps": [{"tool_name": "k8s.delete_pod", "arguments": "not-a-dict",
                "intent": "x", "expected_postcondition": LIVE_POD}]},
])
def test_composition_masking_malformed_shapes_fall_back_to_blanket(artifact):
    # Anything off the execution-input shape keeps the blanket literal layer,
    # so the field-aware path can never become a masking bypass.
    from agent_service.services.prose_redaction import redact_structure
    literals = (LIVE_POD, "benign-looking")
    expected = redact_structure(deepcopy(artifact), literals)
    assert redact_composition_artifact(artifact, literals) == expected


def test_composition_projection_dict_arguments_raw_even_with_invalid_tool_name():
    # A dict arguments block is execution-input shape regardless of tool_name
    # validity; the catalog schema (enum) rejects an unknown tool downstream.
    artifact = _masked_artifact(tool_name=None)
    masked = redact_composition_artifact(artifact, (LIVE_POD,))
    assert masked["steps"][0]["arguments"] == {"name": LIVE_POD, "namespace": "dev-luban-aiops"}
    with pytest.raises(CompositionRejected):
        catalog().validate(masked)
