"""Process-local multi-step remediation-plan step context (SPEC-081 R-4).

The plan-step correlation a parked confirmation card carries — ``plan_id``,
``step_index``, ``step_count`` and ``plan_summary`` — is captured at park time
from a **process-local** contextvar, the same provenance pattern SPEC-073 R-4
uses for ``staged_by_role``. The executor staging turn that parks a plan step
enters :func:`plan_step_scope`; ``ConfirmationCoordinator._build_confirmation_frame``
reads :func:`current_plan_step` so the live ``agent-stream-event`` v15 frame and
the durable ``agent-session`` card carry the identical ``Step i of N — <summary>``
context (the SPEC-054 ``message``-field lesson: a value both surfaces render must
be captured once, at park time, not re-derived downstream).

The context grants **no authority**: the park builder cross-checks its correlation
against the server-owned active plan to reject unscheduled or widened proposals
(R-3). It is never part of ``args_digest``, never on the signed execution envelope,
and — like the bound agent-role — never a wire request field (SPEC-073 R-3). It is unset
(``None``) on the unscoped single-agent path and on a single-proposal
remediation, so those parks stay byte-identical to v0.62.x.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class PlanStepContext:
    """The ``Step i of N — <summary>`` correlation for one parked plan step.

    ``step_index`` is the 1-based ordinal (the ``i``), ``step_count`` the plan's
    total steps (the ``N``, restated per stage when an over-cap plan is split,
    R-9), and ``plan_summary`` the one-line human arc rendered beside the
    ordinal (R-8). Immutable: a parked or approved step is never edited in place
    (the SPEC-037/038/063 single-use claim fences stay immutable); a divergence
    produces a NEW plan id under a fresh context (R-2).
    """

    plan_id: str
    step_index: int
    step_count: int
    plan_summary: str
    stage: int = 1
    confirm_id: str | None = None


# The process-local slot the staging turn sets and the park reads. Default
# ``None`` keeps the unscoped single-agent path byte-identical (no plan context,
# no plan fields on the frame or the durable record).
PLAN_STEP: ContextVar[PlanStepContext | None] = ContextVar(
    "agent_remediation_plan_step", default=None
)


@contextmanager
def plan_step_scope(
    context: PlanStepContext | None,
) -> Iterator[PlanStepContext | None]:
    """Bind the plan-step context for the duration of one staging turn.

    Mirrors ``agent_role_scope``: touches only ``PLAN_STEP`` and restores the
    prior value on exit, so the correlation stays process-local and never leaks
    across turns or into a wire field.
    """
    token = PLAN_STEP.set(context)
    try:
        yield context
    finally:
        PLAN_STEP.reset(token)


def current_plan_step() -> PlanStepContext | None:
    """The plan-step context bound for the current turn, or ``None``.

    ``None`` on the unscoped single-agent path and on a single-proposal
    remediation, so a park with no plan context emits no plan fields and renders
    exactly as v0.62.x.
    """
    return PLAN_STEP.get()


def plan_audit_details() -> dict:
    """Correlation only, captured before delivery leaves the current context."""
    context = current_plan_step()
    if context is None:
        return {}
    details = {"plan_id": context.plan_id, "step_index": context.step_index,
               "step_count": context.step_count, "stage": context.stage}
    if context.confirm_id is not None:
        details["confirm_id"] = context.confirm_id
    return details
