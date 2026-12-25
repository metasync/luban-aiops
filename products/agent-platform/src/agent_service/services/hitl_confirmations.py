"""Pending kernel confirmations for HITL bridging (SPEC-020 R-2).

When the AgentScope kernel parks a reply on an ``ASK`` permission decision
(``RequireUserConfirmEvent``), the runtime registers the parked tool calls
here and surfaces a ``confirmation_request`` frame on the SSE stream. The
confirm endpoint later resolves the entry and resumes the parked reply.

The registry is deliberately in-memory and per-process: a parked
confirmation never survives a restart — after an agent rebuild the entry is
simply gone and any confirm attempt fails closed (404/410), never
auto-running a parked tool call.
"""

from __future__ import annotations

import json
import logging
from copy import deepcopy
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_service.schemas.api import SessionRecord
from agent_service.services.plan_exports import PlanOutcome
from agent_service.services.delegated_identity import VerifiedHuman
from agent_service.services.secret_params import (
    MASK,
    is_secret_param,
    redact_parameters,
    redact_secret_query,
    should_mask,
)


class ConfirmationNotFound(LookupError):
    """No pending confirmation matches the session/confirm_id pair."""


class ConfirmationExpired(LookupError):
    """The pending confirmation exceeded its time-to-live."""


# Policy action a parked call maps to, derived from its risk tier snapshot
# (SPEC-030 R-3): the platform-gateway confirm bridge evaluates this action
# against the policy bundle. Tools without a gateway risk tier carry no
# action and stay on the implicit no-rule path.
RISK_LEVEL_ACTIONS = {
    "read": "tools:invoke",
    "write": "tools:mutate",
    "admin": "tools:mutate",
}


@dataclass
class PendingConfirmation:
    confirm_id: str
    session_id: str
    user_id: str
    reply_id: str
    # SPEC-080 R-1: the park discriminator on the SHARED one-per-session slot.
    # ``"confirmation"`` (default) is the mutating HITL approval park
    # (SPEC-020/030/031); ``"clarification"`` is the read-only agent-initiated
    # question park. Both occupy the same slot, so a session holds one or the
    # other, never both — mutual exclusion is structural, not guarded. The
    # resume path branches on it. Defaults to ``"confirmation"`` so every
    # existing caller and the deployed path stay byte-identical.
    park_kind: str = "confirmation"
    # SPEC-080 R-1/R-6: the projected clarification questions carried by a
    # ``"clarification"`` park (the platform-owned ``AskUserParams`` projection,
    # minus the deferred ``preview``). Empty for a confirmation park, which
    # carries ``tool_calls`` instead. The wire projects ``confirm_id`` as the
    # ``clarification_id`` correlator, so no separate id field is needed.
    questions: list = field(default_factory=list)
    # Kernel ToolCallBlock instances, held opaquely until resume feeds them
    # back into ``reply_stream`` — no agentscope types leak past this module.
    tool_calls: list = field(default_factory=list)
    # Sanitized tool name -> risk tier snapshot taken at park time (SPEC-021
    # R-3); entries exist only for gateway tools with a known risk level and
    # ride the confirmation_request/confirmation_result frames so the portal
    # can flag mutating batches.
    risk_levels: dict = field(default_factory=dict)
    # Sanitized tool name -> dotted gateway canonical name, captured at park
    # time from the toolkit. Parked tool calls carry the model-visible
    # sanitized name (dots become underscores), but the signed execution
    # envelope and the worker's gateway invocation need the canonical name
    # the registry knows — without this map an approved mutating call fails
    # closed with TOOL_NOT_FOUND at the gateway.
    gateway_names: dict = field(default_factory=dict)
    # Browser element map from the last web.snapshot (SPEC-050 follow-up):
    # maps ref numbers to human-readable element descriptions so confirmation
    # cards show what element will be clicked/typed into, not just the raw ref.
    browser_element_map: dict[int, str] = field(default_factory=dict)
    # Flow-semantic card headline (SPEC-051 R-6): the bound browser flow's
    # summary (skill_id, origin, title, description, flow_intent, risk_class —
    # flow_intent added by SPEC-053 R-2, display-only) captured from the
    # kernel's session-scoped FlowContext at park time. Empty when no flow
    # is bound (a per-action confirmation), so the card falls back to today's
    # tool-level rendering. Also the source of the approved flow identity that
    # ``resume_confirmation`` scopes the FlowApproval to (R-1).
    browser_flow: dict = field(default_factory=dict)
    # SPEC-054 R-1: the card's declared kind, computed once at park time from
    # the parked batch — ``"flow"`` when the batch carries a browser write and
    # a flow is bound (so ``browser_flow``/``flow_summary`` is non-empty),
    # ``"action"`` otherwise. Set by the kernel, never re-derived downstream,
    # so ``flow_summary`` is present iff ``approval_kind == "flow"`` and the
    # headline-leak defect class is structurally impossible. ``None`` only for
    # a low-level registry park that predates the discriminator.
    approval_kind: str | None = None
    email_recipient_allowlist: tuple[str, ...] = ()
    # SPEC-063 R-4: the durable execution run this parked batch belongs to,
    # captured at park time so the resumed/approved batch signs and registers
    # under the SAME root run rather than minting a replacement. A resume with
    # admission enabled and no ``run_id`` fails closed. ``None`` on the legacy
    # (admission-disabled) path. Ephemeral like the requester token: the durable
    # run identity lives in the ledger's ``execution_runs`` row keyed by session.
    run_id: str | None = None
    requester_delegated_token: str | None = field(default=None, repr=False)
    requester_identity: VerifiedHuman | None = field(default=None, repr=False)
    # SPEC-073 R-4: the plain agent-role string (``diagnostician`` /
    # ``orchestrator`` / ``executor``) that staged this parked mutation, captured
    # from the process-local ``AGENT_ROLE`` contextvar at park time. Kernel-internal
    # authority-provenance label only (the ADR-0010 "provenance rides the fact"
    # pattern): it is NEVER persisted to the durable card record below, NEVER
    # added to ``execution-request.schema.json``, and NEVER a wire field in phase 2
    # — the audit/contract projection of role provenance is phase 4/6. ``None`` on
    # the unscoped single-agent path (today's only caller), so the deployed park is
    # byte-identical. A mutating tool is only reachable from an ``executor``
    # toolkit (R-2), so a non-``None`` value is always ``"executor"`` in practice.
    staged_by_role: str | None = field(default=None, repr=False)
    # SPEC-081 R-4: the multi-step remediation-plan correlation for a parked
    # plan step, captured at park time from the process-local PLAN_STEP
    # contextvar (the ``staged_by_role`` provenance pattern). Rides BOTH the
    # live ``agent-stream-event`` v15 frame and the durable ``agent-session``
    # card so the operator card and the approver inbox render the identical
    # ``Step i of N — <summary>`` line. Display/correlation-only: never a
    # security input, never part of ``args_digest``, never on the signed
    # execution envelope, and never a wire request field. All ``None`` on the
    # unscoped single-agent path and on a single-proposal remediation, so those
    # parks stay byte-identical to v0.62.x.
    plan_id: str | None = None
    step_index: int | None = None
    step_count: int | None = None
    plan_summary: str | None = None
    plan_stage: int = 1  # Audit-only; never part of an execution request.
    # SPEC-062 R-3 reveal-on-commit: portal_copy secret deliveries generated in
    # the turn that parked this card, held opaquely as ``{delivery_id, channel,
    # expires_at}`` dicts (never the plaintext) so they ride the park across
    # resume and are released as ``secret_delivery`` frames only when the
    # approved gated mutation commits. Ephemeral like ``requester_delegated_token``:
    # never persisted to the durable card record, so a mid-approval restart drops
    # it and the delivery simply expires unreleased (fail-safe — no leak, no
    # orphaned Copy button).
    pending_deliveries: tuple[dict, ...] = field(default=(), repr=False)
    created_at: float = field(default_factory=time.monotonic)
    resolved: bool = False
    # Single-flight guard set by ``claim`` before a decision streams back:
    # a claimed entry is invisible to further confirms but keeps the
    # session parked (409) until ``resolve`` runs.
    claimed: bool = False

    def is_expired(self, timeout: float) -> bool:
        return timeout > 0 and (time.monotonic() - self.created_at) > timeout

    def pending_calls_payload(self) -> list[dict]:
        """Serialize the parked calls for the confirmation_request frame."""
        # Browser interaction tools that reference snapshot elements.
        browser_ref_tools = {
            "web.click", "web.type", "web.select",
            "web.press_key", "web.upload_file",
        }
        payload = []
        for tool_call in self.tool_calls:
            sanitized = str(getattr(tool_call, "name", "") or "")
            # Emit the gateway canonical name so confirmation cards, durable
            # records, audit events, and the signed execution envelope all
            # agree on the name the registry resolves.
            tool_name = self.gateway_names.get(sanitized, sanitized)
            parameters = _parse_parameters(tool_call)
            entry = {
                "call_id": str(getattr(tool_call, "id", "") or ""),
                "tool_name": tool_name,
                "parameters": parameters,
            }
            # SPEC-050 follow-up: add a display hint for browser tools that
            # reference snapshot elements. This is separate from parameters
            # so the args_digest for signing/verification stays unchanged.
            display_hint = None
            if tool_name in browser_ref_tools and self.browser_element_map:
                ref = parameters.get("ref")
                if isinstance(ref, int) and ref in self.browser_element_map:
                    display_hint = self.browser_element_map[ref]
                    entry["display_hint"] = display_hint
            # SPEC-054 R-3: an ``action`` card surfaces the decision-relevant
            # parameters as a secret-masked change request. Assembled as a
            # SIBLING of ``parameters`` (never inside it), so
            # ``canonical_digest(parameters)`` — the signed args_digest — is
            # byte-identical with and without the projection. A ``flow`` card
            # renders the flow headline instead (R-1), so the projection is
            # gated on the action kind and a legacy/None kind carries none.
            if self.approval_kind == "action" or tool_name == "secrets.deliver":
                entry["change_request"] = build_change_request(
                    tool_name, parameters, display_hint,
                    email_allowlist=self.email_recipient_allowlist,
                )
            risk_level = self.risk_levels.get(sanitized)
            if risk_level:
                entry["risk_level"] = risk_level
                action = RISK_LEVEL_ACTIONS.get(risk_level)
                if action:
                    entry["action"] = action
            payload.append(entry)
        return payload

    def requires_recipient_acknowledgment(self) -> bool:
        return any(
            call["tool_name"] == "secrets.deliver"
            and _cr_secrets_deliver(call["parameters"], None, self.email_recipient_allowlist).get("requires_acknowledgment")
            for call in self.pending_calls_payload()
        )

    def highest_action(self) -> str | None:
        """The strictest policy action in the parked batch (SPEC-030 R-3).

        SPEC-087 R-3: the aggregation is scoped to the batch's own calls —
        the same per-call ``risk_levels`` lookup ``pending_calls_payload``
        performs — so a read-only park in a write-bearing toolkit bridges
        to ``tools:invoke``, not the toolkit's strictest tier.

        ``tools:mutate`` wins over ``tools:invoke``; ``None`` means no call
        carries a gateway risk tier (task tools), which the confirm bridge
        treats as the implicit no-rule path.
        """
        actions = set()
        for tool_call in self.tool_calls:
            sanitized = str(getattr(tool_call, "name", "") or "")
            risk_level = self.risk_levels.get(sanitized)
            action = RISK_LEVEL_ACTIONS.get(risk_level) if risk_level else None
            if action:
                actions.add(action)
        if "tools:mutate" in actions:
            return "tools:mutate"
        if "tools:invoke" in actions:
            return "tools:invoke"
        return None

    def tool_names(self) -> list[str]:
        return [
            str(getattr(tool_call, "name", "") or "")
            for tool_call in self.tool_calls
        ]

    def flow_summary(self) -> dict | None:
        """The card-level flow headline payload (SPEC-051 R-6), or ``None``.

        Present only when a browser flow is bound to this confirmation, so the
        portal renders the workflow headline above the per-call tool detail and
        falls back to tool-level rendering otherwise. Carries the approved flow
        identity (``skill_id``/``origin``) that ``resume_confirmation`` scopes
        the flow authority to (R-1).
        """
        return dict(self.browser_flow) if self.browser_flow else None


def _parse_parameters(tool_call) -> dict:
    """Parse a tool call's raw JSON input into a parameters dict."""
    raw = getattr(tool_call, "input", "") or ""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


# --- SPEC-054 R-3: the change-request projection ---------------------------
#
# A display-only projection of one parked call's decision-relevant parameters,
# shaped for agent-stream-event.schema.json v11 as
# ``{"summary": str, "fields"?: [{"label", "value", "masked"?}]}`` and
# assembled as a SIBLING of ``parameters`` on the payload entry, so the signed
# ``args_digest`` (``canonical_digest(parameters)``) never sees it. Curated
# formatters write an effect sentence for the demo-critical mutating tools;
# every other tool falls through to a generic label->value projection, so no
# action card regresses for want of a formatter and no formatter blocks the
# requirement. Secret-bearing values mask to ``***`` with the key preserved
# (``secret_params``); ``web.fill_credential`` shows ``credential_set`` +
# ``field`` and NEVER a value (the structural fix is R-2's reference-only
# credential entry).


def _display_value(value: object) -> str:
    """Render a parameter value as a display string (never for signing)."""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def _cr_field(label: str, value: object, *, masked: bool = False) -> dict:
    """One label/value row; a masked row keeps the label, hides the value."""
    return {
        "label": label,
        "value": MASK if masked else _display_value(value),
        "masked": masked,
    }


def _generic_fields(tool_name: str, parameters: dict) -> list[dict]:
    """Label->value rows for every parameter, masked by default (R-3)."""
    return [
        _cr_field(str(key), value, masked=should_mask(tool_name, str(key)))
        for key, value in parameters.items()
    ]


def _element_label(parameters: dict, display_hint: str | None) -> str:
    """Human element description when known, else the raw snapshot ref."""
    if display_hint:
        return display_hint
    ref = parameters.get("ref")
    return f"ref {ref}" if ref is not None else "the target element"


def _cr_k8s_delete_pod(parameters: dict, display_hint: str | None) -> dict:
    name = _display_value(parameters.get("name", ""))
    namespace = _display_value(parameters.get("namespace") or "default")
    return {"summary": f'Delete pod "{name}" in namespace "{namespace}"'}


def _cr_web_click(parameters: dict, display_hint: str | None) -> dict:
    return {"summary": f'Click "{_element_label(parameters, display_hint)}"'}


def _cr_web_type(parameters: dict, display_hint: str | None) -> dict:
    # ``text`` sits on the per-tool opaque-value list: masked wholesale, since
    # a secret typed into a field is invisible to name-based masking (R-3).
    return {
        "summary": f'Type into "{_element_label(parameters, display_hint)}"',
        "fields": [_cr_field("text", parameters.get("text", ""), masked=True)],
    }


def _cr_web_select(parameters: dict, display_hint: str | None) -> dict:
    value = _display_value(parameters.get("value", ""))
    return {
        "summary": (
            f'Select "{value}" in "{_element_label(parameters, display_hint)}"'
        ),
    }


def _cr_web_press_key(parameters: dict, display_hint: str | None) -> dict:
    key = _display_value(parameters.get("key", ""))
    summary = f'Press key "{key}"'
    # ``ref`` is optional for press_key (it only focuses before pressing), so the
    # element is named when the call targets one and the sentence stays bare when
    # it does not — ``_element_label``'s "the target element" fallback would add
    # noise rather than information. Enter is a submitting key, so *where* it
    # lands is the decision-relevant half of the card; every other ref-taking
    # formatter projects it and the display_hint is already computed here, since
    # ``web.press_key`` is in ``browser_ref_tools``.
    if parameters.get("ref") is not None:
        summary += f' in "{_element_label(parameters, display_hint)}"'
    return {"summary": summary}


def _cr_web_upload_file(parameters: dict, display_hint: str | None) -> dict:
    filename = _display_value(parameters.get("filename", ""))
    return {
        "summary": (
            f'Upload file "{filename}" to '
            f'"{_element_label(parameters, display_hint)}"'
        ),
    }


def _cr_web_evaluate(parameters: dict, display_hint: str | None) -> dict:
    # Arbitrary JS can read masked secrets; never project the expression.
    return {
        "summary": "Evaluate a JavaScript expression on the page",
        "fields": [
            _cr_field(
                "expression", parameters.get("expression", ""), masked=True
            )
        ],
    }


def _cr_web_fill_credential(parameters: dict, display_hint: str | None) -> dict:
    # Reference-only: names the credential set and the field, NEVER a value.
    credential_set = _display_value(parameters.get("credential_set", ""))
    field_name = _display_value(parameters.get("field", ""))
    return {
        "summary": (
            f'Fill the "{field_name}" of credential set "{credential_set}" '
            f'into "{_element_label(parameters, display_hint)}"'
        ),
        "fields": [
            _cr_field("credential_set", credential_set),
            _cr_field("field", field_name),
        ],
    }


def _mask_secret_keys(value: object) -> object:
    """Recursively replace a secret-named key's value with ``MASK``.

    Shape-preserving: a nested body renders its structure with only the
    secret-bearing leaves hidden, so ``{"user": {"password": "…"}}`` shows
    ``{"user": {"password": "***"}}`` rather than an opaque blob (SPEC-058 R-5).
    """
    if isinstance(value, dict):
        return {
            str(key): MASK if is_secret_param(str(key)) else _mask_secret_keys(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask_secret_keys(item) for item in value]
    return value


def _cr_secrets_deliver(
    parameters: dict, display_hint: str | None, allowlist: tuple[str, ...] = (),
) -> dict:
    recipient = _display_value(parameters.get("recipient", ""))
    channel = _display_value(parameters.get("channel", ""))
    normalized = recipient.strip().lower()
    domain = normalized.rsplit("@", 1)[-1] if "@" in normalized else ""
    allowed = bool(domain) and any(
        normalized == entry.strip().lower()
        or domain == entry.strip().lower().lstrip("@")
        for entry in allowlist if entry.strip()
    )
    projection = {
        "summary": f"Send a secret to {recipient} via {channel}",
        "fields": [
            _cr_field("recipient", recipient), _cr_field("channel", channel),
            _cr_field("password", "", masked=True),
        ],
    }
    if channel == "email" and not allowed:
        warning = "Recipient domain not on the approved list. Acknowledge before sending."
        projection.update(warning=warning, requires_acknowledgment=True)
        projection["summary"] = warning + " " + projection["summary"]
    return projection


def _cr_http_post(parameters: dict, display_hint: str | None) -> dict:
    """The ``http.post`` change-request card (SPEC-058 R-5).

    The generic fallback would render ``url: ***`` / ``body: ***`` — approval
    theatre that manufactures a record of a considered decision. This projects
    the destination and the body's key names so an approver can read what the
    mutation does. The URL is masked through ``redact_secret_query`` even though
    R-3 already refuses a secret-bearing POST URL (defence in depth). Body
    values render shape-preserving with secret-named keys masked; a
    ``credential_set`` row shows the reference **name**, never a value.
    """
    url = redact_secret_query(_display_value(parameters.get("url", "")))
    body = parameters.get("body")
    fields: list[dict] = []
    key_names: list[str] = []
    if isinstance(body, dict):
        masked_body = _mask_secret_keys(body)
        for key in body:
            name = str(key)
            key_names.append(name)
            fields.append(
                _cr_field(
                    name,
                    masked_body.get(key) if isinstance(masked_body, dict) else "",
                    masked=is_secret_param(name),
                )
            )
    credential_set = parameters.get("credential_set")
    if credential_set:
        fields.append(
            _cr_field("credential_set", _display_value(credential_set))
        )
    count = len(key_names)
    summary = f"POST to {url}"
    if count:
        noun = "field" if count == 1 else "fields"
        summary += f" — {count} {noun}: " + ", ".join(key_names)
    projection: dict = {"summary": summary}
    if fields:
        projection["fields"] = fields
    return projection


def _cr_ansible_launch_job_template(parameters: dict, display_hint: str | None) -> dict:
    """The ``ansible.launch_job_template`` change-request card (SPEC-086 A-2).

    The generic fail-closed fallback would render ``job_template_id: ***`` /
    ``inventory: ***`` / ``extra_vars: ***`` — approval theatre for the one
    decision that matters: WHICH runbook runs against WHICH inventory with
    WHICH variables. This names the runbook + inventory verbatim and projects
    the bounded ``extra_vars`` shape-preserving with secret-named keys masked
    (``_mask_secret_keys``). The raw ``parameters`` sibling still masks
    ``extra_vars`` wholesale via the inherited fail-closed redaction; in the
    projection only secret-named keys are masked — a value under a
    generically-named declared key renders verbatim by design (the ratified
    A-2 trade-off, as for ``http.post`` body values). This projection is
    display-only, never a signing input.
    """
    job_template_id = _display_value(parameters.get("job_template_id", ""))
    inventory = _display_value(parameters.get("inventory", ""))
    fields: list[dict] = [
        _cr_field("job_template_id", job_template_id),
        _cr_field("inventory", inventory),
    ]
    extra_vars = parameters.get("extra_vars")
    key_names: list[str] = []
    if isinstance(extra_vars, dict):
        masked_vars = _mask_secret_keys(extra_vars)
        for key in extra_vars:
            name = str(key)
            key_names.append(name)
            fields.append(
                _cr_field(
                    f"extra_vars.{name}",
                    masked_vars.get(key) if isinstance(masked_vars, dict) else "",
                    masked=is_secret_param(name),
                )
            )
    summary = (
        f'Launch runbook job template "{job_template_id}" '
        f'against inventory "{inventory}"'
    )
    if key_names:
        summary += " — extra_vars: " + ", ".join(key_names)
    return {"summary": summary, "fields": fields}


def _cr_ansible_check_job_template(parameters: dict, display_hint: str | None) -> dict:
    """The ``ansible.check_job_template`` change-request card (SPEC-088 R-3).

    The check preview's card is visibly distinct from a real-launch card:
    the headline names **CHECK MODE preview (no changes applied)** — the
    mode is never buried. Fields, shape-preserving ``extra_vars`` rendering,
    secret-named-key masking, and the raw ``parameters`` fail-closed
    wholesale posture are inherited from the A-2 launch formatter unchanged
    (the check tool has no ``KNOWN_SAFE_FIELDS`` entries either). The launch
    card itself stays byte-identical (SPEC-088 R-4). Display-only, never a
    signing input.
    """
    projection = _cr_ansible_launch_job_template(parameters, display_hint)
    job_template_id = _display_value(parameters.get("job_template_id", ""))
    inventory = _display_value(parameters.get("inventory", ""))
    summary = (
        f'CHECK MODE preview (no changes applied) of runbook job template '
        f'"{job_template_id}" against inventory "{inventory}"'
    )
    extra_vars = parameters.get("extra_vars")
    if isinstance(extra_vars, dict) and extra_vars:
        summary += " — extra_vars: " + ", ".join(str(key) for key in extra_vars)
    projection["summary"] = summary
    return projection


# Curated formatters keyed by canonical dotted gateway tool name: the
# demo-critical mutating tools (R-3). Every other tool takes the generic
# fallback below.
_CHANGE_REQUEST_FORMATTERS = {
    "k8s.delete_pod": _cr_k8s_delete_pod,
    "web.click": _cr_web_click,
    "web.type": _cr_web_type,
    "web.select": _cr_web_select,
    "web.press_key": _cr_web_press_key,
    "web.upload_file": _cr_web_upload_file,
    "web.evaluate": _cr_web_evaluate,
    "web.fill_credential": _cr_web_fill_credential,
    "http.post": _cr_http_post,
    "secrets.deliver": _cr_secrets_deliver,
    "ansible.launch_job_template": _cr_ansible_launch_job_template,
    "ansible.check_job_template": _cr_ansible_check_job_template,
}


def build_change_request(
    tool_name: str, parameters: dict, display_hint: str | None = None,
    *, email_allowlist: tuple[str, ...] = (),
) -> dict:
    """The display-only change-request projection for one parked call (R-3).

    Always schema-valid (carries ``summary``): a curated tool gets its effect
    sentence, every other tool a generic ``Confirm <tool>`` lead with masked
    label->value fields. Assembled as a sibling of ``parameters``, so the
    signed args_digest is unchanged by it.
    """
    parameters = parameters if isinstance(parameters, dict) else {}
    if tool_name == "secrets.deliver":
        return _cr_secrets_deliver(parameters, display_hint, email_allowlist)
    formatter = _CHANGE_REQUEST_FORMATTERS.get(tool_name)
    if formatter is not None:
        return formatter(parameters, display_hint)
    projection: dict = {"summary": f"Confirm {tool_name}"}
    fields = _generic_fields(tool_name, parameters)
    if fields:
        projection["fields"] = fields
    return projection


def curated_effect_sentence(
    tool_name: str, parameters: dict, display_hint: str | None = None
) -> str | None:
    """The curated effect sentence for a tool, or ``None`` when uncurated.

    The card's informative ``message`` sources from this where it exists
    (R-3), replacing the generic fallback constant; an uncurated tool yields
    ``None`` so the message stays the generic constant and the middleware's
    ASK reason is never wired through verbatim.
    """
    formatter = _CHANGE_REQUEST_FORMATTERS.get(tool_name)
    if formatter is None:
        return None
    parameters = parameters if isinstance(parameters, dict) else {}
    return formatter(parameters, display_hint).get("summary")


def redact_pending_calls(
    pending: PendingConfirmation, payload: list[dict]
) -> list[dict]:
    """Mask secret-bearing raw parameter values on a parked-call payload.

    SPEC-055 R-7 finding #1: an ``action`` card rides both the fail-closed
    ``change_request`` projection *and* the raw ``parameters`` it was built
    from, so a secret under an off-projection key would still reach the
    confirmation stream frame and the durable record in plaintext even while
    the projection masks it. This redacts those raw values **in place** (keys
    preserved, secret-bearing values -> ``MASK``) on the display/persistence
    copy of the payload, then returns the same list for chaining.

    Gated on the ``action`` kind: ``flow``/legacy cards render the headline and
    carry no ``change_request`` (plan §1), so their payload is left as-is.

    Safe by construction against the signed path: ``build_requests`` re-reads a
    *fresh* ``pending_calls_payload()`` at resume time and digests the raw
    parameters, so mutating this display copy never shifts ``args_digest``. The
    card ``message`` must likewise be computed from the raw payload *before*
    this runs, since ``curated_effect_sentence`` reads ``parameters``.
    """
    for entry in payload:
        if pending.approval_kind != "action" and entry.get("tool_name") != "secrets.deliver":
            continue
        parameters = entry.get("parameters")
        if isinstance(parameters, dict):
            entry["parameters"] = redact_parameters(
                str(entry.get("tool_name") or ""), parameters
            )
    return payload


def parse_snapshot_elements(snapshot_text: str) -> dict[int, str]:
    """Parse a web.snapshot text into a ref -> element description map.

    The snapshot format is ``[ref] <tag type=... role=...> "label"``.
    This extracts the ref number and a human-readable description for
    use in confirmation cards (SPEC-050 follow-up: show what element
    will be clicked, not just the raw ref number).
    """
    elements: dict[int, str] = {}
    for line in snapshot_text.splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            bracket_end = line.index("]")
            ref = int(line[1:bracket_end])
        except (ValueError, IndexError):
            continue
        # Extract the element description after the ref
        rest = line[bracket_end + 1:].strip()
        # Format: <tag type=... role=...> "label"
        # We want to show: tag + label (if present)
        description = rest
        # Try to extract the label in quotes
        if '"' in rest:
            try:
                label_start = rest.index('"')
                label_end = rest.rindex('"')
                if label_start < label_end:
                    label = rest[label_start + 1:label_end]
                    # Extract the tag part
                    tag_end = rest.index(">")
                    tag_part = rest[:tag_end + 1]
                    description = f"{tag_part} \"{label}\""
            except ValueError:
                pass
        elements[ref] = description
    return elements


class ConfirmationRegistry:
    """Per-process map of session_id -> pending confirmation.

    At most one confirmation may be parked per session; new chat turns on a
    parked session are rejected upstream (409) rather than forking state.
    Expiry never silently evicts: a TTL breach is always closed through the
    kernel's ``expire_confirmation`` (``UserInterruptEvent``) so the parked
    reply cannot wedge the agent. Both ``claim`` (decision path) and
    ``take_for_expiry`` (cleanup path) set the same single-flight flag, so
    one parked batch is never resumed twice and an in-flight resume is
    never interrupted by a racing expiry.
    """

    def __init__(self) -> None:
        self._by_session: dict[str, PendingConfirmation] = {}

    def register(
        self,
        session_id: str,
        user_id: str,
        reply_id: str,
        tool_calls: list,
        timeout: float,
        risk_levels: dict | None = None,
        gateway_names: dict | None = None,
        browser_element_map: dict[int, str] | None = None,
        browser_flow: dict | None = None,
        approval_kind: str | None = None,
        run_id: str | None = None,
        park_kind: str = "confirmation",
        questions: list | None = None,
    ) -> PendingConfirmation:
        pending = PendingConfirmation(
            confirm_id=str(uuid.uuid4()),
            session_id=session_id,
            user_id=user_id,
            reply_id=reply_id,
            park_kind=park_kind,
            questions=list(questions or []),
            tool_calls=list(tool_calls),
            risk_levels=dict(risk_levels or {}),
            gateway_names=dict(gateway_names or {}),
            browser_element_map=dict(browser_element_map or {}),
            browser_flow=dict(browser_flow or {}),
            approval_kind=approval_kind,
            run_id=run_id,
        )
        self._by_session[session_id] = pending
        return pending

    def get(
        self, session_id: str, confirm_id: str, timeout: float
    ) -> PendingConfirmation:
        """Return the matching unclaimed, unresolved entry or raise.

        ``ConfirmationNotFound`` covers unknown, claimed, resolved, and
        foreign confirm_ids alike; ``ConfirmationExpired`` marks a TTL
        breach so the caller can close the parked calls and 410. Expired
        entries are never silently evicted — expiry stays observable until
        ``expire_confirmation`` interrupts the parked reply and resolves
        the entry.
        """
        pending = self._by_session.get(session_id)
        if (
            pending is None
            or pending.confirm_id != confirm_id
            or pending.resolved
            or pending.claimed
        ):
            raise ConfirmationNotFound(confirm_id)
        if pending.is_expired(timeout):
            raise ConfirmationExpired(confirm_id)
        return pending

    def claim(
        self, session_id: str, confirm_id: str, timeout: float
    ) -> PendingConfirmation:
        """Atomically take exclusive ownership of a decision.

        Runs before any response headers go out, so a duplicate confirm
        (retry, second tab, second operator) fails closed with
        ``ConfirmationNotFound`` instead of double-resuming the parked
        batch. The entry stays registered (and ``is_parked`` stays true)
        until ``resolve`` so new chat turns keep 409-ing during the
        resumed stream.
        """
        pending = self.get(session_id, confirm_id, timeout)
        pending.claimed = True
        return pending

    def take_for_expiry(
        self, session_id: str, confirm_id: str
    ) -> PendingConfirmation:
        """Atomically claim an unresolved entry for expiry closure.

        The expiry path must reach an expired entry regardless of TTL (a
        plain ``get`` would raise before the cleanup could run), but it
        still honors the single-flight flag: a claimed entry is owned by
        a decision resume — or a concurrent expiry — whose ``finally``
        will resolve it, so interrupting it here could abort a resume
        that is already streaming. The flag is set synchronously before
        returning, so two concurrent expirers can never both interrupt.
        """
        pending = self._by_session.get(session_id)
        if (
            pending is None
            or pending.confirm_id != confirm_id
            or pending.resolved
            or pending.claimed
        ):
            raise ConfirmationNotFound(confirm_id)
        pending.claimed = True
        return pending

    def peek_parked(self, session_id: str) -> PendingConfirmation | None:
        """Return the session's unresolved entry regardless of TTL.

        Lets the chat routes distinguish "parked" (409) from "parked but
        expired" (close via ``expire_confirmation``, then let the turn
        proceed) without silently evicting anything.
        """
        pending = self._by_session.get(session_id)
        if pending is not None and not pending.resolved:
            return pending
        return None

    def resolve(self, session_id: str, confirm_id: str) -> None:
        pending = self._by_session.get(session_id)
        if pending is not None and pending.confirm_id == confirm_id:
            pending.resolved = True
            del self._by_session[session_id]

    def is_parked(self, session_id: str, timeout: float) -> bool:
        return self.has_pending(session_id)

    def has_pending(self, session_id: str) -> bool:
        """True when the session holds an unresolved parked confirmation.

        TTL-agnostic on purpose: an expired park still awaits closure via
        the confirm endpoint, so the session API (SPEC-022 R-1) must keep
        badging it until a decision or ``expire_confirmation`` resolves it.
        """
        pending = self._by_session.get(session_id)
        return pending is not None and not pending.resolved


# Process-wide singleton shared by the runtime kernel and the v2 routes.
# Tests may clear it between cases; production code never replaces it.
CONFIRMATION_REGISTRY = ConfirmationRegistry()


if TYPE_CHECKING:  # pragma: no cover - typing only, avoids a runtime cycle
    from agent_service.services.orchestration import (
        DiagnosisProfile,
        DiagnosisResult,
        RemediationPlan,
    )


@dataclass
class ActivePlan:
    """SPEC-081 R-2/R-3/R-6: kernel-side state of one in-flight multi-step plan.

    Holds the immutable :class:`~agent_service.services.orchestration.RemediationPlan`
    artifact plus the mutable cursor (``parked_step_index``) and the diagnosis
    context (``profile`` / ``goal``) the just-in-time loop needs to re-diagnose
    and stage step k+1 after step k's approved execution completes. The plan and
    profile are stored opaquely (imported only under ``TYPE_CHECKING``) so this
    module keeps no runtime edge into ``orchestration`` — the same cycle-avoidance
    that module uses in reverse.

    A plan is single-use per session: the SPEC-080 one-park-per-session guard
    extends to plan steps, so at most one ``ActivePlan`` exists per session and at
    most one of its steps is parked at a time (R-2 acceptance: never two plan-step
    cards simultaneously). In-memory and per-process like the park itself — a
    restart drops it and the plan simply stops advancing (fail-safe: no step ever
    auto-dispatches without its own distinct-human gate). Cleared on completion,
    abort (card dismiss / chat abort), or TTL expiry (R-6); a later
    remediation-intent turn starts a fresh plan id.
    """

    session_id: str
    plan: RemediationPlan
    profile: DiagnosisProfile
    goal: str
    # The 1-based ordinal of the step currently parked awaiting its own gate.
    parked_step_index: int = 1
    # The confirm_id of the parked step's card, so the resume path can correlate
    # the just-executed park to this plan before chaining step k+1 (R-2). ``None``
    # until the step-1 park records it; a non-plan confirmation never matches.
    parked_confirm_id: str | None = None
    # SPEC-081 R-2: set when a step's approved execution completed but a fresh
    # re-diagnosis did NOT confirm its declared post-condition. The plan fails
    # closed (nothing further stages) but is RETAINED — not cleared — so the
    # deterministic re-plan clarification can recompose a NEW plan id from this
    # diagnosis context (``profile`` / ``goal``) when the owner accepts a
    # revision. A diverged plan never chains another step of the OLD plan.
    diverged: bool = False
    # The human-readable divergence evidence carried on the re-plan card.
    divergence_evidence: str | None = None
    # The confirm_id of the parked re-plan clarification, so the clarification
    # answer path can correlate the owner's revision to this diverged plan and
    # recompose (a genuine agent ``AskUser`` clarification never matches).
    replan_confirm_id: str | None = None
    # An advisory review is not a step park and can never advance the chain.
    review_confirm_id: str | None = None
    review_diagnosis: DiagnosisResult | None = None
    # Export history is separate from the mutable cursor and never read to resume.
    export_plan: RemediationPlan | None = None
    export_session: SessionRecord | None = None
    step_outcomes: dict[int, dict[str, str]] = field(default_factory=dict)


class PlanRegistry:
    """Per-process map of session_id -> the in-flight multi-step plan (SPEC-081).

    Beside the SPEC-080 ``ConfirmationRegistry`` park slot: that registry holds
    the ONE parked card, this holds the plan the card is a step of, so the resume
    path can stage step k+1 after step k executes. A session holds at most one
    active plan; ``start`` replaces any stale entry (a fresh remediation-intent
    turn supersedes an abandoned plan, R-6). Only a MULTI-step plan
    (``step_count >= 2``) is registered — a single-proposal remediation and the
    unscoped single-agent path register nothing and stay byte-identical to
    v0.62.x.
    """

    def __init__(self) -> None:
        self._by_session: dict[str, ActivePlan] = {}

    def start(
        self,
        session_id: str,
        *,
        plan: RemediationPlan,
        profile: DiagnosisProfile,
        goal: str,
        parked_step_index: int = 1,
    ) -> ActivePlan:
        """Register the active plan as step ``parked_step_index`` parks."""
        self.clear(session_id, outcome="superseded")
        export_session = None
        try:
            from agent_service.services.session_service import SESSION_STORE

            session = SESSION_STORE.get_session(session_id)
            if session is not None and session.user_id:
                export_session = session.model_copy(deep=True)
                export_session.plan_exports = []
        except Exception:
            logging.getLogger(__name__).warning("plan export birth unavailable")
        active = ActivePlan(
            session_id=session_id,
            plan=plan,
            profile=profile,
            goal=goal,
            parked_step_index=parked_step_index,
            export_plan=deepcopy(plan),
            export_session=export_session,
        )
        self._by_session[session_id] = active
        return active

    def get(self, session_id: str) -> ActivePlan | None:
        """The session's in-flight plan, or ``None`` when no plan is active."""
        return self._by_session.get(session_id)

    def await_review(
        self, session_id: str, *, confirm_id: str, diagnosis: DiagnosisResult
    ) -> None:
        """Retain the proposal without staging any step (SPEC-081 R-1)."""
        active = self._by_session[session_id]
        active.parked_step_index = 0
        active.parked_confirm_id = None
        active.review_confirm_id = confirm_id
        active.review_diagnosis = diagnosis

    def set_parked_step(
        self, session_id: str, step_index: int, *, confirm_id: str | None = None
    ) -> None:
        """Record that step ``step_index`` is the one now parked (post-advance).

        ``confirm_id`` is the freshly-parked card's id, correlated by the resume
        path before it chains the next step (R-2). A no-op when no plan is active
        (already completed/aborted), so a late advance never resurrects a cleared
        plan.
        """
        active = self._by_session.get(session_id)
        if active is not None:
            active.parked_step_index = step_index
            active.parked_confirm_id = confirm_id

    def mark_diverged(
        self,
        session_id: str,
        *,
        evidence: str,
        replan_confirm_id: str | None,
    ) -> None:
        """Transition the active plan to diverged-awaiting-re-plan (R-2).

        Retains ``profile`` / ``goal`` / ``parked_step_index`` so an accepted
        revision recomposes a NEW plan id from the same diagnosis context, and
        records the re-plan clarification's ``confirm_id`` so the clarification
        answer path correlates the owner's revision to THIS plan. The executed
        step's park is already resolved, so ``parked_confirm_id`` is cleared — a
        diverged plan never chains another step of the old plan. A no-op when no
        plan is active.
        """
        active = self._by_session.get(session_id)
        if active is not None:
            active.diverged = True
            active.divergence_evidence = evidence
            active.replan_confirm_id = replan_confirm_id
            active.parked_confirm_id = None
            self._retain_export(active, "diverged")

    def record_execution(
        self, session_id: str, *, plan_id: str, confirm_id: str, completed: bool,
    ) -> None:
        """Called only by the resume/evidence boundary, never by plan approval."""
        active = self.get(session_id)
        if (active is not None and active.plan.plan_id == plan_id
                and active.parked_confirm_id == confirm_id
                and 1 <= active.parked_step_index <= active.plan.step_count):
            state = active.step_outcomes.setdefault(active.parked_step_index, {})
            if state.get("execution") != "completed":
                state["execution"] = "completed" if completed else "unknown"

    def record_postcondition(
        self, session_id: str, step_index: int, met: bool, *,
        plan_id: str, confirm_id: str,
    ) -> None:
        active = self.get(session_id)
        if (active is not None and active.plan.plan_id == plan_id
                and active.parked_confirm_id == confirm_id
                and active.parked_step_index == step_index):
            state = active.step_outcomes.get(step_index, {})
            if state.get("execution") == "completed":
                state["postcondition"] = "confirmed" if met else "not_confirmed"

    def _retain_export(self, active: ActivePlan, outcome: PlanOutcome) -> None:
        if active.export_session is None:
            return
        try:
            from agent_service.services.plan_exports import build_plan_export
            from agent_service.services.session_service import SESSION_STORE

            snapshot = build_plan_export(active, outcome)
            if not SESSION_STORE.save_plan_export(active.export_session, snapshot):
                logging.getLogger(__name__).warning("plan export session no longer available")
        except Exception:
            # Export failure never holds an approval/cursor alive, retries an
            # execution, or leaks raw plan data into logs.
            logging.getLogger(__name__).warning("plan export retention unavailable")

    def clear(self, session_id: str, *, outcome: PlanOutcome | None = None) -> None:
        """Drop the cursor; only explicit terminal dispositions retain history."""
        active = self._by_session.pop(session_id, None)
        if active is not None and outcome is not None:
            self._retain_export(active, outcome)


# Process-wide singleton beside CONFIRMATION_REGISTRY; tests may clear it
# between cases, production code never replaces it.
PLAN_REGISTRY = PlanRegistry()
