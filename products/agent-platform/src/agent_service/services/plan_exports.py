"""Bounded, redacted plan history for export only (SPEC-081 R-10).

These records cannot restore a cursor or authorize execution. Terminal snapshots
share their owning session's lifetime; only the newest ten are retained. A draft
is still ephemeral. Oversized snapshots fail closed rather than silently losing
steps. Missing execution evidence is never promoted to success by an approval.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_PLAN_EXPORTS = 10
MAX_PLAN_EXPORT_BYTES = 65536
PlanOutcome = Literal[
    "completed", "aborted", "denied", "expired", "diverged", "failed",
    "superseded", "stage_completed",
]
ExecutionOutcome = Literal["not_executed", "unknown", "completed"]
PostconditionOutcome = Literal["not_checked", "confirmed", "not_confirmed"]


class RemediationTemplateStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tool_name: str = Field(min_length=1, max_length=256)
    arguments: dict[str, Any]
    intent: str = Field(min_length=1, max_length=2000)
    expected_postcondition: str = Field(min_length=1, max_length=2000)


class RemediationTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile: str = Field(min_length=1, max_length=256)
    steps: list[RemediationTemplateStep] = Field(min_length=1, max_length=200)


class PlanExportStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_index: int = Field(ge=1)
    in_stage: bool
    tool_name: str | None = Field(default=None, max_length=256)
    arguments: dict[str, Any] = Field(default_factory=dict)
    intent: str = Field(max_length=2000)
    expected_postcondition: str = Field(max_length=2000)
    execution: ExecutionOutcome = "not_executed"
    postcondition: PostconditionOutcome = "not_checked"


class PlanExport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    plan_id: str = Field(min_length=1, max_length=128)
    profile: str = Field(max_length=256)
    summary: str = Field(max_length=2000)
    stage: int = Field(ge=1)
    outcome: PlanOutcome
    recorded_at: datetime
    steps: list[PlanExportStep] = Field(min_length=1)


def validate_plan_export(value: dict) -> dict:
    """Closed historical shape and byte bound, also enforced at store ingress."""
    export = PlanExport.model_validate(value).model_dump(mode="json")
    encoded = json.dumps(export, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_PLAN_EXPORT_BYTES:
        raise ValueError("plan export exceeds retention bound")
    return export


def build_plan_skill_draft(snapshot: dict) -> tuple[str, str]:
    """Deterministic, ephemeral knowledge draft; never executable-flow authority."""
    import yaml
    from agent_service.services.skill_draft import slug_from_title

    plan = PlanExport.model_validate(validate_plan_export(snapshot))
    title = (plan.summary.strip() or "Remediation plan")[:200]
    frontmatter: dict = {
        "title": title,
        "description": f"Reviewed remediation proposals for {plan.profile}. Each step needs fresh checks and approval."[:500],
        "kind": "knowledge",
        "tags": ["remediation-plan", plan.profile[:64]],
    }
    if all(step.tool_name for step in plan.steps):
        frontmatter["remediation_plan"] = {
            "profile": plan.profile,
            "steps": [{
                "tool_name": step.tool_name, "arguments": step.arguments,
                "intent": step.intent, "expected_postcondition": step.expected_postcondition,
            } for step in plan.steps],
        }
    lines = [
        f"# {title}", "",
        "Proposal-only template. Publication grants no execution authority. Fresh diagnosis, "
        "advisory review, and independent approval are required for every step.", "",
        "Replace masked values (*** or [REDACTED]) before reuse. Unexecuted steps are proposals, "
        "not successful remediations. Execution completion does not prove a business postcondition.",
        "", f"Historical plan: {plan.plan_id}; stage: {plan.stage}; outcome: {plan.outcome}.", "",
    ]
    for step in plan.steps:
        lines.extend([
            f"## Step {step.step_index}: {step.intent}",
            f"Tool: {step.tool_name or 'not recorded'}", "",
            "Arguments:", "```json", json.dumps(step.arguments, ensure_ascii=False, indent=2), "```",
            f"Expected postcondition: {step.expected_postcondition}",
            f"Execution: {step.execution}; postcondition: {step.postcondition}; "
            f"scope: {'reviewed stage' if step.in_stage else 'unstaged remainder'}.", "",
        ])
    body = "\n".join(lines)
    if len(body.encode("utf-8")) > 65536:
        raise ValueError("plan draft exceeds body bound")
    markdown = "---\n" + yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True) + "---\n\n" + body
    return markdown, slug_from_title(title)


def merge_plan_exports(existing: list[dict], snapshot: dict) -> list[dict]:
    safe = validate_plan_export(snapshot)
    # A later terminal disposition may replace the same diverged plan, never
    # duplicate it or merge outcomes from a different plan/stage.
    return ([row for row in existing if row.get("plan_id") != safe["plan_id"]]
            + [safe])[-MAX_PLAN_EXPORTS:]


def build_plan_export(active: Any, outcome: PlanOutcome) -> dict:
    """Project an immutable proposal plus separately observed outcomes.

    Off-allow-list argument values are withheld exactly as on confirmation
    cards. Their string leaves are also removed from prose, including short
    literals. Masked arguments are holes for human editing, never replay input.
    """
    from agent_service.services.prose_redaction import credential_literals, redact_user_text
    from agent_service.services.secret_params import MASK, redact_parameters, should_mask

    plan = active.export_plan
    literals: set[str] = set(credential_literals(active.goal))

    def collect(value: Any) -> None:
        if isinstance(value, str) and value:
            literals.add(value)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                collect(item)

    for step in (*plan.steps, *plan.remainder):
        for key, value in (step.arguments or {}).items():
            if (should_mask(step.tool_name or "", str(key))
                    or isinstance(value, (dict, list, tuple))):
                collect(value)
    ordered_literals = sorted(literals, key=lambda item: (-len(item), item))

    def text(value: str) -> str:
        for literal in ordered_literals:
            value = value.replace(literal, MASK)
        return redact_user_text(value)

    def scrub(value: Any) -> Any:
        if isinstance(value, str):
            return text(value)
        if isinstance(value, dict):
            # An allow-listed scalar field must not smuggle a secret subtree.
            return {text(str(key)): MASK if isinstance(item, (dict, list, tuple))
                    else scrub(item) for key, item in value.items()}
        return value

    steps = []
    for index, step in enumerate((*plan.steps, *plan.remainder), 1):
        in_stage = index <= plan.step_count
        observed = active.step_outcomes.get(index, {}) if in_stage else {}
        steps.append({
            "step_index": index, "in_stage": in_stage,
            "tool_name": step.tool_name,
            "arguments": scrub(redact_parameters(step.tool_name or "", step.arguments or {})),
            "intent": text(step.intent)[:2000],
            "expected_postcondition": text(step.expected_postcondition)[:2000],
            "execution": observed.get("execution", "not_executed"),
            "postcondition": observed.get("postcondition", "not_checked"),
        })
    return validate_plan_export({
        "plan_id": plan.plan_id, "profile": active.profile.name,
        "summary": text(plan.summary)[:2000], "stage": plan.stage,
        "outcome": outcome, "recorded_at": datetime.now(UTC).isoformat(),
        "steps": steps,
    })
