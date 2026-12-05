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


@pytest.fixture(params=["memory", "redis"])
def export_store(request, monkeypatch):
    import fakeredis
    from agent_service.services import session_service
    from agent_service.services.session_store import InMemorySessionStore, RedisSessionStore

    store = (InMemorySessionStore() if request.param == "memory" else
             RedisSessionStore(fakeredis.FakeRedis()))
    monkeypatch.setattr(session_service, "SESSION_STORE", store)
    return store


def test_terminal_exports_are_bounded_and_do_not_restore_cursor(export_store):
    from dataclasses import replace

    session = export_store.create_session("alice")
    registry = PlanRegistry()
    for index in range(12):
        registry.start(session.session_id, plan=replace(_plan(), plan_id=f"plan-{index}"),
                       profile=_profile(), goal="restore checkout")
        registry.clear(session.session_id, outcome="aborted")
    snapshots = export_store.load_plan_exports(session)
    assert [s["plan_id"] for s in snapshots] == [f"plan-{i}" for i in range(2, 12)]
    assert all(s["outcome"] == "aborted" for s in snapshots)
    assert all(step["execution"] == "not_executed" for s in snapshots for step in s["steps"])
    assert PlanRegistry().get(session.session_id) is None
    assert "plan_exports" not in export_store.get_session(session.session_id).model_dump()
    snapshots[0]["steps"].clear()
    assert len(export_store.load_plan_exports(session)[0]["steps"]) == 3


def test_export_requires_original_birth_and_delete_removes_history(export_store):
    session = export_store.create_session("alice", session_id="reuse")
    registry = PlanRegistry()
    registry.start(session.session_id, plan=_plan(), profile=_profile(), goal="g")
    export_store.delete_session(session.session_id)
    replacement = export_store.create_session("alice", session_id="reuse")
    registry.clear(session.session_id, outcome="aborted")
    assert export_store.load_plan_exports(replacement) == []
    assert export_store.load_plan_exports(session) == []
    registry.start(replacement.session_id, plan=_plan(), profile=_profile(), goal="g")
    registry.clear(replacement.session_id, outcome="expired")
    assert len(export_store.load_plan_exports(replacement)) == 1
    export_store.delete_session(replacement.session_id)
    assert export_store.load_plan_exports(replacement) == []


def test_internal_clear_is_not_a_terminal_archive(export_store):
    session = export_store.create_session("alice")
    registry = PlanRegistry()
    registry.start(session.session_id, plan=_plan(), profile=_profile(), goal="g")
    registry.clear(session.session_id)
    assert export_store.load_plan_exports(session) == []


def test_export_has_independent_execution_and_postcondition_facts(export_store):
    session = export_store.create_session("alice")
    registry = PlanRegistry()
    active = registry.start(session.session_id, plan=_plan(2), profile=_profile(), goal="g")
    registry.set_parked_step(session.session_id, 1, confirm_id="first")
    registry.record_execution(session.session_id, plan_id="plan-1", confirm_id="stale", completed=True)
    registry.record_postcondition(session.session_id, 1, True, plan_id="plan-1", confirm_id="first")
    assert active.step_outcomes == {}
    registry.record_execution(session.session_id, plan_id="plan-1", confirm_id="first", completed=False)
    registry.record_postcondition(session.session_id, 1, True, plan_id="plan-1", confirm_id="first")
    assert active.step_outcomes[1] == {"execution": "unknown"}
    registry.record_execution(session.session_id, plan_id="plan-1", confirm_id="first", completed=True)
    registry.record_postcondition(session.session_id, 1, True, plan_id="old-plan", confirm_id="first")
    registry.record_postcondition(session.session_id, 1, True, plan_id="plan-1", confirm_id="stale")
    assert active.step_outcomes[1] == {"execution": "completed"}
    registry.record_postcondition(session.session_id, 1, True, plan_id="plan-1", confirm_id="first")
    registry.set_parked_step(session.session_id, 2, confirm_id="second")
    registry.record_execution(session.session_id, plan_id="plan-1", confirm_id="second", completed=True)
    registry.clear(session.session_id, outcome="completed")
    snapshot = export_store.load_plan_exports(session)[0]
    assert [s["execution"] for s in snapshot["steps"]] == ["completed", "completed"]
    assert [s["postcondition"] for s in snapshot["steps"]] == ["confirmed", "not_checked"]
    assert snapshot["outcome"] == "completed"


def test_divergence_snapshot_preserves_original_unstaged_remainder(export_store):
    from dataclasses import replace

    session = export_store.create_session("alice")
    registry = PlanRegistry()
    original = _plan(7)
    plan = replace(original, steps=original.steps[:3], remainder=original.steps[3:])
    active = registry.start(session.session_id, plan=plan, profile=_profile(), goal="g")
    active.plan = replace(plan, remainder=plan.steps[1:] + plan.remainder)
    registry.mark_diverged(session.session_id, evidence="no", replan_confirm_id="replan")
    snapshot = export_store.load_plan_exports(session)[0]
    assert len(snapshot["steps"]) == 7
    assert [s["in_stage"] for s in snapshot["steps"]] == [True] * 3 + [False] * 4
    registry.clear(session.session_id, outcome="aborted")
    assert len(export_store.load_plan_exports(session)) == 1
    assert export_store.load_plan_exports(session)[0]["outcome"] == "aborted"


def test_snapshot_redacts_before_durable_write_without_changing_proposal(export_store):
    import json
    from dataclasses import replace

    session = export_store.create_session("alice")
    registry = PlanRegistry()
    raw = "fixture-sensitive-value"
    step = replace(_plan().steps[0], tool_name="k8s.delete_pod",
                   arguments={"namespace": "ops", "name": "checkout", "opaque": {"value": raw}},
                   intent=f"restart {raw}", expected_postcondition=f"check {raw}")
    plan = replace(_plan(), steps=(step,), summary=f"restore {raw}")
    registry.start(session.session_id, plan=plan, profile=_profile(), goal="g")
    registry.clear(session.session_id, outcome="aborted")
    snapshot = export_store.load_plan_exports(session)[0]
    assert raw not in json.dumps(snapshot)
    assert snapshot["steps"][0]["arguments"] == {"namespace": "ops", "name": "checkout", "opaque": "***"}
    assert plan.steps[0].arguments["opaque"]["value"] == raw
    if export_store.backend_name == "redis":
        assert raw.encode() not in export_store._client.get(f"session:{session.session_id}")


def test_export_store_failure_never_keeps_cursor_or_logs_arguments(export_store, monkeypatch, caplog):
    session = export_store.create_session("alice")
    registry = PlanRegistry()
    registry.start(session.session_id, plan=_plan(), profile=_profile(), goal="g")

    def fail(*args):
        raise RuntimeError("private payload must not be logged")

    monkeypatch.setattr(export_store, "save_plan_export", fail)
    registry.clear(session.session_id, outcome="failed")
    assert registry.get(session.session_id) is None
    assert "retention unavailable" in caplog.text
    assert "private payload" not in caplog.text


def test_export_expiry_does_not_refresh_or_resurrect_session(export_store):
    session = export_store.create_session("alice")
    registry = PlanRegistry()
    registry.start(session.session_id, plan=_plan(), profile=_profile(), goal="g")
    if export_store.backend_name == "redis":
        export_store._client.expire(f"session:{session.session_id}", 0)
    else:
        export_store._last_accessed[session.session_id] -= export_store.ttl_seconds + 1
    registry.clear(session.session_id, outcome="expired")
    assert export_store.load_plan_exports(session) == []
    assert export_store.get_session(session.session_id) is None


def test_redis_export_survives_new_store_and_bookkeeping():
    import fakeredis
    from agent_service.services.session_store import RedisSessionStore
    from agent_service.services.plan_exports import build_plan_export

    client = fakeredis.FakeRedis()
    first = RedisSessionStore(client)
    session = first.create_session("alice")
    active = PlanRegistry().start("unused", plan=_plan(), profile=_profile(), goal="g")
    snapshot = build_plan_export(active, "aborted")
    assert first.save_plan_export(session, snapshot)
    second = RedisSessionStore(client)
    second.touch_session(session.session_id)
    second.set_session_model(session.session_id, "model")
    assert second.load_plan_exports(second.get_session(session.session_id)) == [snapshot]
    assert PlanRegistry().get(session.session_id) is None


def test_snapshot_size_and_closed_shape_fail_without_partial_retention(export_store):
    from agent_service.services.plan_exports import build_plan_export

    session = export_store.create_session("alice")
    active = PlanRegistry().start("unused", plan=_plan(), profile=_profile(), goal="g")
    snapshot = build_plan_export(active, "aborted")
    snapshot["steps"][0]["arguments"] = {"large": "x" * 65536}
    with pytest.raises(ValueError, match="retention bound"):
        export_store.save_plan_export(session, snapshot)
    assert export_store.load_plan_exports(session) == []
    snapshot = build_plan_export(active, "aborted")
    snapshot["resume_token"] = "not-authority"
    with pytest.raises(ValueError):
        export_store.save_plan_export(session, snapshot)
