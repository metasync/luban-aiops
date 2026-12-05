"""Validate v2 adapter responses against the platform-owned JSON Schema contracts."""

import json
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agent_service.api.v2.routes import _FLOW_SUMMARY_FIELDS, _normalize_stream_event
from agent_service.app import create_app
from agent_service.schemas.api import SessionRecord
from agent_service.schemas.v2 import (
    AgentSession,
    AgentSessionCreateRequest,
    AgentSessionList,
    AgentSessionSummary,
    SessionType,
)

SCHEMAS_DIR = (
    Path(__file__).resolve().parents[3] / "shared" / "shared-contracts" / "schemas"
)


def load_schema(name: str) -> dict:
    return json.loads((SCHEMAS_DIR / name).read_text())


def _client() -> TestClient:
    return TestClient(create_app())


def test_blocking_authorization_projection_reaches_api_and_contract(monkeypatch) -> None:
    from agent_service.api.v2 import routes
    from agent_service.runtime_kernel import BlockingReply
    from agent_service.schemas.v2 import AuthorizationRequired

    challenge = AuthorizationRequired(challenge_id="11111111-1111-4111-8111-111111111111", target="fixture")

    async def reply(**kwargs):
        return BlockingReply("Authorize, then start a new turn.", authorization_required=challenge)

    monkeypatch.setattr(routes.get_runtime_kernel(), "reply_text", reply)
    response = _client().post("/api/v2/chat", json={"message": "probe"}, headers={"X-User-ID": "alice"})
    assert response.status_code == 200
    assert response.json()["authorization_required"] == challenge.model_dump(mode="json")
    jsonschema.validate(response.json(), load_schema("agent-chat-response.schema.json"))


def test_runtime_metadata_conforms_to_contract() -> None:
    response = _client().get("/api/v2/runtime")
    assert response.status_code == 200
    jsonschema.validate(response.json(), load_schema("agent-runtime-metadata.schema.json"))


# --- SPEC-072 R-4: the authenticated feature-flag inventory ---


def test_runtime_flags_conforms_to_contract() -> None:
    """X1: the new authenticated endpoint validates against
    ``feature-flags.schema.json`` and reports the curated ten in order (the
    tenth, ``askuser``, added by SPEC-080 R-5); it requires ``X-User-ID`` (the
    ``list_models`` posture), rejecting a missing header with 401."""
    client = _client()
    assert client.get("/api/v2/runtime/flags").status_code == 401
    response = client.get("/api/v2/runtime/flags", headers={"X-User-ID": "alice"})
    assert response.status_code == 200
    payload = response.json()
    jsonschema.validate(payload, load_schema("feature-flags.schema.json"))
    assert [flag["name"] for flag in payload["feature_flags"]] == [
        "model_routing",
        "model_discovery",
        "context_compression",
        "outbound_delegated_identity",
        "kernel_tracing",
        "task_tools",
        "askuser",
        "remediation_plan_freeform",
        "reply_token_budget",
        "hitl_bridging",
        "signed_execution",
    ]


def test_runtime_probe_stays_flag_free() -> None:
    """F6: the unauthenticated ``/api/v2/runtime`` probe is unchanged — it
    carries no ``feature_flags`` field (flags live only behind the authenticated
    ``runtime:flags`` action, OQ-5) and still validates against the untouched
    ``agent-runtime-metadata.schema.json``."""
    response = _client().get("/api/v2/runtime")
    assert response.status_code == 200
    payload = response.json()
    assert "feature_flags" not in payload
    assert set(payload) <= {
        "runtime_mode",
        "runtime_state",
        "provider",
        "model_name",
        "hint",
        "last_error",
    }
    jsonschema.validate(payload, load_schema("agent-runtime-metadata.schema.json"))


def test_runtime_flags_payload_carries_no_secret_value(monkeypatch) -> None:
    """F2: the inventory is discovery-safe — a flag whose knob is a secret
    reports only configured / not configured, so none of the runtime's secret
    *values* (keys, JWKS URL, client secret) nor the budget/timeout *numbers*
    reach the payload. Distinctive sentinels make the absence assertions
    non-vacuous (the SPEC-045 lesson: prove the secret was present first)."""
    from agent_service.runtime_settings import RuntimeSettings
    from agent_service.services.runtime_dependencies import get_runtime_kernel

    monkeypatch.setattr(
        get_runtime_kernel(),
        "settings",
        RuntimeSettings(
            api_key="sk-SENTINEL-api-key",
            execution_signing_key="hmac-SENTINEL-signing-key",
            delegated_identity_jwks_url="https://jwks-SENTINEL.example/keys",
            audit_client_secret="audit-SENTINEL-secret",
            reply_token_budget=4321.0,
            hitl_confirm_timeout=4321,
        ),
    )
    response = _client().get("/api/v2/runtime/flags", headers={"X-User-ID": "alice"})
    assert response.status_code == 200
    body = response.text
    for sentinel in (
        "sk-SENTINEL-api-key",
        "hmac-SENTINEL-signing-key",
        "jwks-SENTINEL",
        "audit-SENTINEL-secret",
        "4321",  # neither the budget nor the timeout value leaks
    ):
        assert sentinel not in body
    # The flags those secrets gate still report as *configured* (a boolean, not
    # the value), which is what makes the absence assertions above meaningful.
    flags = {flag["name"]: flag["enabled"] for flag in response.json()["feature_flags"]}
    assert flags["signed_execution"] is True
    assert flags["reply_token_budget"] is True
    assert flags["hitl_bridging"] is True


def test_health_conforms_to_contract() -> None:
    response = _client().get("/api/v2/health")
    assert response.status_code == 200
    jsonschema.validate(response.json(), load_schema("agent-health.schema.json"))


def test_session_creation_conforms_to_contract() -> None:
    response = _client().post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    assert response.status_code == 201
    jsonschema.validate(response.json(), load_schema("agent-session.schema.json"))


def test_session_read_conforms_to_contract() -> None:
    client = _client()
    created = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = created.json()["session_id"]

    response = client.get(
        f"/api/v2/sessions/{session_id}", headers={"X-User-ID": "alice"}
    )
    assert response.status_code == 200
    jsonschema.validate(response.json(), load_schema("agent-session.schema.json"))


# --- SPEC-056 R-1: the additive ``session_type`` discriminator ---
#
# ``additionalProperties:false`` on both live session schemas forces the field
# *name* onto every emitting model the moment a response carries it. What no
# property-name guard can see is enum *vocabulary* drift — the audit-service
# ``event_type`` and model-catalog ``provider`` incidents, where parity passed
# while a new value was rejected at runtime. The assertions below close that
# gap for the session vocabulary.

_SESSION_TYPE_CONSUMERS = (
    AgentSession,
    AgentSessionSummary,
    AgentSessionCreateRequest,
    SessionRecord,
)


def _session_type_enum(schema_name: str) -> set[str]:
    contract = load_schema(schema_name)
    properties = (
        contract["properties"]
        if schema_name == "agent-session.schema.json"
        else contract["properties"]["sessions"]["items"]["properties"]
    )
    return set(properties["session_type"]["enum"])


def test_session_type_enum_values_match_contract() -> None:
    model_values = set(getattr(SessionType, "__args__", SessionType))
    assert model_values == {"operation", "development"}
    for schema_name in (
        "agent-session.schema.json",
        "agent-session-list.schema.json",
    ):
        assert _session_type_enum(schema_name) == model_values, schema_name
    for model in _SESSION_TYPE_CONSUMERS:
        annotation = model.model_fields["session_type"].annotation
        assert set(getattr(annotation, "__args__", annotation)) == model_values, (
            model.__name__
        )
        # Additive everywhere: the default carries a create body that omits the
        # field, so an un-updated client behaves exactly as before SPEC-056.
        assert model.model_fields["session_type"].default == "operation"


def test_session_type_enum_parity_guard_fires_on_drift() -> None:
    """Prove the parity assertion is sensitive rather than vacuously true."""
    contract_values = _session_type_enum("agent-session.schema.json")
    model_values = set(getattr(SessionType, "__args__", SessionType))
    assert contract_values == model_values

    # A schema that grew a value the models do not carry, and a model that
    # dropped one the schema still accepts, are both drift the property-name
    # guard is blind to.
    assert contract_values | {"archived"} != model_values
    assert contract_values - {"development"} != model_values

    # The runtime consequence the guard exists to prevent: the widened value is
    # refused at every consuming model boundary.
    for model in _SESSION_TYPE_CONSUMERS:
        with pytest.raises(ValidationError):
            model.model_validate(_session_type_payload(model, "archived"))


def _session_type_payload(model, session_type: str) -> dict:
    """A minimal valid payload for ``model`` carrying ``session_type``."""
    if model is AgentSessionCreateRequest:
        return {"session_type": session_type}
    if model is AgentSessionSummary:
        return {
            "session_id": "ses-1",
            "created_at": "2026-09-12T00:00:00Z",
            "session_type": session_type,
        }
    return {
        "session_id": "ses-1",
        "user_id": "alice",
        "created_at": "2026-09-12T00:00:00Z",
        "session_type": session_type,
    }


def test_session_record_with_session_type_conforms_to_both_contracts() -> None:
    for session_type in ("operation", "development"):
        detail = AgentSession(
            session_id="ses-1",
            user_id="alice",
            created_at="2026-09-12T00:00:00Z",
            session_type=session_type,
        )
        jsonschema.validate(
            detail.model_dump(mode="json", exclude_none=True),
            load_schema("agent-session.schema.json"),
        )
        listing = AgentSessionList(
            sessions=[
                AgentSessionSummary(
                    session_id="ses-1",
                    created_at="2026-09-12T00:00:00Z",
                    session_type=session_type,
                )
            ]
        )
        jsonschema.validate(
            listing.model_dump(mode="json", exclude_none=True),
            load_schema("agent-session-list.schema.json"),
        )
        assert detail.model_dump(mode="json")["session_type"] == session_type


def test_session_record_omitting_session_type_still_conforms() -> None:
    # Additive and defaulted: both schemas accept a record that predates the
    # field, and every model supplies ``operation``.
    legacy_detail = {
        "session_id": "ses-legacy",
        "user_id": "alice",
        "created_at": "2026-09-12T00:00:00Z",
        "status": "active",
    }
    legacy_row = {
        "session_id": "ses-legacy",
        "created_at": "2026-09-12T00:00:00Z",
        "pending_confirmation": False,
    }
    jsonschema.validate(legacy_detail, load_schema("agent-session.schema.json"))
    jsonschema.validate(
        {"sessions": [legacy_row]}, load_schema("agent-session-list.schema.json")
    )
    assert SessionRecord.model_validate(legacy_detail).session_type == "operation"
    assert (
        AgentSession.model_validate(legacy_detail).session_type == "operation"
    )
    assert (
        AgentSessionSummary.model_validate(legacy_row).session_type == "operation"
    )


def test_chat_response_conforms_to_contract() -> None:
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]

    response = client.post(
        "/api/v2/chat",
        json={"message": "hello", "session_id": session_id},
        headers={"X-User-ID": "alice", "x-request-id": "req-contract"},
    )
    assert response.status_code == 200
    jsonschema.validate(response.json(), load_schema("agent-chat-response.schema.json"))


def test_chat_response_does_not_leak_framework_types() -> None:
    """The response must not contain AgentScope-specific field names."""
    client = _client()
    session = client.post("/api/v2/sessions", headers={"X-User-ID": "alice"})
    session_id = session.json()["session_id"]

    response = client.post(
        "/api/v2/chat",
        json={"message": "hello", "session_id": session_id},
        headers={"X-User-ID": "alice"},
    )
    payload = response.json()
    # v1 leaked 'response'; v2 uses 'content'
    assert "response" not in payload
    assert "content" in payload
    # No AgentScope internals
    assert "payload" not in payload
    assert "msg" not in payload


# --- Stream event adapter (SPEC-011 R-1 evidence frames) ---


def test_stream_frame_v15_contract_and_consumer_parity() -> None:
    from agent_service.schemas.v2 import AgentStreamEvent
    from agent_service.api.v2.routes import _STREAM_EVENT_TYPES

    schema = load_schema("agent-stream-event.schema.json")
    assert schema["title"] == "Agent Stream Event (v15)"
    assert set(schema["properties"]["type"]["enum"]) == _STREAM_EVENT_TYPES
    assert set(AgentStreamEvent.model_fields["type"].annotation.__args__) == _STREAM_EVENT_TYPES
    assert set(AgentStreamEvent.model_fields) == set(schema["properties"])
    raw = {"type": "authorization_required",
           "auth_challenge_id": "11111111-1111-4111-8111-111111111111",
           "target": "Automation", "expires_at": "2030-01-01T00:00:00Z"}
    dirty = {**raw, "state": "must-not-survive", "code": "must-not-survive",
             "provider_url": "https://example.test", "approval_kind": "flow",
             "confirm_id": "must-not-survive", "data": {"token": "must-not-survive"},
             "message": "must-not-survive", "pending_calls": []}
    dumped = _normalize_stream_event(dirty, "ses-1", "req-1").model_dump(exclude_none=True)
    assert dumped == {**raw, "session_id": "ses-1", "request_id": "req-1"}
    jsonschema.validate(dumped, schema, format_checker=jsonschema.FormatChecker())
    legacy = _normalize_stream_event({"type": "message_end"}, "ses-1", "req-1")
    assert "auth_challenge_id" not in legacy.model_dump(exclude_none=True)
    assert "target" not in legacy.model_dump(exclude_none=True)


def test_confirmation_request_frame_carries_spec081_plan_fields() -> None:
    """SPEC-081 R-4: the additive multi-step-plan correlation rides the
    confirmation_request frame end to end. The four fields survive the
    ``_normalize_stream_event`` whitelist (they would be silently dropped
    otherwise — the SPEC-054 ``message``-field lesson), validate against the v15
    contract, and a card without them still normalizes exactly as v14. They are
    display/correlation-only: a smuggled non-contract type is coerced to None
    rather than passed through."""
    schema = load_schema("agent-stream-event.schema.json")
    plan_raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-plan",
        "pending_calls": [{"call_id": "c1", "tool_name": "k8s.delete_pod"}],
        "approval_kind": "action",
        "plan_id": "plan-7",
        "step_index": 2,
        "step_count": 3,
        "plan_summary": "Drain, restart, then verify the checkout pod",
    }
    dumped = _normalize_stream_event(plan_raw, "ses-1", "req-1").model_dump(
        mode="json", exclude_none=True
    )
    jsonschema.validate(dumped, schema, format_checker=jsonschema.FormatChecker())
    assert dumped["plan_id"] == "plan-7"
    assert dumped["step_index"] == 2
    assert dumped["step_count"] == 3
    assert dumped["plan_summary"] == "Drain, restart, then verify the checkout pod"

    # A single-proposal / non-remediation card carries none and validates as v14.
    bare = _normalize_stream_event(
        {"type": "confirmation_request", "confirm_id": "cf-1",
         "pending_calls": [{"call_id": "c1", "tool_name": "k8s.delete_pod"}]},
        "ses-1", "req-1",
    ).model_dump(mode="json", exclude_none=True)
    jsonschema.validate(bare, schema, format_checker=jsonschema.FormatChecker())
    for field in ("plan_id", "step_index", "step_count", "plan_summary"):
        assert field not in bare

    # Wrong-typed plan fields are coerced to None, never smuggled onto the wire.
    dirty = _normalize_stream_event(
        {"type": "confirmation_request", "confirm_id": "cf-2",
         "pending_calls": [], "plan_id": 42, "step_index": "two",
         "step_count": True, "plan_summary": {"no": "pe"}},
        "ses-1", "req-1",
    ).model_dump(mode="json", exclude_none=True)
    for field in ("plan_id", "step_index", "step_count", "plan_summary"):
        assert field not in dirty


def test_clarification_frames_v14_contract_and_projection_parity() -> None:
    """SPEC-080 R-3/R-6: the read-only clarification park-resume frame pair.

    Both frames normalize to the v14 contract and validate against it; the
    projection keeps only the platform-owned fields (the deferred ``preview``
    never reaches the wire), and a malformed question is dropped rather than
    passed through. No agentscope event/block type appears on the wire.
    """
    schema = load_schema("agent-stream-event.schema.json")
    request_raw = {
        "type": "clarification_request",
        "clarification_id": "clr-1",
        "questions": [
            {
                "question": "Which cluster?",
                "header": "Cluster",
                "context": "two are healthy",
                "multi_select": False,
                "options": [
                    {"label": "prod", "description": "Production", "preview": "drop-me"},
                    {"label": "stage", "description": "Staging"},
                ],
            }
        ],
        # a smuggled agentscope-shaped field must not survive the projection
        "tool_calls": [{"id": "x", "name": "AskUser"}],
    }
    dumped = _normalize_stream_event(request_raw, "ses-1", "req-1").model_dump(
        mode="json", exclude_none=True
    )
    assert dumped["type"] == "clarification_request"
    assert dumped["clarification_id"] == "clr-1"
    assert "tool_calls" not in dumped
    option = dumped["questions"][0]["options"][0]
    assert option == {"label": "prod", "description": "Production"}
    assert "preview" not in option
    jsonschema.validate(dumped, schema, format_checker=jsonschema.FormatChecker())

    result_raw = {
        "type": "clarification_result",
        "clarification_id": "clr-1",
        "status": "answered",
        "answers": [
            {"question": "Which cluster?", "selected": ["prod"], "other": None}
        ],
    }
    result = _normalize_stream_event(result_raw, "ses-1", "req-1").model_dump(
        mode="json", exclude_none=True
    )
    assert result["status"] == "answered"
    assert result["answers"] == [{"question": "Which cluster?", "selected": ["prod"]}]
    jsonschema.validate(result, schema, format_checker=jsonschema.FormatChecker())

    # A question whose option batch is out of the 2-4 bound is dropped, so the
    # frame stays schema-conformant (or omits ``questions`` entirely).
    malformed = _normalize_stream_event(
        {
            "type": "clarification_request",
            "clarification_id": "clr-2",
            "questions": [
                {"question": "q", "header": "h", "options": [{"label": "only", "description": "one"}]}
            ],
        },
        "ses-1",
        "req-1",
    ).model_dump(mode="json", exclude_none=True)
    assert "questions" not in malformed


def test_tool_call_frame_passes_through() -> None:
    raw = {
        "type": "tool_call",
        "tool_name": "k8s.list_pods",
        "call_id": "call-1",
        "parameters": {"namespace": "argocd"},
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert dumped["type"] == "tool_call"
    assert dumped["tool_name"] == "k8s.list_pods"
    assert dumped["call_id"] == "call-1"
    assert dumped["parameters"] == {"namespace": "argocd"}
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_tool_result_frame_passes_through() -> None:
    raw = {
        "type": "tool_result",
        "tool_name": "k8s.list_pods",
        "call_id": "call-1",
        "status": "success",
        "evidence": {
            "executed_at": "2026-08-05T10:00:00Z",
            "duration_ms": 12,
            "risk_level": "read",
            "source_system": "kubernetes",
        },
        "data_summary": {"count": 3},
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert dumped["type"] == "tool_result"
    assert dumped["status"] == "success"
    assert dumped["evidence"]["risk_level"] == "read"
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_denied_tool_result_keeps_denied_status() -> None:
    raw = {
        "type": "tool_result",
        "tool_name": "k8s.list_pods",
        "call_id": "call-2",
        "status": "denied",
        "error": {"code": "policy_denied", "message": "action not granted"},
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert dumped["status"] == "denied"
    assert dumped["error"]["code"] == "policy_denied"
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_non_object_data_summary_is_wrapped() -> None:
    raw = {
        "type": "tool_result",
        "tool_name": "k8s.get_pod_logs",
        "call_id": "call-3",
        "status": "success",
        "data_summary": ["line-a", "line-b"],
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    assert event.data_summary == {"value": ["line-a", "line-b"]}


def test_unknown_event_type_still_degrades_to_message_delta() -> None:
    event = _normalize_stream_event({"type": "thinking_block"}, "ses-1", "req-1")
    assert event.type == "message_delta"


# --- Confirmation frames (SPEC-020 R-1, stream schema v5) ---


def test_confirmation_request_frame_conforms_to_contract() -> None:
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-1",
        "pending_calls": [
            {
                "call_id": "call-1",
                "tool_name": "k8s.restart_service",
                "parameters": {"namespace": "ops"},
            }
        ],
        "message": "Tool execution requires your confirmation.",
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert dumped["type"] == "confirmation_request"
    assert dumped["confirm_id"] == "cf-1"
    assert dumped["pending_calls"][0]["tool_name"] == "k8s.restart_service"
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_confirmation_result_frame_conforms_to_contract() -> None:
    for status in ("approved", "denied", "expired", "interrupted"):
        raw = {
            "type": "confirmation_result",
            "confirm_id": "cf-1",
            "status": status,
        }
        event = _normalize_stream_event(raw, "ses-1", "req-1")
        dumped = json.loads(event.model_dump_json(exclude_none=True))
        assert dumped["status"] == status
        jsonschema.validate(
            dumped, load_schema("agent-stream-event.schema.json")
        )


def test_pending_calls_coercion_drops_malformed_entries() -> None:
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-2",
        "pending_calls": [
            "not-a-dict",
            {"call_id": 7, "tool_name": "k8s.restart_service"},
            {
                "call_id": "call-1",
                "tool_name": "k8s.restart_service",
                "parameters": "not-a-dict",
            },
        ],
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_pending_calls_pass_through_schema_conformant_risk_level() -> None:
    """v6 (SPEC-021 R-3): the portal flags mutating batches from the
    per-call risk_level, so the route must not strip schema-conformant
    values; non-enum values are omitted, keeping frames valid."""
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-3",
        "pending_calls": [
            {
                "call_id": "call-1",
                "tool_name": "k8s.restart_service",
                "risk_level": "write",
            },
            {
                "call_id": "call-2",
                "tool_name": "k8s.get_pod_logs",
                "risk_level": "read",
            },
            {"call_id": "call-3", "tool_name": "task.note", "risk_level": 7},
            {"call_id": "call-4", "tool_name": "task.note"},
        ],
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))
    calls = dumped["pending_calls"]
    assert calls[0]["risk_level"] == "write"
    assert calls[1]["risk_level"] == "read"
    assert "risk_level" not in calls[2]
    assert "risk_level" not in calls[3]


def test_confirmation_request_frame_preserves_flow_summary() -> None:
    """v10 (SPEC-051 R-6 / SPEC-053 R-2): the live operator card reads its
    browser-flow headline off the confirmation_request frame, so the route must
    carry every contract field through — especially ``description``, whose loss
    left the live card blank while the durable record (approver inbox) still
    showed it, and the SPEC-053 ``flow_intent`` lead decision line. The frame
    must stay schema-conformant."""
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-flow",
        "pending_calls": [
            {
                "call_id": "call-1",
                "tool_name": "browser.click",
                "parameters": {"ref": "e12"},
            }
        ],
        "flow_summary": {
            "skill_id": "browser.check.reset",
            "origin": "browser-flow",
            "title": "Reset the check target",
            "description": "Clears the SPEC-051 Design 1 form and re-runs the check.",
            "flow_intent": "Submit the password reset for the user.",
            "risk_class": "write",
        },
        "message": "Tool execution requires your confirmation.",
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    summary = dumped["flow_summary"]
    assert summary["description"] == (
        "Clears the SPEC-051 Design 1 form and re-runs the check."
    )
    assert summary["skill_id"] == "browser.check.reset"
    assert summary["origin"] == "browser-flow"
    assert summary["title"] == "Reset the check target"
    assert summary["flow_intent"] == "Submit the password reset for the user."
    assert summary["risk_class"] == "write"
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_flow_summary_coercion_drops_malformed_and_unknown_fields() -> None:
    """v10 (SPEC-051 R-6 / SPEC-053 R-2): a non-dict summary degrades to absent
    (the card falls back to plain tool-action rendering) and a dict keeps only
    the contract's string fields, so a malformed or over-eager summary can
    never fail the frame's additionalProperties:false validation."""
    for malformed in ("not-a-dict", ["skill_id"], 7):
        raw = {
            "type": "confirmation_request",
            "confirm_id": "cf-bad",
            "pending_calls": [{"call_id": "c1", "tool_name": "browser.click"}],
            "flow_summary": malformed,
        }
        event = _normalize_stream_event(raw, "ses-1", "req-1")
        dumped = json.loads(event.model_dump_json(exclude_none=True))
        assert "flow_summary" not in dumped
        jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))

    # Unknown keys and non-string values are stripped; valid fields survive.
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-mixed",
        "pending_calls": [{"call_id": "c1", "tool_name": "browser.click"}],
        "flow_summary": {
            "title": "Reset the check target",
            "description": "Clears the form.",
            "flow_intent": "Submit the reset.",
            "skill_id": 99,
            "origin": None,
            "risk_class": "write",
            "surprise": "not in contract",
        },
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert dumped["flow_summary"] == {
        "title": "Reset the check target",
        "description": "Clears the form.",
        "flow_intent": "Submit the reset.",
        "risk_class": "write",
    }
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_confirmation_record_with_flow_summary_conforms_to_session_contract() -> None:
    """v10 (SPEC-051 R-6 / SPEC-053 R-2): the durable card model carries
    flow_summary, so the session-detail contract must allow it — a browser-flow
    card served to the approver inbox / owner transcript would otherwise fail the
    confirmation item's additionalProperties:false. Locks the model<->schema
    parity, including the SPEC-053 ``flow_intent`` lead line."""
    from agent_service.schemas.v2 import ConfirmationRecordModel

    card = ConfirmationRecordModel(
        confirm_id="cf-flow",
        session_id="ses-1",
        owner_user_id="alice",
        pending_calls=[{"call_id": "c1", "tool_name": "browser.click"}],
        action="tools:mutate",
        flow_summary={
            "skill_id": "browser.check.reset",
            "origin": "browser-flow",
            "title": "Reset the check target",
            "description": "Clears the SPEC-051 Design 1 form.",
            "flow_intent": "Submit the password reset for the user.",
            "risk_class": "write",
        },
    )
    dumped = json.loads(card.model_dump_json())
    item_schema = load_schema("agent-session.schema.json")["properties"][
        "confirmations"
    ]["items"]
    jsonschema.validate(dumped, item_schema)
    assert dumped["flow_summary"]["description"] == (
        "Clears the SPEC-051 Design 1 form."
    )
    assert dumped["flow_summary"]["flow_intent"] == (
        "Submit the password reset for the user."
    )


def test_answered_clarification_record_conforms_to_session_contract() -> None:
    """SPEC-080 R-7: a resolved clarification park (``park_kind="clarification"``,
    ``status="answered"``, the projected ``questions``) must serialize through the
    durable card model and validate against the session-detail contract's
    confirmation item. Before R-7d the model had no ``park_kind``/``questions``
    fields and its ``status`` Literal rejected ``answered``, so serving a re-login
    over a session with an answered clarification would have failed the
    confirmation item's ``additionalProperties:false`` / status enum. This locks
    the model<->schema parity for the clarification vocabulary."""
    from agent_service.schemas.v2 import ConfirmationRecordModel

    card = ConfirmationRecordModel(
        confirm_id="cl-1",
        session_id="ses-1",
        owner_user_id="alice",
        # A clarification parks no tool batch; the questions ride instead.
        pending_calls=[],
        park_kind="clarification",
        questions=[
            {
                "question": "Which environment should I target?",
                "header": "Environment",
                "multi_select": False,
                "options": [
                    {"label": "staging", "description": "non-production"},
                    {"label": "production", "description": "customer-facing"},
                ],
            }
        ],
        status="answered",
        decider_user_id="alice",
        decided_at="2026-08-25T10:05:00Z",
    )
    dumped = json.loads(card.model_dump_json())
    item_schema = load_schema("agent-session.schema.json")["properties"][
        "confirmations"
    ]["items"]
    jsonschema.validate(dumped, item_schema)
    # The clarification vocabulary survives serialization (never dropped): the
    # park-kind discriminator, the answered status, and the projected questions.
    assert dumped["park_kind"] == "clarification"
    assert dumped["status"] == "answered"
    assert dumped["questions"][0]["header"] == "Environment"
    assert dumped["questions"][0]["multi_select"] is False
    assert dumped["questions"][0]["options"][1]["label"] == "production"


def test_plan_step_confirmation_record_conforms_to_session_contract() -> None:
    """SPEC-081 R-4: a parked multi-step-plan step must serialize its additive
    ``plan_id`` / ``step_index`` / ``step_count`` / ``plan_summary`` through the
    durable card model and validate against the session-detail contract's
    confirmation item, so the approver inbox and the re-loaded owner transcript
    render ``Step i of N`` identically to the live agent-stream-event v15 frame.
    Locks the model<->schema parity for the plan vocabulary (the flow_summary /
    approval_kind precedent); a card without the fields still validates, since
    they are optional and null-tolerant."""
    from agent_service.schemas.v2 import ConfirmationRecordModel

    item_schema = load_schema("agent-session.schema.json")["properties"][
        "confirmations"
    ]["items"]
    card = ConfirmationRecordModel(
        confirm_id="cf-plan-2",
        session_id="ses-1",
        owner_user_id="alice",
        pending_calls=[{"call_id": "c1", "tool_name": "k8s.delete_pod"}],
        approval_kind="action",
        plan_id="plan-7",
        step_index=2,
        step_count=3,
        plan_summary="Drain, restart, then verify the checkout pod",
    )
    dumped = json.loads(card.model_dump_json())
    jsonschema.validate(dumped, item_schema)
    assert dumped["plan_id"] == "plan-7"
    assert dumped["step_index"] == 2
    assert dumped["step_count"] == 3
    assert dumped["plan_summary"] == "Drain, restart, then verify the checkout pod"

    # A single-proposal / pre-column card carries nulls and still validates.
    bare = ConfirmationRecordModel(
        confirm_id="cf-legacy",
        session_id="ses-1",
        owner_user_id="alice",
        pending_calls=[{"call_id": "c1", "tool_name": "k8s.delete_pod"}],
    )
    bare_dumped = json.loads(bare.model_dump_json())
    jsonschema.validate(bare_dumped, item_schema)
    assert bare_dumped["plan_id"] is None
    assert bare_dumped["step_index"] is None


def test_confirmation_record_park_kind_defaults_to_confirmation() -> None:
    """SPEC-080 R-1: every pre-spec / confirmation record defaults ``park_kind``
    to ``confirmation`` and ``questions`` to null, so the additive discriminator
    never reclassifies an existing approval card as a clarification."""
    from agent_service.schemas.v2 import ConfirmationRecordModel

    card = ConfirmationRecordModel(
        confirm_id="cf-legacy",
        session_id="ses-1",
        owner_user_id="alice",
        pending_calls=[{"call_id": "c1", "tool_name": "k8s.restart_pod"}],
        status="approved",
    )
    dumped = json.loads(card.model_dump_json())
    item_schema = load_schema("agent-session.schema.json")["properties"][
        "confirmations"
    ]["items"]
    jsonschema.validate(dumped, item_schema)
    assert dumped["park_kind"] == "confirmation"
    assert dumped["questions"] is None


def test_flow_summary_field_parity_across_coercion_and_both_schemas() -> None:
    """SPEC-053 R-2: three sources of truth define the flow-summary shape — the
    route's ``_FLOW_SUMMARY_FIELDS`` coercion allow-list, the live
    ``agent-stream-event`` schema, and the durable ``agent-session``
    confirmation-item schema. A name-only parity check elsewhere missed drift, so
    pin all three property sets to the same field names: adding ``flow_intent`` to
    one but not another would silently drop it (coercion) or reject the frame
    (additionalProperties:false)."""
    expected = set(_FLOW_SUMMARY_FIELDS)

    stream_props = set(
        load_schema("agent-stream-event.schema.json")["properties"]["flow_summary"][
            "properties"
        ]
    )
    assert stream_props == expected

    session_item = load_schema("agent-session.schema.json")["properties"][
        "confirmations"
    ]["items"]
    session_props = set(session_item["properties"]["flow_summary"]["properties"])
    assert session_props == expected


def test_confirmation_request_frame_v11_fields_conform() -> None:
    """v11 (SPEC-054 R-1/R-3): a parked browser frame carrying every new field
    — ``approval_kind``, ``flow_summary``, a per-call ``display_hint`` and a
    secret-masked ``change_request`` — must validate against the stream schema's
    ``additionalProperties:false``. (The kernel emits ``flow_summary`` and
    ``change_request`` on mutually-exclusive kinds — that gating is pinned in
    ``test_runtime_kernel.py``; here we lock the contract's capacity to carry
    all four so a v11 frame is never rejected.)"""
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-v11",
        "approval_kind": "flow",
        "flow_summary": {
            "skill_id": "samples/password-reset",
            "origin": "http://admin.local",
            "title": "Reset User Password",
            "description": "Reset a user's password in the admin portal",
            "flow_intent": "Submit the password reset for the user.",
            "risk_class": "write",
        },
        "pending_calls": [
            {
                "call_id": "call-1",
                "tool_name": "web.type",
                "parameters": {"ref": 3, "text": "hunter2"},
                "display_hint": "Password input",
                "change_request": {
                    "summary": 'Type into "Password input"',
                    "fields": [
                        {"label": "text", "value": "***", "masked": True}
                    ],
                },
            }
        ],
        "message": 'Type into "Password input"',
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert dumped["approval_kind"] == "flow"
    call = dumped["pending_calls"][0]
    assert call["display_hint"] == "Password input"
    assert call["change_request"]["fields"][0]["masked"] is True
    # The projection is a sibling of parameters, never nested inside it.
    assert "change_request" not in call["parameters"]
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_change_request_and_approval_kind_coercion_drops_malformed() -> None:
    """v11 (SPEC-054 R-1/R-3): an out-of-vocabulary ``approval_kind`` degrades
    to absent (today's tool-level card) and a ``change_request`` without a
    summary sentence is dropped, so a malformed projection can never fail the
    frame's ``additionalProperties:false`` validation."""
    raw = {
        "type": "confirmation_request",
        "confirm_id": "cf-bad",
        "approval_kind": "admin",  # not in the {flow, action} vocabulary
        "pending_calls": [
            {
                "call_id": "c1",
                "tool_name": "k8s.delete_pod",
                "change_request": {"fields": []},  # no summary -> dropped
            }
        ],
    }
    event = _normalize_stream_event(raw, "ses-1", "req-1")
    dumped = json.loads(event.model_dump_json(exclude_none=True))
    assert "approval_kind" not in dumped
    assert "change_request" not in dumped["pending_calls"][0]
    jsonschema.validate(dumped, load_schema("agent-stream-event.schema.json"))


def test_confirmation_record_with_approval_kind_and_message_conforms_to_session_contract() -> None:
    """v11 (SPEC-054 R-1/R-4): the durable card model carries ``approval_kind``
    and ``message``, and a pending call carries the ``change_request``
    projection, so the session-detail contract must allow them — an action card
    served to the approver inbox / owner transcript would otherwise fail the
    confirmation item's ``additionalProperties:false``. Locks model<->schema
    parity for the SPEC-054 record fields."""
    from agent_service.schemas.v2 import ConfirmationRecordModel

    sentence = 'Delete pod "scratch-restart-demo" in namespace "default"'
    card = ConfirmationRecordModel(
        confirm_id="cf-action",
        session_id="ses-1",
        owner_user_id="alice",
        pending_calls=[
            {
                "call_id": "c1",
                "tool_name": "k8s.delete_pod",
                "parameters": {"name": "scratch-restart-demo"},
                "change_request": {"summary": sentence},
            }
        ],
        action="tools:mutate",
        approval_kind="action",
        message=sentence,
    )
    dumped = json.loads(card.model_dump_json())
    item_schema = load_schema("agent-session.schema.json")["properties"][
        "confirmations"
    ]["items"]
    jsonschema.validate(dumped, item_schema)
    assert dumped["approval_kind"] == "action"
    assert dumped["message"] == sentence


def test_chat_confirm_request_conforms_to_contract() -> None:
    schema = load_schema("chat-confirm.schema.json")
    jsonschema.validate(
        {"session_id": "ses-1", "confirm_id": "cf-1", "decision": "approve"},
        schema,
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"session_id": "ses-1", "confirm_id": "cf-1", "decision": "maybe"},
            schema,
        )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"session_id": "ses-1", "decision": "approve", "user_id": "alice"},
            schema,
        )
