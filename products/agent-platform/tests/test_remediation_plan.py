"""SPEC-081 R-1 tests: the multi-step remediation-plan synthesis + guardrails.

These prove published-template preference, the pure synthesis guardrails,
and the two GitOps-pinned knobs (``AGENT_REMEDIATION_PLAN_MAX_STEPS`` /
``..._FREEFORM_ENABLED``). Pure synthesis retains its historical empty-input
behavior for compatibility; SPEC-083's production entry admits only validated
nonempty tier-2 proposals and never falls back after a tier-2 attempt. The new
schema-guided suite proves that boundary. Nothing here dispatches, and a plan
that never exceeds one step keeps the existing single-proposal park shape.
"""

import pytest

from agent_service.runtime_settings import RuntimeSettings
from agent_service.services.orchestration import (
    DECLARED_STEP_SOURCE,
    FREEFORM_STEP_SOURCE,
    DiagnosisProfile,
    DiagnosisResult,
    FreeFormStepRejected,
    MemberStep,
    RemediationPlan,
    synthesize_remediation_plan,
)

_ADMITTED = frozenset({"k8s.delete_pod", "k8s.restart_deploy"})


def _profile(remediation_shape: str | None) -> DiagnosisProfile:
    return DiagnosisProfile(
        name="test-profile",
        trigger="operator-invoked",
        read_families=("k8s",),
        steps=(MemberStep(task_id="m0", prompt="read pods"),),
        remediation_shape=remediation_shape,
    )


def _diagnosis(*, budget_limited: bool = False) -> DiagnosisResult:
    return DiagnosisResult(
        profile="test-profile",
        goal="restore checkout",
        diagnosis="pod is crash-looping",
        member_summaries=(),
        steps_used=1,
        budget=20,
        budget_limited=budget_limited,
    )


def _candidate(tool="k8s.delete_pod", **over) -> dict:
    base = {
        "tool_name": tool,
        "arguments": {"namespace": "default", "pod": "checkout-7d9"},
        "intent": f"Delete the crash-looping {tool} target",
        "expected_postcondition": "the pod is recreated and Ready",
    }
    base.update(over)
    return base


# ---------------------------------------------------------------------------
# Tier 1 — the runbook-declared stageable profile is preferred.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("case", ["match", "no_match", "partial", "masked", "forbidden", "unadmitted", "malformed"])
def test_published_template_preference_requires_fresh_evidence(monkeypatch, case):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from agent_service.services import orchestration as orch, skills_client
    from agent_service.services.hitl_confirmations import PLAN_REGISTRY

    candidates = [_candidate(), _candidate("k8s.restart_deploy")]
    if case == "masked":
        candidates[0]["arguments"]["pod"] = "***"
    if case == "forbidden":
        candidates[0]["arguments"] = {"script": "do something"}
    if case == "unadmitted":
        candidates[0]["tool_name"] = "unknown.action"
    if case == "malformed":
        candidates[0]["retry"] = True
    published = {"skill_id": "team/recovery", "kind": "knowledge",
                 "remediation_plan": {"profile": "test-profile", "steps": candidates}}
    lookup = AsyncMock(return_value=[published])
    monkeypatch.setattr(skills_client, "find_remediation_templates", lookup)
    monkeypatch.setattr(orch, "_resolve_admitted_tools", AsyncMock(return_value=_ADMITTED))
    diagnosis = _diagnosis(budget_limited=case == "partial")
    fresh = AsyncMock(return_value=diagnosis)
    monkeypatch.setattr(orch, "run_bounded_diagnosis", fresh)
    from agent_service.services.remediation_composition import CompositionResult
    freeform = AsyncMock(return_value=CompositionResult("no_proposal", "empty_proposal"))
    monkeypatch.setattr(orch, "compose_remediation_candidates", freeform)
    kernel = SimpleNamespace(
        settings=RuntimeSettings(skills_service_url="http://skills.test", skills_client_secret="fixture",
                                 remediation_plan_freeform_enabled=True),
        reply_text=AsyncMock(return_value=("", {"applicable": case == "match"})),
        build_plan_review_frame=Mock(return_value={"clarification_id": "review-template"}),
    )
    staging = AsyncMock(return_value=SimpleNamespace())
    monkeypatch.setattr(orch, "_stage_composed_plan", staging)
    result = asyncio.run(orch.run_conversational_remediation(
        kernel, profile=_profile("restart"), goal="restore checkout", session_id="template-case",
        user_name="alice", bearer_token="delegated",
    ))
    try:
        fresh.assert_awaited_once()
        if case == "match":
            assert result.plan.source == "template"
            assert [s.tool_name for s in result.plan.steps] == [c["tool_name"] for c in candidates]
            assert result.clarification_request == {"clarification_id": "review-template"}
            freeform.assert_not_called()
            staging.assert_not_called()
            assert kernel.reply_text.call_args.kwargs["read_only"] is True
            assert kernel.reply_text.call_args.kwargs["bearer_token"] == "delegated"
        else:
            freeform.assert_awaited_once()
            assert result.plan is None
            staging.assert_not_called()
            kernel.build_plan_review_frame.assert_not_called()
    finally:
        PLAN_REGISTRY.clear("template-case")


class TestDeclaredTier:
    def test_declared_shape_yields_a_single_step_plan(self) -> None:
        plan = synthesize_remediation_plan(
            profile=_profile("restart the checkout deployment"),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=False,
        )
        assert isinstance(plan, RemediationPlan)
        assert plan.source == DECLARED_STEP_SOURCE
        assert plan.step_count == 1
        assert plan.steps[0].source == DECLARED_STEP_SOURCE
        # The executor staging turn proposes the concrete call, so the declared
        # step names no tool up front (exactly the R1 single-proposal path).
        assert plan.steps[0].tool_name is None
        assert plan.steps[0].step_index == 1
        assert plan.plan_id.startswith("plan-")

    def test_freeform_supersedes_the_declared_single_step(self) -> None:
        # Grounding correction (operator-ratified): a single declared shape is
        # not a suitable multi-step template, so when the knob is on and the
        # agent composes candidates for a STAGEABLE profile, the free-form plan
        # SUPERSEDES the declared step. Production tier-3 is used only with
        # free-form disabled; no-proposal tier-2 now terminates (SPEC-083).
        plan = synthesize_remediation_plan(
            profile=_profile("restart the checkout deployment"),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=True,
            freeform_candidates=[
                _candidate("k8s.delete_pod"),
                _candidate("k8s.restart_deploy"),
            ],
        )
        assert plan.source == FREEFORM_STEP_SOURCE
        assert plan.step_count == 2
        assert all(s.source == FREEFORM_STEP_SOURCE for s in plan.steps)

    def test_explicit_plan_id_is_honored(self) -> None:
        plan = synthesize_remediation_plan(
            profile=_profile("restart"),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=False,
            plan_id="plan-fixed",
        )
        assert plan.plan_id == "plan-fixed"


# ---------------------------------------------------------------------------
# Tier 2 — guarded agent-composed free-form steps.
# ---------------------------------------------------------------------------
class TestFreeFormTier:
    def test_no_plan_without_a_shape_when_freeform_disabled(self) -> None:
        plan = synthesize_remediation_plan(
            profile=_profile(None),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=False,
            freeform_candidates=[_candidate()],
        )
        assert plan is None

    def test_no_plan_without_a_shape_or_candidates(self) -> None:
        plan = synthesize_remediation_plan(
            profile=_profile(None),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=True,
        )
        assert plan is None

    def test_diagnosis_only_never_gains_a_mutating_step(self) -> None:
        # Non-Goal: even with the knob on AND agent-composed candidates, a
        # DIAGNOSIS-ONLY profile (remediation_shape is None) fails closed and
        # never gains a mutating step — free-form composes only for a stageable
        # profile.
        plan = synthesize_remediation_plan(
            profile=_profile(None),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=True,
            freeform_candidates=[_candidate("k8s.delete_pod")],
        )
        assert plan is None

    def test_valid_candidates_compose_an_ordered_freeform_plan(self) -> None:
        plan = synthesize_remediation_plan(
            profile=_profile("restart the checkout deployment"),
            diagnosis=_diagnosis(),
            admitted_tools=_ADMITTED,
            freeform_enabled=True,
            freeform_candidates=[
                _candidate("k8s.delete_pod", intent="Drain the bad pod"),
                _candidate("k8s.restart_deploy", intent="Restart the deployment"),
            ],
        )
        assert plan.source == FREEFORM_STEP_SOURCE
        assert plan.step_count == 2
        assert [s.step_index for s in plan.steps] == [1, 2]
        assert [s.tool_name for s in plan.steps] == [
            "k8s.delete_pod",
            "k8s.restart_deploy",
        ]
        assert all(s.source == FREEFORM_STEP_SOURCE for s in plan.steps)
        assert all(s.expected_postcondition for s in plan.steps)

    def test_a_single_bad_candidate_refuses_the_whole_plan(self) -> None:
        # Fail-closed: a partially-unguarded plan can never park, so one bad
        # step refuses the entire plan rather than being silently dropped.
        with pytest.raises(FreeFormStepRejected) as exc:
            synthesize_remediation_plan(
                profile=_profile("restart the checkout deployment"),
                diagnosis=_diagnosis(),
                admitted_tools=_ADMITTED,
                freeform_enabled=True,
                freeform_candidates=[
                    _candidate("k8s.delete_pod"),
                    _candidate("k8s.delete_pod", expected_postcondition=""),
                ],
            )
        assert exc.value.code == "missing_postcondition"


# ---------------------------------------------------------------------------
# The R-1 free-form guardrail package (each guardrail fails closed).
# ---------------------------------------------------------------------------
class TestFreeFormGuardrails:
    def test_non_admitted_tool_is_refused(self) -> None:
        with pytest.raises(FreeFormStepRejected) as exc:
            synthesize_remediation_plan(
                profile=_profile("restart the checkout deployment"),
                diagnosis=_diagnosis(),
                admitted_tools=_ADMITTED,
                freeform_enabled=True,
                freeform_candidates=[_candidate("k8s.exec_shell")],
            )
        assert exc.value.code == "tool_not_admitted"

    def test_script_or_opaque_argument_is_refused(self) -> None:
        for key in ("script", "command", "expr", "code"):
            with pytest.raises(FreeFormStepRejected) as exc:
                synthesize_remediation_plan(
                    profile=_profile("restart the checkout deployment"),
                    diagnosis=_diagnosis(),
                    admitted_tools=_ADMITTED,
                    freeform_enabled=True,
                    freeform_candidates=[
                        _candidate(arguments={"namespace": "default", key: "rm -rf /"})
                    ],
                )
            assert exc.value.code == "opaque_or_script_argument"

    def test_incomplete_diagnosis_is_refused(self) -> None:
        # A budget-limited/partial SPEC-076 diagnosis never licenses an invented
        # mutating step.
        with pytest.raises(FreeFormStepRejected) as exc:
            synthesize_remediation_plan(
                profile=_profile("restart the checkout deployment"),
                diagnosis=_diagnosis(budget_limited=True),
                admitted_tools=_ADMITTED,
                freeform_enabled=True,
                freeform_candidates=[_candidate()],
            )
        assert exc.value.code == "diagnosis_incomplete"

    def test_unbounded_arguments_are_refused(self) -> None:
        with pytest.raises(FreeFormStepRejected) as exc:
            synthesize_remediation_plan(
                profile=_profile("restart the checkout deployment"),
                diagnosis=_diagnosis(),
                admitted_tools=_ADMITTED,
                freeform_enabled=True,
                freeform_candidates=[_candidate(arguments="not-a-dict")],
            )
        assert exc.value.code == "unbounded_arguments"


# ---------------------------------------------------------------------------
# The two GitOps-pinned knobs (SPEC-081 R-1/R-9).
# ---------------------------------------------------------------------------
def _settings(**kwargs) -> RuntimeSettings:
    return RuntimeSettings(
        api_key="test-key", tool_gateway_url="http://gw:8080", **kwargs
    )


class TestPlanKnobs:
    def test_defaults(self) -> None:
        settings = _settings()
        assert settings.remediation_plan_max_steps == 3
        assert settings.remediation_plan_freeform_enabled is False

    @pytest.mark.parametrize("bad", [0, -1, 6, 100])
    def test_max_steps_out_of_range_fails_startup(self, bad: int) -> None:
        with pytest.raises(ValueError, match="AGENT_REMEDIATION_PLAN_MAX_STEPS"):
            _settings(remediation_plan_max_steps=bad)

    @pytest.mark.parametrize("ok", [1, 3, 5])
    def test_max_steps_within_ceiling_is_accepted(self, ok: int) -> None:
        assert _settings(remediation_plan_max_steps=ok).remediation_plan_max_steps == ok

    def test_from_env_reads_both_knobs(self, monkeypatch) -> None:
        monkeypatch.setenv("AGENT_REMEDIATION_PLAN_MAX_STEPS", "5")
        monkeypatch.setenv("AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED", "true")
        settings = RuntimeSettings.from_env()
        assert settings.remediation_plan_max_steps == 5
        assert settings.remediation_plan_freeform_enabled is True
