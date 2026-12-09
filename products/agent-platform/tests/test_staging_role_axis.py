"""SPEC-078 Stage 4 (R-3 / FU-076-c / OQ-5): the in-process ``agent_roles_any`` axis.

The canonical bundle (``policy-default.yaml``, byte-unchanged here) already carries
the SPEC-074/076 agent-role axis — ``deny-diagnostician-tools-mutate`` and
``require-approval-executor-tools-mutate`` — but those rules stay **ready-but-inert**
on the deployed path because SPEC-073 R-3 keeps the bound role off every wire field,
so no gateway ``evaluate()`` ever threads a non-``None`` ``agent_role``. Stage 4 makes
the axis **fire in-process** at the executor-staging seam: ``_enforce_staging_role_axis``
reads the bound role from the process-local ``AGENT_ROLE`` contextvar (never a wire
field) and fails closed unless it is the canonical staging role.

These tests prove the four things R-3's acceptance names:

* the axis is **evaluated and enforced** — an ``executor`` may stage the mutating
  proposal; a ``diagnostician``/``orchestrator`` (or an unscoped ``None``) may not,
  failing closed rather than widening;
* the axis is genuinely **wired at the seam** — ``stage_remediation`` calls it inside
  the executor scope before any park, so a denial blocks staging before ``reply_text``;
* the role **never crosses a wire field** — the staging ``reply_text`` carries no
  ``agent_role`` kwarg and ``stage_remediation`` never forwards one (the schema
  byte-freeze + no-``agent_role``-on-wire guards live in ``test_contract_parity.py``);
* the in-process set **cannot drift** from the policy layer — ``_STAGING_AGENT_ROLES``
  is pinned to the canonical bundle's executor rule (and its diagnostician deny rule
  keeps ``diagnostician`` out), so the seam mirrors ``evaluate()`` rather than
  inventing a third, divergent engine.
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

import pytest
import yaml

from agent_service.runtime_kernel import BlockingReply
from agent_service.runtime_settings import RuntimeSettings
from agent_service.services import orchestration
from agent_service.services.agent_role import (
    AgentRole,
    agent_role_scope,
    current_agent_role_value,
)
from agent_service.services.hitl_confirmations import PLAN_REGISTRY, PendingConfirmation
from agent_service.services.orchestration import (
    _STAGING_AGENT_ROLES,
    AgentRoleAxisDenial,
    DiagnosisProfile,
    _enforce_staging_role_axis,
    chain_next_plan_step,
    run_conversational_remediation,
    stage_remediation,
)
from agent_service.services.runbooks import get_profile

# The SPEC-081 R-2 plan-chain harness — the full compose → stage-step-1 →
# re-diagnose → stage-step-2 lifecycle kernel plus the free-form candidates and
# the gateway-discovery stub — lives with the conversational-remediation tests.
# R-5 reuses it verbatim (the established cross-test-import pattern) to drive the
# two-step plan the per-step axis must fire on; nothing here re-implements it.
from test_conversational_remediation import (
    ChainingFakeKernel,
    _CANDIDATES,
    _continue_plan_review,
    _fake_discover,
)

_ROOT = Path(__file__).resolve().parents[3]
_POLICY_BUNDLE = (
    _ROOT / "shared" / "shared-contracts" / "policies" / "policy-default.yaml"
)


def _settings(**kwargs) -> RuntimeSettings:
    return RuntimeSettings(
        api_key="test-key", tool_gateway_url="http://gw:8080", **kwargs
    )


def _run(coro):
    return asyncio.run(coro)


def _remediation_profile(
    name: str = "k8s-pod-degradation",
    shape: str = "restart the degraded pod",
) -> DiagnosisProfile:
    return DiagnosisProfile(
        name=name,
        trigger="operator-invoked",
        read_families=("k8s",),
        steps=(),
        remediation_shape=shape,
    )


class _AxisCall:
    def __init__(self, role, session_id, read_only, kwargs, pending):
        self.role = role
        self.session_id = session_id
        self.read_only = read_only
        self.kwargs = kwargs
        self.pending = pending


class AxisStagingFakeKernel:
    """Mimics the kernel's mutating-call park (runtime_kernel:1874/1899) **and**
    records every kwarg handed to ``reply_text``.

    The park labels the staging role from the bound ``AGENT_ROLE`` (line 1899) and
    never dispatches; the ``**kwargs`` capture lets the wire tests assert no
    ``agent_role`` crosses the seam. ``reply_text`` deliberately takes ``**kwargs``
    (not a fixed signature) so a smuggled ``agent_role=`` would be recorded, not
    swallowed by a TypeError — the test wants to *see* the wire surface.
    """

    def __init__(self, settings):
        self.settings = settings
        self.calls: list[_AxisCall] = []
        self.dispatches: list = []

    async def reply_text(self, **kwargs):
        pending = PendingConfirmation(
            confirm_id=f"cf::{kwargs['session_id']}",
            session_id=kwargs["session_id"],
            user_id=kwargs["user_name"],
            reply_id="r1",
        )
        pending.staged_by_role = current_agent_role_value()
        self.calls.append(
            _AxisCall(
                role=current_agent_role_value(),
                session_id=kwargs["session_id"],
                read_only=kwargs.get("read_only", False),
                kwargs=kwargs,
                pending=pending,
            )
        )
        return BlockingReply(f"parked::{kwargs['session_id']}")

    async def dispatch(self, pending):  # pragma: no cover - staging never calls it
        self.dispatches.append(pending)


# ---------------------------------------------------------------------------
# R-3: the axis is evaluated and enforced — executor may stage, others may not.
# ---------------------------------------------------------------------------
class TestStagingRoleAxisEnforcement:
    def test_executor_passes_the_axis(self):
        # The canonical staging role: an executor may propose the mutating tool.
        with agent_role_scope(AgentRole.EXECUTOR):
            assert _enforce_staging_role_axis() == "executor"

    def test_diagnostician_is_denied_fail_closed(self):
        # A read-only diagnostician can never stage a mutation (R-3 / R-4).
        with agent_role_scope(AgentRole.DIAGNOSTICIAN):
            with pytest.raises(AgentRoleAxisDenial) as exc:
                _enforce_staging_role_axis()
        assert exc.value.role == "diagnostician"

    def test_orchestrator_is_denied_fail_closed(self):
        # The orchestrator delegates and holds no tools, so it may not stage either.
        with agent_role_scope(AgentRole.ORCHESTRATOR):
            with pytest.raises(AgentRoleAxisDenial) as exc:
                _enforce_staging_role_axis()
        assert exc.value.role == "orchestrator"

    def test_unscoped_is_denied_fail_closed(self):
        # The critical default: an unscoped turn (agent_role None — today's single-
        # agent path) is NOT admitted to stage. Fail-closed means the axis never
        # widens to a more permissive posture when no role is bound.
        assert current_agent_role_value() is None
        with pytest.raises(AgentRoleAxisDenial) as exc:
            _enforce_staging_role_axis()
        assert exc.value.role is None

    def test_denial_carries_a_stable_code_not_prose(self):
        # The message is a stable code so tests/telemetry match it without
        # asserting on human prose (mirrors AgentRoleError's contract).
        with pytest.raises(AgentRoleAxisDenial, match="agent_role_axis_denied"):
            _enforce_staging_role_axis()


# ---------------------------------------------------------------------------
# R-3: the axis is genuinely wired at the executor-staging seam.
# ---------------------------------------------------------------------------
class TestAxisWiredAtStagingSeam:
    def test_executor_staging_fires_the_axis_and_parks(self):
        # On the live path stage_remediation binds the executor, so the axis fires
        # and passes: the proposal parks (never dispatches) with the SPEC-073 R-4
        # staged_by_role provenance.
        kernel = AxisStagingFakeKernel(_settings())
        reply = _run(
            stage_remediation(
                kernel,
                profile=_remediation_profile(),
                goal="g",
                diagnosis="pod is crash-looping",
                session_id="ses-60",
                user_name="alice",
                bearer_token="tok",
            )
        )
        content, _structured = reply
        assert content == "parked::ses-60"
        assert len(kernel.calls) == 1
        assert kernel.calls[0].role == "executor"
        assert kernel.calls[0].read_only is False
        assert kernel.calls[0].pending.staged_by_role == "executor"
        assert kernel.dispatches == []
        # The role is process-local and restored once the step unwinds.
        assert current_agent_role_value() is None

    def test_axis_denial_blocks_staging_before_any_park(self, monkeypatch):
        # Prove the seam actually calls the axis before reply_text: if the axis
        # denies, staging propagates the denial and parks nothing (no executor turn
        # is opened, no card is registered, nothing dispatches).
        def _boom() -> str:
            raise AgentRoleAxisDenial("diagnostician")

        monkeypatch.setattr(orchestration, "_enforce_staging_role_axis", _boom)
        kernel = AxisStagingFakeKernel(_settings())
        with pytest.raises(AgentRoleAxisDenial):
            _run(
                stage_remediation(
                    kernel,
                    profile=_remediation_profile(),
                    goal="g",
                    diagnosis="d",
                    session_id="ses-61",
                    user_name="alice",
                    bearer_token="tok",
                )
            )
        assert kernel.calls == []
        assert kernel.dispatches == []

    def test_stage_remediation_source_calls_the_axis(self):
        # Source-level complement to the runtime proof above: the axis call is
        # present in stage_remediation, so it cannot be silently removed without
        # this test failing.
        src = inspect.getsource(stage_remediation)
        assert "_enforce_staging_role_axis()" in src


# ---------------------------------------------------------------------------
# R-3: the bound role never crosses a wire field at the staging seam.
# ---------------------------------------------------------------------------
class TestRoleNeverCrossesTheWire:
    def test_staging_reply_text_carries_no_agent_role_kwarg(self):
        # The park turn forwards the delegated token + the prompt, never the role:
        # the axis reads the role from the process-local contextvar, so it is not a
        # reply_text argument and cannot leak onto the gateway wire.
        kernel = AxisStagingFakeKernel(_settings())
        _run(
            stage_remediation(
                kernel,
                profile=_remediation_profile(),
                goal="g",
                diagnosis="d",
                session_id="ses-62",
                user_name="alice",
                bearer_token="the-one-token",
            )
        )
        kwargs = kernel.calls[0].kwargs
        assert "agent_role" not in kwargs
        # Sanity: the seam did forward the token + read_only=False (belt-and-braces
        # that we inspected the real staging call, not an empty capture).
        assert kwargs["bearer_token"] == "the-one-token"
        assert kwargs["read_only"] is False

    def test_stage_remediation_source_never_forwards_a_role(self):
        # No ``agent_role=`` anywhere in the staging step: the role is bound via
        # agent_role_scope (process-local) and read via the contextvar, never
        # passed as a wire-facing argument (SPEC-073 R-3; the multi-agent wire
        # frame is phase 6).
        src = inspect.getsource(stage_remediation)
        assert "agent_role=" not in src


# ---------------------------------------------------------------------------
# R-3: the in-process staging set is pinned to the canonical bundle (no drift).
# ---------------------------------------------------------------------------
class TestStagingRolesPinnedToCanonicalBundle:
    @staticmethod
    def _rules_by_id() -> dict[str, dict]:
        doc = yaml.safe_load(_POLICY_BUNDLE.read_text())
        return {rule["id"]: rule for rule in doc["rules"]}

    def test_staging_roles_equal_the_bundle_executor_rule(self):
        # The in-process axis mirrors the canonical executor rule's agent_roles_any
        # exactly, so the seam cannot drift from the policy layer it complements.
        rules = self._rules_by_id()
        executor_rule = rules["require-approval-executor-tools-mutate"]
        bundle_roles = frozenset(executor_rule["match"]["agent_roles_any"])
        assert _STAGING_AGENT_ROLES == bundle_roles

    def test_staging_roles_are_exactly_the_closed_executor_value(self):
        # And that set is exactly the closed-vocabulary executor value — one role,
        # the AgentRole enum member, so the axis admits no synthetic/unknown role.
        assert _STAGING_AGENT_ROLES == frozenset({AgentRole.EXECUTOR.value})
        assert _STAGING_AGENT_ROLES == frozenset({"executor"})

    def test_diagnostician_deny_rule_keeps_diagnostician_out_of_staging(self):
        # The complementary deny rule pins diagnostician as the denied role; the
        # in-process set must exclude it, proving the seam enforces the same
        # executor-allowed / diagnostician-denied split the bundle declares.
        rules = self._rules_by_id()
        deny_rule = rules["deny-diagnostician-tools-mutate"]
        assert frozenset(deny_rule["match"]["agent_roles_any"]) == frozenset(
            {"diagnostician"}
        )
        assert "diagnostician" not in _STAGING_AGENT_ROLES
        # Every closed role the bundle denies or leaves inert is out; only the
        # executor staging role is in.
        for role in AgentRole:
            if role is AgentRole.EXECUTOR:
                assert role.value in _STAGING_AGENT_ROLES
            else:
                assert role.value not in _STAGING_AGENT_ROLES


# ---------------------------------------------------------------------------
# SPEC-081 R-5: the SAME in-process axis fires PER STEP on the multi-step plan
# path. A plan never inherits a prior step's authorization — the role-axis
# evaluation count equals the staged-step count, each step stages its OWN tool
# name, the role stays off the wire on every step, and a step-2 denial fails
# closed at step-2 staging with step 1 unaffected. The mechanism is reused
# verbatim (no new mutation-path code): both the step-1 composition seam
# (``run_conversational_remediation``) and the step-k+1 chain seam
# (``chain_next_plan_step``) stage through ``stage_remediation``, which binds
# EXECUTOR and calls ``_enforce_staging_role_axis()`` before any park.
# ---------------------------------------------------------------------------
class TestPerStepRoleAxisOnPlanPath:
    @pytest.fixture(autouse=True)
    def _isolate_plan_registry(self, monkeypatch):
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_composition_tools", _fake_discover
        )
        yield
        PLAN_REGISTRY._by_session.clear()

    def _counting_axis(self, monkeypatch):
        """Wrap the real axis with a counter that PRESERVES its enforcement (it
        still fails closed for a non-executor), so the count reflects genuine
        per-step evaluations rather than a stub that always passes."""
        real = orchestration._enforce_staging_role_axis
        seen: list = []

        def _counting():
            role = real()
            seen.append(role)
            return role

        monkeypatch.setattr(
            orchestration, "_enforce_staging_role_axis", _counting
        )
        return seen

    def _plan_kernel(self):
        return ChainingFakeKernel(
            _settings(remediation_plan_freeform_enabled=True),
            plan_steps=_CANDIDATES,
            postcondition_met=True,
        )

    def _drive_two_step_plan(self, monkeypatch, kernel, session):
        """Compose + stage step 1 (the real conversational seam), then chain +
        stage step 2 (the real confirm-resume seam) — both via the delivered
        entry points, so the axis fires exactly where production fires it."""
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        result = _run(
            run_conversational_remediation(
                kernel,
                profile=get_profile("k8s-pod-degradation"),
                goal="pod is crash-looping",
                session_id=session,
                user_name="alice",
                bearer_token="tok",
            )
        )
        assert kernel.staging_calls == []
        result = _continue_plan_review(kernel, session)
        step1_confirm_id = PLAN_REGISTRY.get(session).parked_confirm_id
        outcome = _run(
            chain_next_plan_step(
                kernel, session_id=session, user_name="alice",
                bearer_token="tok", model_id=None,
                executed_confirm_id=step1_confirm_id, decision="approve",
            )
        )
        return result, outcome

    def test_axis_evaluation_count_equals_staged_step_count(self, monkeypatch):
        # R-5 headline acceptance: a two-step plan fires the in-process axis
        # exactly TWICE — once per staged step — never once for the whole plan
        # (the rejected alternative that would let step k inherit step 1's
        # authorization). The count equals the staged-step count.
        seen = self._counting_axis(monkeypatch)
        kernel = self._plan_kernel()
        _result, outcome = self._drive_two_step_plan(
            monkeypatch, kernel, "ses-r5-count"
        )
        assert outcome.kind == "staged"
        # Two distinct parks (step 1 + step 2), nothing ever dispatched.
        assert len(kernel.staging_calls) == 2
        assert kernel.dispatches == []
        assert seen == ["executor", "executor"]
        assert len(seen) == len(kernel.staging_calls) == 2

    def test_each_step_stages_its_own_tool_name_never_inherits(self, monkeypatch):
        # The unchanged gateway remediate:stage evaluation rides each step's OWN
        # tool name: step 1 proposes k8s.restart_deploy and step 2 proposes
        # k8s.delete_pod, so the gateway re-evaluates per step on the step's own
        # tool and a plan never inherits a prior step's authorization.
        self._counting_axis(monkeypatch)
        kernel = self._plan_kernel()
        self._drive_two_step_plan(monkeypatch, kernel, "ses-r5-tools")
        step1, step2 = kernel.staging_calls
        assert "k8s.restart_deploy" in step1.message
        assert "k8s.delete_pod" not in step1.message
        assert "k8s.delete_pod" in step2.message
        assert "k8s.restart_deploy" not in step2.message
        # Each park carries its own Step-i-of-N context (R-4), never a shared one.
        assert step1.plan_step.step_index == 1
        assert step2.plan_step.step_index == 2

    def test_role_never_crosses_the_wire_on_any_step(self, monkeypatch):
        # SPEC-073 R-3, per step: the role is bound in-process at each seam and
        # restored once the plan unwinds — it is never a reply_text argument. The
        # kernel's reply_text has a FIXED signature with no ``agent_role`` param,
        # so a smuggled role kwarg would raise TypeError and fail this test; the
        # source-level no-``agent_role=`` guard lives above (single seam, both
        # steps route through it).
        self._counting_axis(monkeypatch)
        kernel = self._plan_kernel()
        self._drive_two_step_plan(monkeypatch, kernel, "ses-r5-wire")
        assert [c.role for c in kernel.staging_calls] == ["executor", "executor"]
        # The staged_by_role provenance rides the park, and the process-local
        # contextvar is restored to None once the two-step plan unwinds.
        assert all(
            c.pending.staged_by_role == "executor" for c in kernel.staging_calls
        )
        assert current_agent_role_value() is None

    def test_step_two_axis_denial_fails_closed_step_one_unaffected(self, monkeypatch):
        # R-5 scenario acceptance: a plan whose step 2 names a tool the bound role
        # may not stage fails closed AT STEP-2 STAGING — mirroring the single-step
        # posture in TestAxisWiredAtStagingSeam above (the axis denial propagates,
        # parking nothing) rather than being swallowed. Step 1's park stands, step
        # 2 stages nothing, nothing dispatches, and the plan never advances.
        real = orchestration._enforce_staging_role_axis
        calls = {"n": 0}

        def _deny_second():
            calls["n"] += 1
            if calls["n"] >= 2:
                # Simulate step 2's own tool falling outside the bound role's
                # staging authority: the per-step gate denies independently, never
                # inheriting step 1's pass.
                raise AgentRoleAxisDenial("executor")
            return real()

        monkeypatch.setattr(
            orchestration, "_enforce_staging_role_axis", _deny_second
        )
        monkeypatch.setattr(
            "agent_service.tools.gateway_tools.discover_tools", _fake_discover
        )
        kernel = self._plan_kernel()
        # Step 1 stages fine (the axis passes the first time).
        _run(
            run_conversational_remediation(
                kernel,
                profile=get_profile("k8s-pod-degradation"),
                goal="pod is crash-looping",
                session_id="ses-r5-deny",
                user_name="alice",
                bearer_token="tok",
            )
        )
        assert calls["n"] == 0
        _continue_plan_review(kernel, "ses-r5-deny")
        assert len(kernel.staging_calls) == 1
        step1_confirm_id = PLAN_REGISTRY.get("ses-r5-deny").parked_confirm_id
        # Step 2's staging denies: the chain propagates the fail-closed denial.
        with pytest.raises(AgentRoleAxisDenial):
            _run(
                chain_next_plan_step(
                    kernel, session_id="ses-r5-deny", user_name="alice",
                    bearer_token="tok", model_id=None,
                    executed_confirm_id=step1_confirm_id, decision="approve",
                )
            )
        # Step 1 unaffected: still exactly one park, nothing dispatched, and the
        # plan never advanced to a step-2 park slot.
        assert len(kernel.staging_calls) == 1
        assert kernel.dispatches == []
        assert PLAN_REGISTRY.get("ses-r5-deny") is None

    def test_both_plan_staging_seams_route_through_stage_remediation(self):
        # Structural complement to the runtime count: BOTH the step-1 composition
        # seam and the step-k+1 chain seam stage through ``stage_remediation``
        # (the single axis-firing seam), so the per-step axis cannot be bypassed
        # on either seam without this test failing — and ``stage_remediation``
        # itself still calls the axis.
        assert "_stage_composed_plan(" in inspect.getsource(run_conversational_remediation)
        assert "_stage_composed_plan(" in inspect.getsource(orchestration.stage_reviewed_plan)
        assert "stage_remediation(" in inspect.getsource(orchestration._stage_composed_plan)
        assert "_chain_next_plan_step(" in inspect.getsource(chain_next_plan_step)
        assert "stage_remediation(" in inspect.getsource(orchestration._chain_next_plan_step)
        assert "_enforce_staging_role_axis()" in inspect.getsource(stage_remediation)
