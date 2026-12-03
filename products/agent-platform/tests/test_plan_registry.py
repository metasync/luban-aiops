"""SPEC-081 R-2/R-3/R-6: the in-flight multi-step remediation-plan registry.

The ``PlanRegistry`` is the kernel-side plan-state holder beside the SPEC-080
``ConfirmationRegistry`` park slot: the confirmation registry holds the ONE
parked card, the plan registry holds the plan that card is a step of, so the
just-in-time loop can stage step k+1 after step k's approved execution
completes. These tests pin the registry's in-memory semantics in isolation —
at most one active plan per session, an advancing step cursor, single-use
clearing on completion/abort/expiry, and independent per-session state.
"""

from __future__ import annotations

import pytest

from agent_service.services.hitl_confirmations import PLAN_REGISTRY, PlanRegistry
from agent_service.services.orchestration import (
    DECLARED_STEP_SOURCE,
    FREEFORM_STEP_SOURCE,
    DiagnosisProfile,
    MemberStep,
    RemediationPlan,
    RemediationStep,
)


def _profile() -> DiagnosisProfile:
    return DiagnosisProfile(
        name="k8s-pod-degradation",
        trigger="pod restarts climbing",
        read_families=("k8s.read",),
        steps=(MemberStep(task_id="m1", prompt="inspect the pod"),),
        remediation_shape="restart the degraded service",
    )


def _plan(step_count: int = 3) -> RemediationPlan:
    steps = tuple(
        RemediationStep(
            step_index=i,
            intent=f"step {i}",
            expected_postcondition=f"postcondition {i}",
            source=FREEFORM_STEP_SOURCE,
            tool_name="k8s.restart_service",
            arguments={"service": "checkout"},
        )
        for i in range(1, step_count + 1)
    )
    return RemediationPlan(
        plan_id="plan-1",
        summary="restart; verify; re-check",
        steps=steps,
        source=FREEFORM_STEP_SOURCE,
    )


@pytest.fixture(autouse=True)
def _clean_registry():
    PLAN_REGISTRY._by_session.clear()
    yield
    PLAN_REGISTRY._by_session.clear()


class TestPlanRegistry:
    def test_start_registers_step_one_parked(self) -> None:
        registry = PlanRegistry()
        plan = _plan()
        active = registry.start(
            "ses-1", plan=plan, profile=_profile(), goal="restore checkout"
        )
        assert active.session_id == "ses-1"
        assert active.plan is plan
        assert active.parked_step_index == 1
        assert registry.get("ses-1") is active

    def test_get_returns_none_for_unknown_session(self) -> None:
        registry = PlanRegistry()
        assert registry.get("nope") is None

    def test_set_parked_step_advances_the_cursor(self) -> None:
        registry = PlanRegistry()
        registry.start("ses-1", plan=_plan(), profile=_profile(), goal="g")
        registry.set_parked_step("ses-1", 2)
        assert registry.get("ses-1").parked_step_index == 2

    def test_set_parked_step_is_a_noop_without_an_active_plan(self) -> None:
        # A late advance after completion/abort never resurrects a cleared plan.
        registry = PlanRegistry()
        registry.set_parked_step("ses-1", 2)
        assert registry.get("ses-1") is None

    def test_clear_drops_the_active_plan(self) -> None:
        registry = PlanRegistry()
        registry.start("ses-1", plan=_plan(), profile=_profile(), goal="g")
        registry.clear("ses-1")
        assert registry.get("ses-1") is None

    def test_clear_unknown_session_is_safe(self) -> None:
        registry = PlanRegistry()
        registry.clear("nope")  # no raise

    def test_start_replaces_a_stale_plan(self) -> None:
        # R-6: a fresh remediation-intent turn supersedes an abandoned plan and
        # carries a NEW plan id, so the old cursor never leaks into the new plan.
        registry = PlanRegistry()
        registry.start("ses-1", plan=_plan(), profile=_profile(), goal="old")
        registry.set_parked_step("ses-1", 3)
        fresh = RemediationPlan(
            plan_id="plan-2",
            summary="a different arc",
            steps=(
                RemediationStep(
                    step_index=1,
                    intent="declared step",
                    expected_postcondition="",
                    source=DECLARED_STEP_SOURCE,
                ),
                RemediationStep(
                    step_index=2,
                    intent="another",
                    expected_postcondition="pc",
                    source=FREEFORM_STEP_SOURCE,
                    tool_name="k8s.restart_service",
                ),
            ),
            source=FREEFORM_STEP_SOURCE,
        )
        active = registry.start(
            "ses-1", plan=fresh, profile=_profile(), goal="new"
        )
        assert active.plan.plan_id == "plan-2"
        assert active.parked_step_index == 1
        assert active.goal == "new"

    def test_sessions_hold_independent_plans(self) -> None:
        registry = PlanRegistry()
        registry.start("ses-1", plan=_plan(2), profile=_profile(), goal="g1")
        registry.start("ses-2", plan=_plan(3), profile=_profile(), goal="g2")
        registry.set_parked_step("ses-1", 2)
        assert registry.get("ses-1").parked_step_index == 2
        assert registry.get("ses-2").parked_step_index == 1
        registry.clear("ses-1")
        assert registry.get("ses-1") is None
        assert registry.get("ses-2") is not None


class TestProcessSingleton:
    def test_module_singleton_is_a_plan_registry(self) -> None:
        assert isinstance(PLAN_REGISTRY, PlanRegistry)

    def test_singleton_start_and_clear_round_trip(self) -> None:
        PLAN_REGISTRY.start(
            "ses-x", plan=_plan(), profile=_profile(), goal="g"
        )
        assert PLAN_REGISTRY.get("ses-x") is not None
        PLAN_REGISTRY.clear("ses-x")
        assert PLAN_REGISTRY.get("ses-x") is None
