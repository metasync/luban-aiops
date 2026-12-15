"""SPEC-081 R-1: the free-form candidate elicitation seam (read-only planning).

These prove the operator-ratified mechanism that produces the v1 multi-step
source: a single READ-ONLY ``executor`` turn that emits the ordered candidate
plan as kernel-validated structured output (SPEC-017 R-2), normalized into the
candidate dicts ``synthesize_remediation_plan`` vets. The seam composes a
proposal and dispatches nothing — it binds ``executor`` for provenance yet runs
``read_only=True`` (so it can never park), rides its own ``::orch::planning``
sub-session (never the owning session's park slot), and tolerates a
missing/malformed payload by yielding no candidates (the tier-3 declared step
then stands). The guardrail package downstream remains the fail-closed authority
on each returned candidate.
"""

from __future__ import annotations

import asyncio

import pytest
from agent_service.runtime_settings import RuntimeSettings
from agent_service.services.remediation_composition import CompositionResult

from agent_service.runtime_kernel import BlockingReply
from agent_service.services.agent_role import AgentRole, current_agent_role_value
from agent_service.services.orchestration import (
    PLAN_PROPOSAL_SCHEMA,
    DiagnosisProfile,
    DiagnosisResult,
    MemberStep,
    _extract_candidates,
    _plan_proposal_prompt,
    compose_remediation_candidates,
)

_ADMITTED = frozenset({"k8s.delete_pod", "k8s.restart_deploy"})


def _profile() -> DiagnosisProfile:
    return DiagnosisProfile(
        name="k8s-pod-degradation",
        trigger="pod restarts climbing",
        read_families=("k8s.read",),
        steps=(MemberStep(task_id="m1", prompt="inspect the pod"),),
        remediation_shape="restart the degraded service",
    )


class _Call:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class FakeKernel:
    """Records each turn and returns a canned structured payload."""

    def __init__(self, structured):
        self.settings = RuntimeSettings(api_key="offline", tool_gateway_url="https://invalid.example",
                                        remediation_plan_freeform_enabled=True)
        self._structured = structured
        self.calls: list[_Call] = []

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
        self.calls.append(
            _Call(
                role=current_agent_role_value(),
                message=message,
                session_id=session_id,
                user_name=user_name,
                bearer_token=bearer_token,
                response_schema=response_schema,
                model_id=model_id,
                read_only=read_only,
            )
        )
        return BlockingReply("prose", self._structured)


@pytest.fixture(autouse=True)
def offline_catalog(monkeypatch):
    async def discover(*args, **kwargs):
        return [{"name": name, "risk_level": "write", "parameters_schema": {
            "type": "object", "properties": {"name": {"type": "string"},
                "namespace": {"type": "string"}}, "required": ["name"],
        }} for name in _ADMITTED]
    monkeypatch.setattr("agent_service.tools.gateway_tools.discover_composition_tools", discover)


def _compose(kernel, **over) -> CompositionResult:
    kwargs = dict(
        profile=_profile(),
        goal="restore checkout",
        diagnosis=DiagnosisResult(_profile().name, "restore checkout", "pod is crash-looping", (), 1, 20, False),
        session_id="ses-1",
        user_name="alice",
        bearer_token="tok",
    )
    kwargs.update(over)
    return asyncio.run(compose_remediation_candidates(kernel, **kwargs))


def test_compose_normalizes_structured_steps() -> None:
    kernel = FakeKernel(
        {
            "steps": [
                {
                    "tool_name": "k8s.delete_pod",
                    "arguments": {"namespace": "default", "name": "checkout-7d9"},
                    "intent": "Drain the bad pod",
                    "expected_postcondition": "the pod is recreated and Ready",
                },
                {
                    "tool_name": "k8s.restart_deploy",
                    "arguments": {"namespace": "default", "name": "checkout"},
                    "intent": "Restart the deployment",
                    "expected_postcondition": "the rollout completes",
                },
            ]
        }
    )
    result = _compose(kernel)
    assert result.outcome == "valid"
    candidates = result.candidates
    assert [c["tool_name"] for c in candidates] == [
        "k8s.delete_pod",
        "k8s.restart_deploy",
    ]
    assert candidates[0]["intent"] == "Drain the bad pod"
    assert candidates[1]["expected_postcondition"] == "the rollout completes"


def test_compose_binds_executor_read_only_on_the_planning_subsession() -> None:
    kernel = FakeKernel({"steps": []})
    _compose(kernel)
    assert len(kernel.calls) == 1
    call = kernel.calls[0]
    # Provenance is the executor, but the turn is read-only so it can never park
    # or dispatch; it rides its own sub-session, not the owning session.
    assert call.role == AgentRole.EXECUTOR.value
    assert call.read_only is True
    assert call.session_id == "ses-1::orch::planning"
    assert call.response_schema is not PLAN_PROPOSAL_SCHEMA
    assert call.response_schema["properties"]["steps"]["items"]["properties"]["tool_name"]["enum"] == sorted(_ADMITTED)


def test_compose_returns_empty_when_no_structured_output() -> None:
    assert _compose(FakeKernel(None)).outcome == "invalid"


def test_compose_returns_empty_when_steps_missing_or_invalid() -> None:
    assert _compose(FakeKernel({})).outcome == "invalid"
    assert _compose(FakeKernel({"steps": "not-a-list"})).outcome == "invalid"


def test_extract_candidates_skips_non_dict_steps() -> None:
    structured = {
        "steps": [
            {"tool_name": "k8s.delete_pod", "arguments": {}, "intent": "a",
             "expected_postcondition": "b"},
            "garbage",
            None,
        ]
    }
    candidates = _extract_candidates(structured)
    assert len(candidates) == 1
    assert candidates[0]["tool_name"] == "k8s.delete_pod"


def test_extract_candidates_only_reads_the_four_known_keys() -> None:
    # An extra key the schema forbids is dropped, never smuggled downstream.
    structured = {
        "steps": [
            {
                "tool_name": "k8s.delete_pod",
                "arguments": {"pod": "p"},
                "intent": "i",
                "expected_postcondition": "pc",
                "smuggled": "rm -rf /",
            }
        ]
    }
    candidate = _extract_candidates(structured)[0]
    assert set(candidate) == {
        "tool_name",
        "arguments",
        "intent",
        "expected_postcondition",
    }


def test_prompt_names_admitted_tools_and_frames_a_proposal() -> None:
    prompt = _plan_proposal_prompt(
        "restore checkout", _profile(), "pod is crash-looping", _ADMITTED
    )
    # The admitted allowlist is surfaced so the agent proposes only vetted tools.
    assert "k8s.delete_pod" in prompt
    assert "k8s.restart_deploy" in prompt
    # Proposal-only framing: no dispatch, distinct-human approval, no scripts.
    assert "never dispatch" in prompt
    assert "distinct human approver" in prompt
    assert "no scripts" in prompt


def test_prompt_with_no_admitted_tools_says_none() -> None:
    prompt = _plan_proposal_prompt("g", _profile(), "d", frozenset())
    assert "(none)" in prompt
