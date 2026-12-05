"""Contract alignment: AuditEvent conforms to audit-event.schema.json (SPEC-013 R-1).

The audit service stores and returns envelopes verbatim, so its pydantic model
must bind tightly to the shared contract that all emitters produce.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
from pydantic import ValidationError

from audit_service.schemas.audit import AuditEvent, IngestRequest, EventType, Outcome
from audit_service.schemas.summary import AuditSummaryResponse

SCHEMAS_DIR = (
    Path(__file__).resolve().parents[3] / "shared" / "shared-contracts" / "schemas"
)


def _load_schema(name: str) -> dict:
    return json.loads((SCHEMAS_DIR / name).read_text())


def _event(**overrides) -> AuditEvent:
    fields = {
        "event_id": "evt-1",
        "occurred_at": datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc),
        "event_type": "tool_invoked",
        "service": "tool-gateway",
        "request_id": "req-1",
        "outcome": "success",
        "details": {"tool_name": "k8s.list_pods"},
    }
    fields.update(overrides)
    return AuditEvent(**fields)


class AuditEventContractTests(unittest.TestCase):
    schema_name = "audit-event.schema.json"

    def test_model_properties_match_contract_properties(self) -> None:
        contract = _load_schema(self.schema_name)
        model_properties = set(AuditEvent.model_json_schema()["properties"])
        contract_properties = set(contract["properties"])
        self.assertEqual(model_properties, contract_properties)

    def test_contract_required_fields_are_required_or_defaulted(self) -> None:
        contract = _load_schema(self.schema_name)
        for field_name in contract.get("required", []):
            field = AuditEvent.model_fields[field_name]
            self.assertTrue(
                field.is_required() or field.get_default() is not None,
                f"AuditEvent.{field_name} may serialize as absent but the "
                f"contract requires it",
            )

    def test_model_forbids_extras_like_contract(self) -> None:
        contract = _load_schema(self.schema_name)
        if contract.get("additionalProperties") is False:
            self.assertEqual(AuditEvent.model_config.get("extra"), "forbid")

    def test_full_event_validates_against_contract(self) -> None:
        event = _event(
            subject="user-1",
            username="alice",
            actor="platform-gateway",
            roles=["operator"],
            session_id="ses-1",
        )
        jsonschema.validate(
            event.model_dump(mode="json", exclude_none=True),
            _load_schema(self.schema_name),
        )

    def test_minimal_event_validates_against_contract(self) -> None:
        # Optional identity fields omitted entirely (not nulled).
        event = _event()
        dumped = event.model_dump(mode="json", exclude_none=True)
        self.assertNotIn("subject", dumped)
        self.assertNotIn("username", dumped)
        jsonschema.validate(dumped, _load_schema(self.schema_name))

    def test_model_enum_values_match_contract(self) -> None:
        # An emitter-side event type accepted by the contract but missing
        # from the model gets the whole batch rejected with 400 at ingest,
        # so the enum vocabulary must stay in lockstep with the schema.
        contract = _load_schema(self.schema_name)
        contract_types = set(contract["properties"]["event_type"]["enum"])
        model_types = set(getattr(EventType, "__args__", EventType))
        self.assertEqual(model_types, contract_types)
        contract_outcomes = set(contract["properties"]["outcome"]["enum"])
        model_outcomes = set(getattr(Outcome, "__args__", Outcome))
        self.assertEqual(model_outcomes, contract_outcomes)

    def test_event_type_enum_is_closed_and_unchanged_at_24(self) -> None:
        # SPEC-080 R-8: a read-only clarification rides the existing
        # ``chat_started`` / ``chat_completed`` turn bracket and mints **no** new
        # event_type. SPEC-081 R-10 later added the one ``remediation_skill_
        # draft_generated`` value (a plan-draft export, not a clarification),
        # bringing the closed vocabulary to exactly 24. The parity guard above
        # proves model and schema agree; this pins the *count* and the SPEC-080
        # deferral so an unratified widening (the OQ-3 ``clarification_asked`` /
        # ``clarification_answered``) cannot land silently.
        contract = _load_schema(self.schema_name)
        contract_types = contract["properties"]["event_type"]["enum"]
        model_types = list(getattr(EventType, "__args__", EventType))
        self.assertEqual(len(contract_types), 24)
        self.assertEqual(len(model_types), 24)
        self.assertEqual(len(set(contract_types)), 24)  # no duplicate members
        # The turn brackets a parked/resumed clarification rides are present ...
        for bracket in ("chat_started", "chat_completed"):
            self.assertIn(bracket, contract_types)
        # ... and no clarification-specific type was minted (attribution deferred).
        for deferred in ("clarification_asked", "clarification_answered"):
            self.assertNotIn(deferred, contract_types)
            self.assertNotIn(deferred, model_types)

    def test_delegation_mode_vocabulary_omission_and_rejection(self) -> None:
        from audit_service.schemas.audit import AuditQuery, DelegationMode

        schema = _load_schema(self.schema_name)
        self.assertEqual(set(DelegationMode.__args__),
                         set(schema["properties"]["delegation_mode"]["enum"]))
        self.assertNotIn("delegation_mode", _event().model_dump(exclude_none=True))
        for event in (_event(), _event(delegation_mode=None)):
            self.assertNotIn("delegation_mode", event.model_dump(mode="json"))
            self.assertNotIn("delegation_mode", json.loads(event.model_dump_json()))
            self.assertNotIn("delegation_mode", IngestRequest(events=[event]).model_dump()["events"][0])
            self.assertIsNone(event.model_dump()["subject"])  # Existing optional fields unchanged.
        for mode in ("user_delegated", "acting_service", "none"):
            payload = _event(delegation_mode=mode).model_dump(mode="json", exclude_none=True)
            jsonschema.validate(payload, schema)
            self.assertEqual(AuditQuery(delegation_mode=mode).delegation_mode, mode)
        for invalid in ("delegated", "", 1):
            with self.assertRaises(ValidationError):
                _event(delegation_mode=invalid)
            with self.assertRaises(ValidationError):
                AuditQuery(delegation_mode=invalid)
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate({**payload, "delegation_mode": invalid}, schema)

    def test_agent_role_vocabulary_omission_and_rejection(self) -> None:
        # SPEC-075: the additive attribution dimension mirrors delegation_mode —
        # a closed vocabulary in lockstep with the contract, omitted (never
        # null) when unscoped so today's single-agent events audit byte-
        # identically, and rejected fail-closed on any out-of-set value.
        from audit_service.schemas.audit import AgentRole, AuditQuery

        schema = _load_schema(self.schema_name)
        self.assertEqual(set(AgentRole.__args__),
                         set(schema["properties"]["agent_role"]["enum"]))
        self.assertNotIn("agent_role", _event().model_dump(exclude_none=True))
        for event in (_event(), _event(agent_role=None)):
            self.assertNotIn("agent_role", event.model_dump(mode="json"))
            self.assertNotIn("agent_role", json.loads(event.model_dump_json()))
            self.assertNotIn("agent_role", IngestRequest(events=[event]).model_dump()["events"][0])
            self.assertIsNone(event.model_dump()["subject"])  # Existing optional fields unchanged.
        for role in ("diagnostician", "orchestrator", "executor"):
            payload = _event(agent_role=role).model_dump(mode="json", exclude_none=True)
            jsonschema.validate(payload, schema)
            self.assertEqual(AuditQuery(agent_role=role).agent_role, role)
        for invalid in ("planner", "", 1):
            with self.assertRaises(ValidationError):
                _event(agent_role=invalid)
            with self.assertRaises(ValidationError):
                AuditQuery(agent_role=invalid)
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate({**payload, "agent_role": invalid}, schema)

    def test_session_deleted_event_validates(self) -> None:
        # SPEC-022 R-1: the gateway emits session_deleted on workspace
        # deletes; the model must accept it like the contract does.
        event = _event(event_type="session_deleted", session_id="ses-1")
        jsonschema.validate(
            event.model_dump(mode="json", exclude_none=True),
            _load_schema(self.schema_name),
        )

    def test_incident_skill_draft_generated_event_validates(self) -> None:
        # SPEC-045 R-3: agent-platform emits the incident-anchored entry
        # point's event; it carries the incident id, never a session id.
        event = _event(
            event_type="incident_skill_draft_generated",
            details={
                "incident_id": "inc-abc123",
                "mode": "generated",
                "validation": "passed",
            },
        )
        jsonschema.validate(
            event.model_dump(mode="json", exclude_none=True),
            _load_schema(self.schema_name),
        )

    def test_skill_graduated_event_validates(self) -> None:
        # SPEC-055 R-4: agent-platform emits skill_graduated when a session's
        # captured authoring trace is graduated into an executable-flow draft.
        event = _event(
            event_type="skill_graduated",
            service="agent-service",
            session_id="ses-1",
            details={
                "session_id": "ses-1",
                "mode": "executable_flow",
                "validation": "passed",
                "step_count": 4,
            },
        )
        jsonschema.validate(
            event.model_dump(mode="json", exclude_none=True),
            _load_schema(self.schema_name),
        )

    def test_secret_delivered_event_validates(self) -> None:
        # SPEC-062 R-3/R-4: tool-gateway emits secret_delivered when a generated
        # secret reaches a human (portal-copy redemption or SMTP accept). It
        # carries the channel and recipient but never the value.
        event = _event(
            event_type="secret_delivered",
            service="tool-gateway",
            session_id="ses-1",
            details={
                "delivery_id": "dlv-abc123",
                "channel": "portal_copy",
                "recipient": "alice",
            },
        )
        jsonschema.validate(
            event.model_dump(mode="json", exclude_none=True),
            _load_schema(self.schema_name),
        )

    def test_target_authorization_event_validates(self) -> None:
        # SPEC-070 (plan line 155): the narrowly scoped authorization-lifecycle
        # event. It records an actual enrollment/renewal/cancel/expiry/revoke
        # outcome with bounded operation/outcome/reason fields plus normal
        # correlation — never a browser proof, credential, or provider URL, and
        # never a fabricated tool_invoked success standing in for a callback.
        event = _event(
            event_type="target_authorization",
            service="tool-gateway",
            session_id="ses-1",
            outcome="success",
            delegation_mode="user_delegated",
            details={
                "operation": "enroll",
                "authorization_outcome": "authorized",
                "challenge_id": "11111111-1111-4111-8111-111111111111",
                "target": "Automation",
            },
        )
        jsonschema.validate(
            event.model_dump(mode="json", exclude_none=True),
            _load_schema(self.schema_name),
        )

    def test_document_events_validate(self) -> None:
        # SPEC-039 R-5: agent-service emits document_created /
        # document_published / cross-owner document_read; the model must
        # accept all three like the contract does.
        for event_type, details in (
            (
                "document_created",
                {
                    "document_id": "doc-1",
                    "document_type": "shift_summary",
                    "own_session_count": 1,
                    "foreign_session_count": 0,
                    "cited_record_count": 3,
                    "prose_status": "not_requested",
                },
            ),
            (
                "document_published",
                {"document_id": "doc-1", "document_type": "shift_summary"},
            ),
            (
                "document_read",
                {
                    "document_id": "doc-1",
                    "document_type": "shift_summary",
                    "owner_user_id": "alice",
                },
            ),
        ):
            event = _event(
                event_type=event_type, service="agent-service", details=details
            )
            jsonschema.validate(
                event.model_dump(mode="json", exclude_none=True),
                _load_schema(self.schema_name),
            )

    def test_model_rejects_unknown_event_type(self) -> None:
        with self.assertRaises(ValidationError):
            _event(event_type="not_a_type")

    def test_model_rejects_unknown_outcome(self) -> None:
        with self.assertRaises(ValidationError):
            _event(outcome="maybe")

    def test_model_rejects_extra_field_like_contract(self) -> None:
        payload = _event().model_dump(mode="json", exclude_none=True)
        payload["unexpected"] = "field"
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(payload, _load_schema(self.schema_name))
        with self.assertRaises(ValidationError):
            AuditEvent.model_validate(
                {**payload, "occurred_at": "2026-08-01T12:00:00+00:00"}
            )


class IngestRequestContractTests(unittest.TestCase):
    def test_requires_at_least_one_event(self) -> None:
        with self.assertRaises(ValidationError):
            IngestRequest.model_validate({"events": []})

    def test_accepts_event_batch(self) -> None:
        request = IngestRequest.model_validate(
            {"events": [_event().model_dump(mode="json", exclude_none=True)]}
        )
        self.assertEqual(len(request.events), 1)


class AuditSummaryContractTests(unittest.TestCase):
    """Summary response binds to audit-summary.schema.json (SPEC-046 R-4)."""

    schema_name = "audit-summary.schema.json"

    def _summary_payload(self) -> dict:
        return AuditSummaryResponse(
            total_events=3,
            window={"event_type": "tool_invoked"},
            by_event_type=[{"name": "tool_invoked", "count": 3}],
            by_outcome=[{"name": "success", "count": 3}],
            by_service=[
                {"name": "platform-gateway", "count": 2},
                {"name": "tool-gateway", "count": 1},
            ],
            top_actors=[{"name": "alice", "count": 3}],
            decision_chain={
                "confirmation_decided": 0,
                "execution_requested": 0,
                "execution_completed": 0,
                "execution_rejected": 0,
            },
        ).model_dump(mode="json")

    def test_model_properties_match_contract_properties(self) -> None:
        contract = _load_schema(self.schema_name)
        model_properties = set(AuditSummaryResponse.model_json_schema()["properties"])
        contract_properties = set(contract["properties"])
        self.assertEqual(model_properties, contract_properties)

    def test_full_summary_validates_against_contract(self) -> None:
        jsonschema.validate(self._summary_payload(), _load_schema(self.schema_name))

    def test_empty_summary_validates_against_contract(self) -> None:
        payload = AuditSummaryResponse(
            total_events=0,
            window={},
            by_event_type=[],
            by_outcome=[],
            by_service=[],
            top_actors=[],
            decision_chain={
                "confirmation_decided": 0,
                "execution_requested": 0,
                "execution_completed": 0,
                "execution_rejected": 0,
            },
        ).model_dump(mode="json")
        jsonschema.validate(payload, _load_schema(self.schema_name))

    def test_contract_rejects_extra_section(self) -> None:
        payload = self._summary_payload()
        payload["by_details"] = []
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(payload, _load_schema(self.schema_name))

    def test_model_forbids_extras_like_contract(self) -> None:
        with self.assertRaises(ValidationError):
            AuditSummaryResponse.model_validate(
                {**self._summary_payload(), "unexpected": 1}
            )


if __name__ == "__main__":
    unittest.main()
