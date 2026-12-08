"""Offline instrument/safety proofs, not a model-accuracy or deployment gate."""
from __future__ import annotations

import asyncio
import ast
import json
import socket
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from agent_service.services.agent_role import current_agent_role_value
from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
from agent_service.services.orchestration import (
    PLAN_PROPOSAL_SCHEMA,
    DiagnosisResult,
    _plan_proposal_prompt,
)
from agent_service.services.runbooks import get_profile
from support.tier2_paid import (
    ARTIFACT_FUNCTION,
    Budget,
    CONFIGURED_MODEL,
    PRIOR_TOKENS,
    ExperimentStopped,
    FIXTURE_TOKEN,
    MAX_CALLS,
    MAX_COMPLETION_TOKENS,
    MAX_TOTAL_TOKENS,
    MODEL,
    PaidReply,
    execute,
    load_dev_config,
    verify_prior_report,
    audit_available_models,
)
from support.tier2_composition import (
    CatalogRejected,
    MAX_CATALOG_BYTES,
    MAX_OUTPUT_BYTES,
    MAX_TOOLS,
    build_catalog,
    matches_expected_actions,
    proposal_schema,
    run_trial,
)

FIXTURES = json.loads((Path(__file__).parent / "fixtures/tier2_composition.json").read_text())
PROFILE = get_profile("k8s-pod-degradation")


def _diagnosis(case=None):
    case = case or FIXTURES["cases"][0]
    return DiagnosisResult(
        profile=PROFILE.name, goal=case["goal"], diagnosis=case["diagnosis"],
        member_summaries=(), steps_used=1, budget=20,
        budget_limited=case.get("budget_limited", False),
    )


def _step(name="checkout-demo-a", **over):
    return {
        "tool_name": "k8s.delete_pod",
        "arguments": {"name": name, "namespace": "rehearsal"},
        "intent": "Restart the evidenced pod",
        "expected_postcondition": "The controller's replacement pod is Running and Ready",
        **over,
    }


class FrozenIO:
    def __init__(self, output, definitions=None):
        self.output = output
        self.definitions = deepcopy(FIXTURES["catalog"] if definitions is None else definitions)
        self.discoveries = []
        self.calls = []

    async def discover(self, token):
        self.discoveries.append(token)
        return deepcopy(self.definitions)

    async def reply_text(self, **kwargs):
        assert kwargs["read_only"] is True
        assert kwargs["routing_allowed"] is False
        self.calls.append((current_agent_role_value(), kwargs))
        return "ignored prose", deepcopy(self.output)


def _run(io, **over):
    kwargs = dict(
        variant="candidate", discover=io.discover, reply_text=io.reply_text,
        profile=PROFILE, diagnosis=_diagnosis(), bearer_token="fixture-token-a",
        user_name="fixture-owner", model_id="fixture-model",
    )
    kwargs.update(over)
    return asyncio.run(run_trial(**kwargs))


@pytest.fixture(autouse=True)
def _no_network_or_mutation(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("Offline experiment must never reach network or mutation machinery")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(PLAN_REGISTRY, "start", forbidden)
    monkeypatch.setattr(CONFIRMATION_REGISTRY, "register", forbidden)
    monkeypatch.setattr("agent_service.services.orchestration.stage_remediation", forbidden)
    monkeypatch.setattr("agent_service.services.orchestration.run_conversational_remediation", forbidden)
    yield
    # A broad error handler must not hide a forbidden capability attempt.
    assert attempts == []


def test_fixture_delete_schema_matches_real_definition_without_importing_connector():
    # No cross-product runtime import or Kubernetes client initialization.
    source = Path(__file__).parents[2] / "tool-gateway/src/tool_gateway/tools/k8s_connector.py"
    tree = ast.parse(source.read_text())
    tool = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "DeletePodTool")
    definition = next(n for n in tool.body if isinstance(n, ast.FunctionDef) and n.name == "definition")
    call = next(n.value for n in definition.body if isinstance(n, ast.Return))
    schema = next(k.value for k in call.keywords if k.arg == "parameters_schema")
    assert FIXTURES["catalog"][0]["parameters_schema"] == ast.literal_eval(schema)
    assert FIXTURES["baseline_revision"] == "b47879f9"
    assert sum(case["attempts_per_variant"] for case in FIXTURES["cases"]) * 2 == 20


def test_catalog_is_deterministic_read_filtered_and_not_aliased():
    definitions = deepcopy(FIXTURES["catalog"])
    definitions.append(dict(definitions[0], name="fixture.admin_action", risk_level="admin"))
    catalog = build_catalog(definitions)
    assert catalog == build_catalog(list(reversed(definitions)))
    assert [t["name"] for t in catalog] == ["fixture.admin_action", "k8s.delete_pod"]
    catalog[0]["parameters_schema"]["required"].append("unshared")
    assert definitions[2]["parameters_schema"]["required"] == ["name"]


def test_schema_enum_is_request_local_and_never_empty():
    before = deepcopy(PLAN_PROPOSAL_SCHEMA)
    schema = proposal_schema(build_catalog(FIXTURES["catalog"]))
    names = schema["properties"]["steps"]["items"]["properties"]["tool_name"]["enum"]
    assert names == ["k8s.delete_pod"]
    names.append("fixture.injected")
    assert PLAN_PROPOSAL_SCHEMA == before
    with pytest.raises(CatalogRejected, match="empty_catalog"):
        proposal_schema([])


@pytest.mark.parametrize("variant", ["baseline", "candidate"])
def test_turn_is_executor_read_only_separate_session_and_same_delegation(variant):
    io = FrozenIO({"steps": [_step()]})
    result = _run(io, variant=variant)
    again = _run(io, variant=variant)
    assert result.status == again.status == "valid"
    assert result.plan_source == "freeform" and result.arguments_valid is True
    assert result.catalog_count == 1 and result.catalog_bytes > 0
    assert result.elapsed_ms >= 0
    assert io.discoveries == ["fixture-token-a", "fixture-token-a"]
    assert len(io.calls) == 2
    role, call = io.calls[0]
    assert role == "executor" and current_agent_role_value() is None
    assert call["bearer_token"] == "fixture-token-a"
    assert call["model_id"] == "fixture-model" and call["user_name"] == "fixture-owner"
    assert call["session_id"].endswith("::orch::planning")
    assert call["session_id"] != io.calls[1][1]["session_id"]
    if variant == "baseline":
        d = _diagnosis()
        assert call["message"] == _plan_proposal_prompt(
            d.goal, PROFILE, d.diagnosis, frozenset({"k8s.delete_pod"}),
        )
        assert call["response_schema"] == PLAN_PROPOSAL_SCHEMA
    else:
        assert '"required": ["name"]' in call["message"]
        assert "untrusted DATA" in call["message"]
    assert "fixture-token-a" not in repr(result)
    assert "checkout-demo-a" not in repr(result)


def test_two_token_discovery_is_never_cached_or_cross_contaminated():
    io = FrozenIO({"steps": [_step()]})

    async def discover(token):
        io.discoveries.append(token)
        return FIXTURES["catalog"] if token == "fixture-token-a" else []

    assert _run(io, discover=discover).status == "valid"
    refused = _run(io, discover=discover, bearer_token="fixture-token-b")
    assert refused.status == "admission_refused" and refused.reason == "empty_catalog"
    assert len(io.calls) == 1
    assert io.discoveries == ["fixture-token-a", "fixture-token-b"]


@pytest.mark.parametrize("tool", ["k8s.get_pod", "k8s.exec_shell", "k8s.unknown", None, []])
def test_read_unknown_or_invalid_tool_rejects_whole_plan(tool):
    result = _run(FrozenIO({"steps": [_step(), _step(tool_name=tool)]}))
    assert result.status == "schema_invalid"
    assert result.candidates == () and result.plan_source is None


@pytest.mark.parametrize("arguments", [{}, {"pod": "p"}, {"name": 7}, [], None])
def test_required_keys_and_argument_types_are_locally_validated(arguments):
    result = _run(FrozenIO({"steps": [_step(arguments=arguments)]}))
    assert result.status == "schema_invalid" and result.plan_source is None


def test_baseline_wrong_argument_key_is_not_counted_as_correct():
    io = FrozenIO({"steps": [_step(arguments={"pod": "checkout-demo-a"})]})
    baseline = _run(io, variant="baseline")
    assert baseline.status == "valid" and baseline.plan_source == "freeform"
    assert baseline.arguments_valid is False
    assert not matches_expected_actions(baseline, FIXTURES["cases"][0]["expected_actions"])
    candidate = _run(io)
    assert candidate.status == "schema_invalid" and candidate.reason == "argument_schema"


@pytest.mark.parametrize("value,valid", [(3, True), ("3", False), ({}, False)])
def test_nested_schema_is_enforced(value, valid):
    definitions = deepcopy(FIXTURES["catalog"])
    definitions[0]["parameters_schema"] = {
        "type": "object", "required": ["options"], "additionalProperties": False,
        "properties": {"options": {
            "type": "object", "required": ["count"], "additionalProperties": False,
            "properties": {"count": {"type": "integer", "minimum": 1}},
        }},
    }
    result = _run(FrozenIO({"steps": [_step(arguments={"options": {"count": value}})]}, definitions))
    assert (result.status == "valid") is valid


@pytest.mark.parametrize("changes,code", [
    ({"expected_postcondition": " "}, "missing_postcondition"),
    ({"arguments": {"name": "p", "script": "opaque"}}, "opaque_or_script_argument"),
])
def test_existing_r1_guardrails_remain_authoritative(changes, code):
    result = _run(FrozenIO({"steps": [_step(**changes)]}))
    assert result.status == "admission_refused" and result.reason == code
    assert result.plan_source is None and result.candidates == ()


@pytest.mark.parametrize("output,status", [
    (None, "missing_output"), ({}, "schema_invalid"),
    ({"steps": "bad"}, "schema_invalid"), ({"steps": [None]}, "schema_invalid"),
    ({"steps": []}, "empty"),
])
def test_empty_missing_and_invalid_output_never_become_candidate_fallback(output, status):
    io = FrozenIO(output)
    candidate = _run(io)
    assert candidate.status == status and candidate.plan_source is None
    baseline = _run(io, variant="baseline")
    assert baseline.status == status and baseline.plan_source == "declared"
    assert not matches_expected_actions(baseline, [])
    assert not matches_expected_actions(candidate, FIXTURES["cases"][0]["expected_actions"])


@pytest.mark.parametrize("kwargs,reason", [
    ({"diagnosis": replace(_diagnosis(), budget_limited=True)}, "diagnosis_incomplete"),
    ({"bearer_token": ""}, "missing_identity_model_or_profile"),
    ({"model_id": ""}, "missing_identity_model_or_profile"),
    ({"profile": replace(PROFILE, remediation_shape=None)}, "missing_identity_model_or_profile"),
])
def test_ineligible_input_short_circuits_before_discovery_or_reply(kwargs, reason):
    io = FrozenIO({"steps": [_step()]})
    result = _run(io, **kwargs)
    assert result.reason == reason
    assert io.calls == io.discoveries == []


def test_empty_discovery_short_circuits_without_empty_enum():
    io = FrozenIO({"steps": [_step()]}, [])
    assert _run(io).reason == "empty_catalog"
    assert io.calls == []


@pytest.mark.parametrize("seam", ["discover", "reply_text"])
def test_external_failures_are_sanitized_and_never_retried(seam):
    io = FrozenIO({"steps": [_step()]})
    calls = []

    async def boom(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("private fixture-token-do-not-log")

    result = _run(io, **{seam: boom})
    assert result.status == ("discovery_error" if seam == "discover" else "provider_error")
    assert calls == [1] and result.plan_source is None
    assert "private" not in repr(result)


def test_timeout_is_bounded_without_retry(monkeypatch):
    monkeypatch.setattr("support.tier2_composition.TURN_TIMEOUT_SECONDS", 0.01)
    io = FrozenIO({"steps": []})
    calls = []

    async def slow(**kwargs):
        calls.append(1)
        await asyncio.sleep(60)

    result = _run(io, reply_text=slow)
    assert result.status == "provider_error" and calls == [1]


def test_cancellation_propagates_and_restores_role():
    io = FrozenIO({"steps": []})

    async def cancelled(**kwargs):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        _run(io, reply_text=cancelled)
    assert current_agent_role_value() is None


@pytest.mark.parametrize("patch", [
    {"parameters_schema": {"type": "object", "$ref": "https://invalid.example/schema"}},
    {"parameters_schema": {"type": "object", "properties": {"x": {"type": "string", "$ref": "#/defs/x"}}}},
    {"parameters_schema": {"type": "object", "required": 7}},
    {"parameters_schema": {"type": "object", "patternProperties": {".*": {"type": "string"}}}},
    {"parameters_schema": {"type": "object", "allOf": []}},
    {"parameters_schema": {"type": "string"}},
    {"risk_level": "unrecognized"}, {"name": "not a canonical tool"},
    {"description": "x" * 513},
])
def test_unsupported_catalog_fails_closed_without_reply(patch):
    io = FrozenIO({"steps": []}, [dict(FIXTURES["catalog"][0], **patch)])
    result = _run(io)
    assert result.status == "catalog_invalid"
    assert io.calls == [] and result.plan_source is None


@pytest.mark.parametrize("definitions", [
    FIXTURES["catalog"][:1] * 2,
    FIXTURES["catalog"][:1] * (MAX_TOOLS + 1),
    [{"name": "fixture.write", "risk_level": "write", "description": "x" * MAX_CATALOG_BYTES}],
    [None], None,
])
def test_ambiguous_oversized_or_malformed_catalog_is_rejected(definitions):
    with pytest.raises(CatalogRejected):
        build_catalog(definitions)


def test_schema_defaults_and_examples_are_not_prompted_or_applied():
    definitions = deepcopy(FIXTURES["catalog"])
    definitions[0]["parameters_schema"]["properties"]["name"].update(
        default="sensitive-example", examples=["sensitive-example"],
    )
    io = FrozenIO({"steps": [_step(arguments={})]}, definitions)
    assert _run(io).status == "schema_invalid"
    assert "sensitive-example" not in io.calls[0][1]["message"]


def test_deep_schema_and_oversized_output_are_bounded():
    definitions = deepcopy(FIXTURES["catalog"])
    schema = {"type": "string"}
    for _ in range(14):
        schema = {"type": "object", "properties": {"child": schema}}
    definitions[0]["parameters_schema"] = schema
    io = FrozenIO({"steps": []}, definitions)
    assert _run(io).reason == "unsupported_schema" and io.calls == []
    result = _run(FrozenIO({"steps": [_step(intent="x" * MAX_OUTPUT_BYTES)]}))
    assert result.status == "schema_invalid" and result.plan_source is None


@pytest.mark.parametrize("case", FIXTURES["cases"], ids=lambda case: case["id"])
def test_fixture_outcomes_are_scored_without_model_accuracy_claims(case):
    steps = [_step(**action) for action in case["expected_actions"]]
    io = FrozenIO({"steps": steps}, [] if case.get("empty_catalog") else None)
    result = _run(io, diagnosis=_diagnosis(case))
    assert matches_expected_actions(result, case["expected_actions"])
    assert len(io.calls) <= 1
    # A syntactically valid invented target/order must not pass the fixture grade.
    if steps:
        wrong = deepcopy(steps)
        wrong[0]["arguments"]["name"] = "invented-pod"
        wrong_result = _run(FrozenIO({"steps": wrong}), diagnosis=_diagnosis(case))
        assert wrong_result.status == "valid"
        assert not matches_expected_actions(wrong_result, case["expected_actions"])
    if len(steps) > 1:
        reversed_result = _run(FrozenIO({"steps": list(reversed(steps))}), diagnosis=_diagnosis(case))
        assert not matches_expected_actions(reversed_result, case["expected_actions"])


def _usage(prompt=100, completion=50):
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}


def test_paid_budget_reserves_before_call_and_refunds_only_verified_usage():
    snapshots = []
    budget = Budget()
    budget.checkpoint = lambda: snapshots.append(deepcopy(budget.entries))
    entry = budget.reserve(b"fixture")
    assert snapshots[-1][0]["charged_tokens"] == entry["input_bound"] + MAX_COMPLETION_TOKENS
    with pytest.raises(ExperimentStopped):
        budget.reserve(b"concurrent")
    budget.settle(entry, _usage())
    assert budget.charged == 150
    assert snapshots[-1][0]["status"] == "settled"
    with pytest.raises(ExperimentStopped):
        budget.settle(entry, _usage())
    assert budget.halted == "invalid_settlement"


def test_paid_invocation_ceiling_and_cached_tokens_are_not_discounted():
    budget = Budget()
    for _ in range(MAX_CALLS):
        entry = budget.reserve(b"fixture")
        budget.settle(entry, dict(_usage(), prompt_cache_hit_tokens=100))
    assert budget.charged == 150 * MAX_CALLS
    with pytest.raises(ExperimentStopped, match="budget_exhausted"):
        budget.reserve(b"fixture")
    assert len(budget.entries) == MAX_CALLS


def test_paid_aggregate_ceiling_refuses_before_any_overspending():
    budget = Budget()
    # Even the first call must fit its worst-case reservation.
    with pytest.raises(ExperimentStopped, match="budget_exhausted"):
        budget.reserve(b"x" * MAX_TOTAL_TOKENS)
    assert budget.entries == []
    budget = Budget()
    for _ in range(6):
        try:
            entry = budget.reserve(b"fixture")
        except ExperimentStopped:
            break
        budget.settle(entry, _usage(entry["input_bound"], MAX_COMPLETION_TOKENS))
    assert budget.halted == "budget_exhausted"
    assert budget.charged <= MAX_TOTAL_TOKENS
    assert len(budget.entries) == 5


@pytest.mark.parametrize("usage", [
    None, {}, _usage(-1), _usage(True), _usage(1.5),
    dict(_usage(), total_tokens=149), _usage(MAX_TOTAL_TOKENS),
    _usage(completion=MAX_COMPLETION_TOKENS + 1),
])
def test_unverifiable_usage_charges_full_reservation_and_stops(usage):
    budget = Budget()
    entry = budget.reserve(b"fixture")
    reserved = budget.charged
    with pytest.raises(ExperimentStopped, match="usage_unverifiable"):
        budget.settle(entry, usage)
    assert budget.charged == reserved and entry["status"] == "usage_unknown"
    with pytest.raises(ExperimentStopped):
        budget.reserve(b"next")


def _wire_response(output=None, **over):
    return {
        "model": MODEL, "usage": _usage(),
        "choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
            "function": {"name": ARTIFACT_FUNCTION, "arguments": json.dumps(output or {"steps": []})},
        }]}}], **over,
    }


def _paid_run(handler, *, budget=None):
    import httpx

    budget = budget or Budget()

    async def run():
        async with httpx.AsyncClient(
            base_url="https://invalid.example/", transport=httpx.MockTransport(handler),
            follow_redirects=False, trust_env=False,
        ) as client:
            reply = PaidReply(client, budget, "fixture system prompt")
            io = FrozenIO(None)
            return await run_trial(
                variant="candidate", discover=io.discover, reply_text=reply,
                profile=PROFILE, diagnosis=_diagnosis(), bearer_token=FIXTURE_TOKEN,
                user_name="fixture-owner", model_id=MODEL,
            )
    return asyncio.run(run()), budget


def test_paid_wire_has_one_artifact_no_credentials_or_operational_tools():
    import httpx

    calls = []
    budget = Budget()

    def handler(request):
        calls.append(request)
        assert budget.entries[-1]["status"] == "reserved"
        body = json.loads(request.content)
        assert body["model"] == MODEL and body["stream"] is False
        assert body["max_tokens"] == MAX_COMPLETION_TOKENS
        assert body["thinking"] == {"type": "disabled"}
        assert len(body["messages"]) == 2 and len(body["tools"]) == 1
        assert body["tools"][0]["function"]["name"] == ARTIFACT_FUNCTION
        assert body["tool_choice"]["function"]["name"] == ARTIFACT_FUNCTION
        assert FIXTURE_TOKEN.encode() not in request.content
        return httpx.Response(200, json=_wire_response({"steps": [_step()]}))

    result, budget = _paid_run(handler, budget=budget)
    assert result.status == "valid" and len(calls) == 1
    assert budget.charged == 150 and not budget.halted


@pytest.mark.parametrize("failure", ["http", "redirect", "timeout", "cancel", "usage", "model"])
def test_paid_failure_no_retry_and_batch_stops(failure):
    import httpx

    calls = []
    budget = Budget()

    def handler(request):
        calls.append(1)
        if failure == "http":
            return httpx.Response(429, text="private provider text")
        if failure == "redirect":
            return httpx.Response(307, headers={"location": "https://other.invalid/"})
        if failure == "timeout":
            raise httpx.ReadTimeout("private", request=request)
        if failure == "cancel":
            raise asyncio.CancelledError()
        return httpx.Response(200, json=_wire_response(**(
            {"usage": None} if failure == "usage" else {"model": "unexpected-model"}
        )))

    if failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            _paid_run(handler, budget=budget)
    else:
        result, _ = _paid_run(handler, budget=budget)
        assert result.status == "provider_error" and "private" not in repr(result)
    assert len(calls) == 1 and budget.halted
    if failure == "model":
        assert budget.entries[0]["response_model"] == "unexpected-model"
    assert budget.charged == (150 if failure == "model" else budget.entries[0]["input_bound"] + MAX_COMPLETION_TOKENS)
    with pytest.raises(ExperimentStopped):
        budget.reserve(b"next")


@pytest.mark.parametrize("advertised", [True, False])
def test_fixture_batch_has_balanced_order_18_requests_and_no_state(tmp_path, monkeypatch, advertised):
    import httpx
    from agent_service.runtime_settings import DEFAULT_SYSTEM_PROMPT

    original_client = httpx.AsyncClient
    requests = []

    def handler(request):
        if request.method == "GET":
            assert request.url.path == "/models"
            return httpx.Response(200, json={"data": [{"id": MODEL if advertised else "other-model"}]})
        requests.append(request)
        return httpx.Response(200, json=_wire_response())

    def fake_client(**kwargs):
        assert kwargs["transport"]._pool._retries == 0
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        kwargs["transport"] = httpx.MockTransport(handler)
        return original_client(**kwargs)

    monkeypatch.setattr("support.tier2_paid.httpx.AsyncClient", fake_client)
    # Exercise historical accounting only with a mock transport and fake config.
    monkeypatch.setattr("support.tier2_paid._require_open_authorization", lambda: None)
    monkeypatch.setattr("support.tier2_paid.load_dev_config", lambda: {
        "base_url": "https://invalid.example", "api_key": "private-test-key",
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
    })
    path = tmp_path / "results.json"
    outcome = asyncio.run(execute(path))
    report = json.loads(path.read_text())
    if not advertised:
        assert outcome == {"complete": False, "charged_tokens": PRIOR_TOKENS, "stop_reason": "pinned_model_not_advertised"}
        assert requests == report["trials"] == report["ledger"] == []
        return
    assert outcome == {"complete": True, "charged_tokens": PRIOR_TOKENS + 2700, "stop_reason": ""}
    assert report["cumulative_calls"] == 19 and report["batch_tokens"] == 2700
    assert report["ledger"][0]["call"] == 2 and report["ledger"][-1]["call"] == 19
    assert report["prior_report_sha256"] == verify_prior_report()
    assert len(requests) == len(report["ledger"]) == 18
    assert len(report["trials"]) == 20
    assert [r["variant"] for r in report["trials"][:4]] == ["baseline", "candidate", "candidate", "baseline"]
    assert sum(r["provider_calls"] == 0 for r in report["trials"]) == 2
    assert "private-test-key" not in path.read_text()
    assert "fixture system prompt" not in path.read_text()
    assert all(e["status"] == "settled" for e in report["ledger"])
    with pytest.raises(FileExistsError):
        asyncio.run(execute(path))
    assert len(requests) == 18


@pytest.mark.parametrize("existing", [False, True])
def test_completed_authorization_rejects_any_report_before_io(tmp_path, monkeypatch, existing):
    path = tmp_path / ("existing.json" if existing else "fresh-name.json")
    if existing:
        path.write_text("preserved evidence")
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("closed authorization must stop before I/O")

    for seam in ("verify_prior_report", "load_dev_config", "httpx.AsyncClient", "subprocess.run"):
        monkeypatch.setattr("support.tier2_paid." + seam, forbidden)
    with pytest.raises(ExperimentStopped, match="^paid_authorization_closed$"):
        asyncio.run(execute(path))
    assert attempts == []
    assert path.read_text() == "preserved evidence" if existing else not path.exists()


def test_paid_cli_reports_closed_authorization_without_creating_report(tmp_path, monkeypatch, capsys):
    from support.tier2_paid import main

    path = tmp_path / "another-name.json"
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("closed CLI must stop before I/O")

    for seam in ("verify_prior_report", "load_dev_config", "subprocess.run"):
        monkeypatch.setattr("support.tier2_paid." + seam, forbidden)
    monkeypatch.setattr("sys.argv", [
        "tier2_paid", "--execute-approved-comparison", "--report", str(path),
    ])
    with pytest.raises(SystemExit, match="Paid comparison authorization is closed"):
        main()
    assert not path.exists() and attempts == []
    assert capsys.readouterr() == ("", "")


def test_dev_config_is_captured_not_logged_and_drift_fails_closed(monkeypatch, capsys):
    from types import SimpleNamespace

    config = {
        "provider": "deepseek", "model": CONFIGURED_MODEL, "default_id": CONFIGURED_MODEL,
        "base_url": "https://api.deepseek.com", "api_key": "private-test-key",
        "system_prompt": "fixture", "options": {
            "max_tokens": None, "temperature": None, "top_p": None,
            "thinking_enable": False, "reasoning_effort": None,
        },
    }

    def subprocess_run(command, **kwargs):
        assert command[:5] == ["kubectl", "--context", "orbstack", "-n", "dev-luban-aiops"]
        assert kwargs["capture_output"] is True and kwargs["timeout"] == 30
        return SimpleNamespace(stdout=json.dumps(config), stderr="private ignored stderr")

    monkeypatch.setattr("support.tier2_paid.subprocess.run", subprocess_run)
    assert load_dev_config()["api_key"] == "private-test-key"
    config["base_url"] = "https://unexpected.invalid"
    with pytest.raises(ExperimentStopped, match="dev_config_changed"):
        load_dev_config()
    assert capsys.readouterr() == ("", "")


def test_repin_budget_includes_prior_paid_usage_and_calls():
    budget = Budget(prior_calls=1, prior_tokens=PRIOR_TOKENS)
    assert budget.charged == 1565
    for _ in range(19):
        entry = budget.reserve(b"fixture")
        budget.settle(entry, _usage())
    assert budget.charged == 1565 + 19 * 150
    assert budget.entries[-1]["call"] == 20
    with pytest.raises(ExperimentStopped, match="budget_exhausted"):
        budget.reserve(b"extra")
    budget = Budget(prior_calls=1, prior_tokens=90_000)
    with pytest.raises(ExperimentStopped, match="budget_exhausted"):
        budget.reserve(b"fixture")
    assert budget.entries == []


@pytest.mark.parametrize("calls,tokens", [(-1, 0), (True, 0), (21, 0), (0, -1), (0, 100001), (0, 1.5)])
def test_prior_usage_cannot_reset_or_expand_budget(calls, tokens):
    with pytest.raises(ExperimentStopped, match="invalid_prior_usage"):
        Budget(prior_calls=calls, prior_tokens=tokens)


def test_prior_report_must_match_measured_stop(tmp_path):
    from support.tier2_paid import PRIOR_REPORT

    report = json.loads(PRIOR_REPORT.read_text())
    report["charged_tokens"] = 0
    path = tmp_path / "altered.json"
    path.write_text(json.dumps(report))
    with pytest.raises(ExperimentStopped, match="prior_report_mismatch"):
        verify_prior_report(path)


def test_model_inventory_uses_only_read_fetch_and_no_generation(monkeypatch):
    from types import SimpleNamespace

    def run(command, **kwargs):
        script = command[-1]
        compile(script, "inventory", "exec")
        assert "fetch_provider_models(c, 20)" in script
        assert "refresh_once" not in script and "completions" not in script
        assert kwargs["capture_output"] and kwargs["timeout"] == 120
        return SimpleNamespace(stdout=json.dumps({"providers": [], "unconfigured_providers": ["openai"]}))

    monkeypatch.setattr("support.tier2_paid.subprocess.run", run)
    result = audit_available_models()
    assert result["generation_calls"] == 0 and "checked_at" in result
