"""Pydantic models for the platform-owned agent-service contract (v2).

These models are the single source of truth for the /api/v2/ surface.
They are validated against the JSON Schema files in shared/shared-contracts/schemas/agent-*.schema.json.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer, model_validator

__all__ = [
    "AgentChatRequest",
    "AgentChatConfirmRequest",
    "AgentChatResponse",
    "AgentStreamEvent",
    "AgentSession",
    "EvidenceTurn",
    "AgentSessionSummary",
    "AgentSessionList",
    "AgentSessionCreateRequest",
    "SessionType",
    "EvidenceAgentRole",
    "AgentModelInfo",
    "AgentModelCatalog",
    "AgentRuntimeMetadata",
    "AgentHealth",
    "DocumentCreateRequest",
    "SessionTitleUpdateRequest",
]


# --- Chat ---


class AgentChatRequest(BaseModel):
    """Body for ``POST /api/v2/chat`` — one conversational turn.

    Identity rides headers (``X-User-ID``, ``x-request-id``, ``Authorization``),
    never the body. By default this is the unscoped single-agent turn
    (``reply_text`` / ``TurnStreamer``). SPEC-078 R-1 adds an **opt-in**
    remediation-intent affordance (``remediation_intent`` +
    ``remediation_profile``) that widens the turn into the conversational
    diagnose→propose→stage composition; it defaults **off**, so a turn that does
    not set it is byte-identical to v0.59.0 (R-1). The role stays process-local —
    it is **never** a request field, a claim, or a forwarded header (SPEC-073
    R-3), so this body carries no ``agent_role``.
    """

    # ``extra="forbid"`` (SPEC-078 R-5) makes the "carries no ``agent_role``"
    # contract enforced, not merely documented: an unknown field (a smuggled
    # role, a misspelt key) is refused 4xx rather than silently ignored — the
    # same fail-closed posture as ``AgentDiagnoseRequest`` / ``RemediateRequest``.
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1)
    session_id: str | None = None
    input_modality: Literal["text", "voice"] = Field(
        default="text",
        description=(
            "Voice-readiness contract (SPEC-022 R-2): modality is metadata "
            "only — it never changes policy, auto-allow, or HITL outcomes, "
            "and it can never approve or deny a parked confirmation."
        ),
    )
    response_schema: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Optional JSON-schema dict for kernel-validated structured "
            "output (SPEC-017 R-2); passed through unchanged."
        ),
    )
    model: str | None = Field(
        default=None,
        description=(
            "Optional model selection (SPEC-024 R-3): a model id from "
            "GET /api/v2/models. Resolution order is request model > "
            "session-pinned model > deploy-time default; an unknown id is "
            "refused with 4xx (fail-closed). Metadata only — it never "
            "changes policy or HITL outcomes."
        ),
    )
    read_only: bool = Field(
        default=False,
        description=(
            "Restrict this turn's toolkit to read-level tools. Intended "
            "for automated diagnostic turns (incident triage) that must "
            "never invoke — or park on — a mutating tool. Tool-surface "
            "selection only: it never changes policy or HITL outcomes."
        ),
    )
    remediation_intent: bool = Field(
        default=False,
        description=(
            "Opt-in conversational-remediation affordance (SPEC-078 R-1, "
            "OQ-1/OQ-2): when true — and only when the caller holds the "
            "reused deny-by-default ``remediate:stage`` action — this turn "
            "drives the delivered diagnose→propose→stage composition "
            "in-process, streaming the diagnosis narrative and parking the "
            "single proposed mutating call on the existing HITL confirmation "
            "card. Explicit and deterministic (never model-classified), so a "
            "normal turn cannot silently widen into a mutation-adjacent flow. "
            "Defaults false: an unset flag runs the unscoped single-agent path "
            "byte-identically. Gates the flow only — it never changes policy "
            "evaluation, auto-allow, or a parked confirmation's outcome, and it "
            "never dispatches (the signed at-most-one-dispatch worker alone "
            "executes, for a distinct human approver)."
        ),
    )
    remediation_profile: str | None = Field(
        default=None,
        min_length=1,
        description=(
            "The declared runbook profile the remediation-intent turn diagnoses "
            "and, if it declares a ``remediation_shape``, stages (SPEC-078 "
            "R-1/OQ-4: post-deploy-verify, k8s-pod-degradation). Required when "
            "``remediation_intent`` is true; an unknown or diagnosis-only "
            "profile fails closed at the route (4xx) and never opens an executor "
            "turn. Must be absent when ``remediation_intent`` is false."
        ),
    )

    @model_validator(mode="after")
    def _check_remediation_intent_fields(self) -> "AgentChatRequest":
        """The remediation-intent flag and its profile are coupled (SPEC-078 R-1).

        Fail closed on a structurally incoherent request rather than let it reach
        the route: an intent flag with no profile has nothing to diagnose, and a
        profile with no intent flag would silently widen a normal turn — the exact
        accident the explicit affordance (OQ-2) exists to prevent. The route still
        re-checks the profile semantically (known + stageable); this guards only
        the wire shape.
        """
        if self.remediation_intent and not self.remediation_profile:
            raise ValueError(
                "remediation_intent=true requires a remediation_profile"
            )
        if self.remediation_profile and not self.remediation_intent:
            raise ValueError(
                "remediation_profile requires remediation_intent=true"
            )
        return self


class AgentDiagnoseRequest(BaseModel):
    """Body for ``POST /api/v2/diagnose`` — the operator-invoked trigger for a
    bounded read-only diagnosis (SPEC-076 R-7).

    A human operator names a declared runbook ``profile`` and the diagnosis
    ``goal``; the platform runs one bounded read-only orchestration over it. The
    role stays process-local — it is **never** a request field, a claim, or a
    forwarded header (SPEC-073 R-3), so this body carries no ``agent_role``. The
    optional ``incident_id`` anchors the goal on an existing incident record
    (spec R-7: "operator-invoked … or anchored on an existing incident record");
    it is context only and never widens authority. Unattended machine-trigger
    ingestion is the deferred follow-up ``FU-076`` (OQ-3), not this surface.
    """

    # ``extra="forbid"`` makes the "carries no ``agent_role``" contract above
    # enforced, not merely documented: an unknown field (a smuggled role, a
    # misspelt key) is refused 4xx rather than silently ignored — the same
    # fail-closed posture as the gateway's inbound ``DiagnoseRequest``.
    model_config = ConfigDict(extra="forbid")

    profile: str = Field(
        min_length=1,
        description=(
            "A declared runbook profile name (one of the four in "
            "services.runbooks: servicenow-incident, observability-alert, "
            "post-deploy-verify, k8s-pod-degradation). An unknown name is "
            "refused with 4xx (fail-closed) — never coerced to a wider runbook."
        ),
    )
    goal: str = Field(
        min_length=1,
        description="The diagnosis goal the bounded read-only fan-out pursues.",
    )
    session_id: str | None = None
    model: str | None = Field(
        default=None,
        description=(
            "Optional model id resolved request > pinned > default by the same "
            "precedence as POST /api/v2/chat (SPEC-024 R-3); metadata only — it "
            "never changes policy, the read-only posture, or HITL outcomes. "
            "Unlike chat, the resolved concrete model is threaded to every "
            "member turn as-is: per-turn auto-routing does not fire on this "
            "route, so the bounded fan-out runs on one resolved model."
        ),
    )
    incident_id: str | None = Field(
        default=None,
        max_length=200,
        description=(
            "Optional incident anchor for the goal (spec R-7), length-bounded "
            "because the route folds it into the goal text. Context only: it "
            "never becomes a wire role and never widens the read."
        ),
    )


class RemediateRequest(BaseModel):
    """Body for ``POST /api/v2/remediate`` — the operator-initiated diagnose→act
    bridge that wires the delivered ``stage_remediation(...)`` (SPEC-077 R-1).

    A human operator who has already run and read a bounded diagnosis
    (``POST /api/v2/diagnose``) asks the platform to *stage* a proposed
    remediation from it. Per OQ-2 (ratified **request-carried**) the body carries
    the ``goal`` + ``diagnosis`` text the portal already received from
    ``/diagnose`` — the bridge does **not** re-run the bounded fan-out and adds
    **no** new persistence. The staged proposal always parks on the **existing**
    SPEC-020/030/031 HITL confirmation card for a **distinct human** approver and
    is dispatched only by the signed at-most-one-dispatch worker
    (SPEC-037/038/063); this trigger never dispatches (ADR-0017 Decision 2
    ceiling — autonomous resolve stays deferred).

    The role stays process-local — it is **never** a request field, a claim, or a
    forwarded header (SPEC-073 R-3), so this body carries no ``agent_role``; the
    ``executor`` role is bound inside ``stage_remediation`` alone. A
    diagnosis-only profile (``remediation_shape is None``) or an unknown profile
    fails closed at the route (R-2) and never opens an executor turn.
    """

    # ``extra="forbid"`` makes the "carries no ``agent_role``" contract above
    # enforced, not merely documented: an unknown field (a smuggled role, a
    # misspelt key) is refused 4xx rather than silently ignored — the same
    # fail-closed posture as ``AgentDiagnoseRequest`` and the gateway's inbound
    # ``RemediateRequest``.
    model_config = ConfigDict(extra="forbid")

    profile: str = Field(
        min_length=1,
        description=(
            "A declared runbook profile name. Only a profile that declares a "
            "remediation_shape is stageable (post-deploy-verify, "
            "k8s-pod-degradation); a diagnosis-only profile "
            "(servicenow-incident, observability-alert) or an unknown name is "
            "refused with 4xx (fail-closed, R-2) — never coerced or widened."
        ),
    )
    goal: str = Field(
        min_length=1,
        description=(
            "The diagnosis goal the completed diagnosis pursued — the same text "
            "the portal received from /diagnose (OQ-2 request-carried). It "
            "anchors the staged proposal; the bridge never re-runs the fan-out."
        ),
    )
    diagnosis: str = Field(
        min_length=1,
        description=(
            "The completed bounded-diagnosis synthesis the operator read and is "
            "acting on — the content /diagnose returned (OQ-2 request-carried). "
            "Fail-closed if absent/empty: there is nothing to stage from without "
            "it, and re-running the fan-out is explicitly out of scope."
        ),
    )
    session_id: str | None = None
    model: str | None = Field(
        default=None,
        description=(
            "Optional model id resolved request > pinned > default by the same "
            "precedence as POST /api/v2/chat (SPEC-024 R-3); metadata only — it "
            "never changes policy, the park, or HITL outcomes. The resolved "
            "concrete model is threaded to the single executor staging turn "
            "as-is: per-turn auto-routing does not fire on this route."
        ),
    )


class AuthorizationRequired(BaseModel):
    """Opaque gateway challenge, never model-authored execution authority."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    challenge_id: str = Field(strict=True, pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
    target: str = Field(strict=True, min_length=1, pattern=r"\S")
    expires_at: AwareDatetime | None = None


class AgentChatResponse(BaseModel):
    authorization_required: AuthorizationRequired | None = None
    session_id: str
    request_id: str
    content: str
    status: Literal["ok", "partial", "error"] = "ok"
    structured_output: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Validated structured output when response_schema was supplied "
            "(SPEC-017 R-2); null when the turn produced none."
        ),
    )
    model: str | None = Field(
        default=None,
        description=(
            "Model id that resolved for this turn (SPEC-024 R-3/R-4); "
            "null when no model is configured."
        ),
    )


class AgentChatConfirmRequest(BaseModel):
    """Body for ``POST /api/v2/chat/confirm`` (SPEC-020 R-1).

    Answers a parked kernel confirmation; the decision applies to every
    parked tool call (all-or-nothing). Identity stays in headers.
    """

    session_id: str = Field(min_length=1)
    confirm_id: str = Field(min_length=1)
    decision: Literal["approve", "deny"]
    recipient_warning_acknowledged: bool = Field(default=False, strict=True)


class AgentClarificationAnswer(BaseModel):
    """One question's answer in a clarification response (SPEC-080 R-4/R-6).

    The platform-owned mirror of agentscope's ``AskUserAnswer``: the question
    text verbatim (so the answer correlates to the parked question), the labels
    of the options the owner chose, and the optional free text typed via the
    client's auto-"Other" affordance (a client behavior, never a wire option).
    """

    question: str = Field(min_length=1)
    selected: list[str] = Field(default_factory=list)
    other: str | None = None


class AgentClarificationAnswerRequest(BaseModel):
    """Body for ``POST /api/v2/sessions/{id}/clarification/answer`` (SPEC-080 R-4).

    Answers a parked read-only clarification. The session OWNER answers in-line
    (OQ-5) — there is no approver and no approval-tier bridge — so identity stays
    in headers and the session lookup asserts ownership. The answer resumes the
    SAME assistant turn (SPEC-025 R-1) and mutates nothing on its own: ``AskUser``
    is read-only (R-2).
    """

    clarification_id: str = Field(min_length=1)
    answers: list[AgentClarificationAnswer] = Field(min_length=1)


# --- Streaming ---


class AgentStreamEvent(BaseModel):
    """SSE frame payload conforming to agent-stream-event.schema.json (v15).

    v15 adds the optional ``plan_id`` / ``step_index`` / ``step_count`` /
    ``plan_summary`` on confirmation_request frames (SPEC-081 R-4) so a
    multi-step remediation plan's parked step renders ``Step i of N — <summary>``
    identically on the live chat card and the durable approver-inbox record (the
    matching fields are added to ``ConfirmationRecordModel`` and to
    agent-session.schema.json's ``confirmations[]`` card, following the
    ``flow_summary`` / ``approval_kind`` precedent). All four are additive and
    display/correlation-only — never a security input, never part of
    ``args_digest``, and never on the signed execution envelope, so
    execution-request.schema.json stays byte-unchanged and ``agent_role`` stays
    off every wire field (SPEC-073 R-3). A card without plan fields (a
    single-proposal remediation or any non-remediation confirmation) serializes
    exactly as v14.

    v12 adds secret-delivery metadata; v13 adds authorization-required metadata,
    a separate signal with no confirmation or execution authority. v14 adds the
    clarification_request / clarification_result frames (SPEC-080 R-3): a
    read-only park in which the agent poses bounded multiple-choice questions
    and resumes on the session owner's answer. The frames are platform-owned
    projections of agentscope ``AskUserParams`` / ``AskUserMetadata`` — never
    the agentscope event/block shapes — and a clarification mutates nothing.

    v3 added tool_call/tool_result frames for evidence panel rendering
    (SPEC-011 R-1). v4 adds confirmation_request/confirmation_result frames
    for HITL confirmation bridging (SPEC-020 R-1). v5 adds the optional
    ``data`` field on tool_result frames: the full tool payload within the
    stream size cap, so the portal can show the complete output of a run.
    v6 adds the optional ``risk_level`` on confirmation ``pending_calls``
    entries so the portal can flag mutating batches (SPEC-021 R-3).
    v8 adds the optional ``action`` on ``pending_calls`` entries so the
    confirm bridge can evaluate the parked batch against the policy
    bundle (SPEC-030 R-3). v9 adds the optional ``flow_summary`` on
    confirmation_request frames carrying the bound browser-flow headline
    (SPEC-051 R-6) so the live operator card renders the same workflow
    framing the durable record gives the approver inbox. v10 adds the
    optional ``flow_intent`` inside ``flow_summary`` (SPEC-053 R-2): the
    skill-authored sentence describing what the flow's gated mutating step
    achieves, rendered as the card's lead decision line. Additive and
    display-only — ``flow_summary`` stays ``dict[str, Any]`` and the frame
    shape is unchanged for skills that omit it. v11 adds the optional
    ``approval_kind`` on confirmation_request frames declaring whether the
    parked batch is a bound browser ``flow`` or an individually-approved
    ``action`` (SPEC-054 R-1), so a card's kind is stated rather than inferred
    from ambient session state, plus an optional display-only ``change_request``
    projection riding each ``pending_calls`` entry (SPEC-054 R-3) so an action
    card reads as a secret-masked change request. Both are additive and
    display-only; a client that ignores them renders today's card.
    """

    type: Literal[
        "message_start",
        "message_delta",
        "message_end",
        "error",
        "tool_call",
        "tool_result",
        "confirmation_request",
        "confirmation_result",
        "secret_delivery",
        "authorization_required",
        "clarification_request",
        "clarification_result",
    ]
    session_id: str
    request_id: str
    delta: str | None = None
    message: str | None = None
    confirm_id: str | None = None
    pending_calls: list[dict[str, Any]] | None = None
    delivery_id: str | None = None
    auth_challenge_id: str | None = None
    target: str | None = None
    channel: str | None = None
    expires_at: str | None = None
    recipient: str | None = None
    # SPEC-054 R-1: the parked batch's declared kind on confirmation_request
    # frames — ``"flow"`` (a bound browser web-check flow, one gate per
    # SPEC-051) or ``"action"`` (an individually-approved mutating call).
    # Derived at park time from the batch, never from ambient session state;
    # ``flow_summary`` is present iff this is ``"flow"``. Display-driving only
    # (the signed envelope carries its own provenance, ADR-0010). Absent for
    # clients predating v11, which fall back to today's tool-level rendering.
    approval_kind: Literal["flow", "action"] | None = None
    # SPEC-051 R-6: card-level browser-flow headline (skill intent, origin,
    # risk_class) on confirmation_request frames; SPEC-053 R-2 adds the
    # author-written ``flow_intent`` decision line inside it. Mirrors the
    # durable record's flow_summary so the live operator card renders the same
    # workflow framing as the approver inbox; absent for non-browser cards.
    flow_summary: dict[str, Any] | None = None
    # SPEC-081 R-4: additive multi-step remediation-plan correlation on a
    # confirmation_request frame — the plan id, this step's 1-based ordinal
    # (the ``i`` in ``Step i of N``), the plan's step count (the ``N``, restated
    # per stage when an over-cap plan is split, R-9), and a one-line human
    # summary rendered beside the ordinal (R-8). Present only on a plan-step
    # card; None for a single-proposal remediation or any non-remediation
    # confirmation, which render exactly as v14. Display/correlation only —
    # never a security input, never part of ``args_digest``, and never on the
    # signed execution envelope. Kept in lockstep with the schema by the
    # ``model_fields == schema.properties`` contract-parity drift guard.
    plan_id: str | None = None
    step_index: int | None = Field(default=None, ge=1)
    step_count: int | None = Field(default=None, ge=1)
    plan_summary: str | None = None
    tool_name: str | None = None
    call_id: str | None = None
    parameters: dict[str, Any] | None = None
    status: (
        Literal[
            "success",
            "error",
            "denied",
            "approved",
            "expired",
            "interrupted",
            "answered",
        ]
        | None
    ) = None
    evidence: dict[str, Any] | None = None
    data_summary: dict[str, Any] | None = None
    data: Any = None
    error: dict[str, Any] | None = None
    # SPEC-024 R-3/R-4: model id that resolved for the turn; present on
    # message_end frames (stream schema v7) so downstream tees can attribute
    # the turn.
    model: str | None = None
    # SPEC-080 R-3: the read-only clarification park's correlator (the analogue
    # of ``confirm_id``) plus the projected questions (clarification_request)
    # and the owner's answers (clarification_result). Platform-owned
    # projections of agentscope ``AskUserParams`` / ``AskUserMetadata`` minus
    # the deferred ``preview`` field (R-6); never the agentscope shapes. Kept
    # in lockstep with the schema by the contract-parity drift guard (the
    # ``model_fields == schema.properties`` assertion).
    clarification_id: str | None = None
    questions: list[dict[str, Any]] | None = None
    answers: list[dict[str, Any]] | None = None


# --- Sessions ---

# SPEC-056 R-1: the session's birth entry — ``operation`` for Chat,
# ``development`` for Studio. A named alias rather than three inline
# ``Literal``s so the contract enum-parity drift guard has one symbol to read
# the vocabulary off (the audit-service ``EventType`` precedent): a property-name
# parity test cannot see an enum value drifting, and that gap is exactly what
# rejected a new audit ``event_type`` at ingest once already.
SessionType = Literal["operation", "development"]

# SPEC-075 (OQ-3): the closed agent-role vocabulary for evidence-turn
# attribution — the same three values the SPEC-073 ``AgentRole`` enum and the
# session-evidence / audit-event schema ``agent_role`` enums carry, held in
# lockstep by a contract-parity drift guard (the ``SessionType`` precedent: a
# named alias so the guard reads the vocabulary off one symbol, since a
# property-name parity test cannot see an enum value drift). Descriptive
# attribution only — it narrows no authority (the prescriptive axis is
# SPEC-074) and never becomes a new principal, claim, or identity edge.
EvidenceAgentRole = Literal["diagnostician", "orchestrator", "executor"]


class EvidenceTurn(BaseModel):
    """Persisted tool-evidence group for one assistant turn (SPEC-025 R-2).

    Frames follow the tool_call/tool_result shapes of
    agent-stream-event.schema.json; the evidence store may add a
    ``truncated`` marker where a size cap replaced a payload (SPEC-025
    R-1), never silently drop a frame.
    """

    turn_index: int = Field(ge=0)
    request_id: str
    # SPEC-075 (OQ-3): which agent-role acted on this turn, from the closed
    # SPEC-073 vocabulary. Unset until phase 5 binds a role; never inferred
    # from frames. Omitted (not null) when unscoped so a legacy turn replays
    # byte-identically with no empty artifact.
    agent_role: EvidenceAgentRole | None = None
    created_at: str | None = None
    frames: list[dict[str, Any]] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_unscoped_agent_role(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict:
        payload = handler(self)
        if self.agent_role is None:
            payload.pop("agent_role", None)
        return payload


class ExecutionRecoveryModel(BaseModel):
    """Bounded owner recovery projection for one execution (SPEC-063 R-5a).

    Mirrors the closed ``execution-recovery.schema.json``. ``availability``
    is always explicit: ``available`` (a derived ``state`` plus a cursor-paged
    observation window), ``not_found`` (no execution owned by this caller in
    this session — anti-enumeration, no distinguishing detail), or
    ``unavailable`` (admission disabled or the ledger cannot be read; never
    rendered as an empty/fallback history). ``state``/``receipt`` are computed
    over the full validated observation set, so the bounded ``observations``
    window (≤20) and its opaque ``next_observation_cursor`` never change the
    reported outcome. ``preparation_state`` is present only for a
    registered-but-undispatched intent. A recovery read is never an original
    response and confers no dispatch, continuation, or secret-release permit.
    """

    recovery_version: Literal[1] = 1
    availability: Literal["available", "unavailable", "not_found"]
    state: (
        Literal[
            "not_dispatched",
            "dispatch_claimed",
            "outcome_unknown",
            "result_recorded",
        ]
        | None
    ) = None
    preparation_state: Literal["registered"] | None = None
    execution_id: str | None = None
    confirm_id: str | None = None
    call_id: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    admission_epoch: str | None = None
    tool_name: str | None = None
    attempt_request_id: str | None = None
    request_digest: str | None = None
    requested_at: str | None = None
    expires_at: str | None = None
    claimed_at: str | None = None
    observe_by: str | None = None
    as_of: str | None = None
    replay: bool = False
    run_stopped: bool = False
    integrity_conflict: bool = False
    target_verification_required: bool = True
    receipt: dict[str, Any] | None = None
    observations: list[dict[str, Any]] = Field(default_factory=list)
    observations_truncated: bool = False
    next_observation_cursor: str | None = None

    @model_serializer(mode="wrap")
    def _dump_closed(self, handler):
        """Reproduce the closed recovery schema byte-faithfully.

        ``preparation_state`` is present only for a registered-but-undispatched
        intent; the schema forbids it elsewhere (and forbids a ``null`` value),
        so drop it when unset rather than emitting ``preparation_state: null``.
        Every other field is required by the schema and stays, including nulls.
        """
        data = handler(self)
        if data.get("preparation_state") is None:
            data.pop("preparation_state", None)
        return data


class ExecutionRecordModel(BaseModel):
    """Signed execution lifecycle row for one approved parked call (SPEC-037 R-4).

    Rides the session-detail surface under its confirmation card:
    request/receipt status plus the digest-match result, so decided
    cards can render a read-only receipt badge. ``receipt`` is the
    signed receipt envelope (execution-receipt.schema.json) once the
    execution closed; rejected executions carry no receipt.
    """

    execution_id: str
    call_id: str
    confirm_id: str
    session_id: str
    tool_name: str
    status: Literal["requested", "succeeded", "failed", "timeout", "rejected"] = (
        "requested"
    )
    requested_at: str | None = None
    completed_at: str | None = None
    digest_match: bool | None = None
    reject_reason: str | None = None
    receipt: dict[str, Any] | None = None
    # SPEC-063 R-5a: optional ledger-backed recovery projection for this
    # execution, fetched independently of whether this presentation row's
    # write succeeded. Null when admission is disabled (inert-by-default) so
    # the legacy row is byte-identical; populated only for the owner.
    recovery: ExecutionRecoveryModel | None = None


class ConfirmationRecordModel(BaseModel):
    """Durable confirmation lifecycle record (SPEC-031 R-1/R-2).

    Rides the session-detail surface (owner transcript cards) and the
    inbox surface (approver view). ``pending_calls`` follows the parked
    payload shape of the confirmation_request frame; decided records
    carry the decider and outcome so cards render read-only with
    attribution after any re-login.
    """

    confirm_id: str
    session_id: str
    owner_user_id: str
    session_title: str | None = None
    pending_calls: list[dict[str, Any]] = Field(default_factory=list)
    action: str | None = None
    # SPEC-033 R-2: additive parking-turn ordinal; null for records that
    # predate the column.
    turn_index: int | None = Field(default=None, ge=0)
    # SPEC-051 R-6: additive card-level browser-flow headline (skill intent,
    # origin, risk_class) captured at park time; null for non-browser cards
    # and for records that predate the column.
    flow_summary: dict[str, Any] | None = None
    # SPEC-054 R-1: additive declared kind of the parked batch (``flow`` or
    # ``action``), captured at park time so a replayed card declares its own
    # kind rather than inferring it; null for records that predate the column.
    approval_kind: Literal["flow", "action"] | None = None
    # SPEC-054 R-4: additive top-line card message, persisted so every surface
    # rendering from this record (approver inbox, re-loaded owner transcript)
    # shows the same message the live card did; null for records that predate
    # the column, which degrade to no message line (never an empty artifact).
    message: str | None = None
    # SPEC-080 R-1/R-7: additive park-kind discriminator — ``confirmation`` (a
    # tool batch routed to the approval bridge) or ``clarification`` (a
    # read-only AskUser the owner answers in-line). Both occupy the one-per-
    # session park slot; the discriminator tells the portal which card to
    # render on re-login and keeps a clarification out of the approver inbox.
    # Defaults to ``confirmation`` so every pre-spec record stays a
    # confirmation card (never a broken or empty artifact).
    park_kind: Literal["confirmation", "clarification"] = "confirmation"
    # SPEC-080 R-6/R-7: additive projected clarification questions (the
    # platform-owned ``AskUserParams`` projection persisted at park time) so a
    # re-login re-renders the owner-answerable card from the durable record.
    # Null for a confirmation park and for records that predate the column.
    questions: list[dict[str, Any]] | None = None
    # SPEC-081 R-4: additive multi-step remediation-plan correlation persisted
    # with the parked step, so the approver inbox and the re-loaded owner
    # transcript render ``Step i of N — <summary>`` identically to the live
    # agent-stream-event v15 frame (the flow_summary / approval_kind precedent).
    # ``step_count`` is restated per stage when an over-cap plan is split (R-9).
    # Null for a single-proposal remediation, any non-remediation confirmation,
    # and records parked before the column existed. Display/correlation only —
    # never a security input and never on the signed execution envelope.
    plan_id: str | None = None
    step_index: int | None = Field(default=None, ge=1)
    step_count: int | None = Field(default=None, ge=1)
    plan_summary: str | None = None
    # SPEC-080 R-1: ``answered`` is the clarification resolution (the wire
    # ``clarification_result`` status) — a read-only park carries no security
    # decision, so it resolves to ``answered``, never ``approved``/``denied``.
    status: Literal["pending", "approved", "denied", "expired", "answered"] = (
        "pending"
    )
    parked_at: str | None = None
    decider_user_id: str | None = None
    decision: str | None = None
    decided_at: str | None = None
    # SPEC-037 R-4: additive execution rows for this confirmation (one
    # per approved parked call); empty for pending/denied/expired records
    # and for decided rows that predate signed execution requests.
    executions: list[ExecutionRecordModel] = Field(default_factory=list)
    # Read-only ledger fallback, never persisted or sent to the approver inbox.
    recovery_only: bool = False


class AgentSession(BaseModel):
    session_id: str
    user_id: str
    created_at: datetime
    status: Literal["active", "expired"] = "active"
    # SPEC-056 R-1: the entry the session was born in, written once at
    # creation and immutable thereafter — never inferred from ``skill_target``
    # or any later state, and never converted in place between entries.
    session_type: SessionType = "operation"
    # SPEC-022 R-1 workspace fields: server-minted title (null for
    # pre-existing sessions), last activity marker, parked-confirmation
    # badge, and the best-effort transcript reconstructed from the kernel
    # state snapshot (transcript_available=false when unrecoverable).
    title: str | None = None
    last_active_at: datetime | None = None
    pending_confirmation: bool = False
    transcript_available: bool = False
    transcript: list[dict[str, str]] = Field(default_factory=list)
    # SPEC-024 R-3: model id pinned on the session by the most recent turn;
    # null when the session never selected a model.
    model: str | None = None
    # SPEC-025 R-2: persisted tool evidence grouped by assistant turn.
    # Empty list when the session stored none; null when the evidence
    # store is unreadable (degrades like transcript_available=false).
    evidence_turns: list[EvidenceTurn] | None = None
    # SPEC-031 R-2: durable confirmation cards in park order, each in its
    # current state; decided cards stay visible and read-only. Null when
    # the record store is unreadable (degrades like evidence_turns).
    confirmations: list[ConfirmationRecordModel] | None = None
    # SPEC-063 R-5a: whether the bounded owner recovery path is available for
    # this session (``available``/``unavailable``), computed independently of
    # the legacy confirmation/execution presentation stores. Null on surfaces
    # that predate recovery; ``unavailable`` when admission is disabled or the
    # ledger cannot be read — never a silent empty history.
    execution_recovery_availability: Literal["available", "unavailable"] | None = (
        None
    )
    executions_truncated: bool = False
    next_execution_cursor: str | None = Field(default=None, max_length=2048)


class AgentSessionSummary(BaseModel):
    """Compact list-view row for ``GET /api/v2/sessions`` (SPEC-022 R-1)."""

    session_id: str
    # SPEC-056 R-2/R-4: the row carries its birth type so each portal entry
    # can list its own scope and the shift-summary picker can be scoped
    # server-side to operational work.
    session_type: SessionType = "operation"
    title: str | None = None
    created_at: datetime
    last_active_at: datetime | None = None
    pending_confirmation: bool = False


class AgentSessionList(BaseModel):
    """Envelope for ``GET /api/v2/sessions`` (capped, most-recent first)."""

    sessions: list[AgentSessionSummary]


class AgentSessionCreateRequest(BaseModel):
    """Optional body for ``POST /api/v2/sessions``.

    Omitting ``session_id`` keeps the historical server-generated id;
    supplying one creates a named dedicated session (SPEC-015 R-3 triage
    sessions). Identity stays in headers, never in bodies.

    ``skill_target`` (SPEC-055 R-4) opens the session as a
    develop-as-you-go session: naming the web target it will work against
    *at birth* is what makes that target an authorization scope rather
    than a claim fitted to the trace afterwards, because no mutation can
    have been captured yet. Shaped exactly like the standalone
    declaration's — origin and path kept, any query or embedded
    credentials dropped — since both paths go through one validator.
    Bounded by the skill contract's own ``web_target`` maxLength, so
    anything accepted here can always be emitted into a graduated draft.

    ``session_type`` (SPEC-056 R-1) names the entry the session is born
    in, and is deliberately **decoupled** from ``skill_target``: a
    ``development`` session may name no target yet (the operator declares
    it mid-session in Studio), and declaring a target never sets the type.
    Inferring it from ``skill_target`` would re-couple a birth property to
    an inert declaration. The store writes it exactly once; nothing
    mutates it afterwards.
    """

    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    skill_target: str | None = Field(default=None, min_length=1, max_length=2048)
    session_type: SessionType = "operation"


# --- Skill graduation (SPEC-055 R-4) ---


class SkillTargetDeclareRequest(BaseModel):
    """Body for ``POST /api/v2/sessions/{session_id}/skill-target``.

    The web target an operator names when opening a skill-development
    session — declared *before* the first mutation, so it is the
    authorization scope the session's captured steps are corroborated
    against, not a post-hoc claim about the past. Stored as origin and
    path (the operator's path narrowing is part of the scope and must
    survive into the draft's ``web_target``) with any query, fragment and
    ``user:password@`` dropped, and capped at the skill contract's own
    ``web_target`` bound, so a declared target can always be emitted.
    """

    target: str = Field(min_length=1, max_length=2048)


class SkillTargetDeclaration(BaseModel):
    """The target actually in force for one session's graduation.

    ``target`` is the *effective* value, not an echo of the request: the
    first declaration wins, so a second call reports the scope already set.
    A UI that showed the request back would let an operator believe they had
    moved a scope they cannot move.

    ``already_declared`` means precisely that a target *other than the one
    requested* is in force — not that a declaration pre-existed, which the
    field cannot tell the caller and does not try to. Re-declaring the same
    scope is a no-op that reads as success, so an operator confirming a
    target they already set is not told they were too late.
    """

    session_id: str
    target: str
    already_declared: bool


class SkillGraduationResponse(BaseModel):
    """One session's graduated executable-flow draft (SPEC-055 R-4).

    Field-compatible with the SPEC-044 draft response (``markdown``, ``mode``,
    ``validation``, ``suggested_filename``) so the portal's shared preview
    modal serves both, with three additions that only a graduation can report:

    ``mode`` is ``graduated`` rather than ``generated`` or ``skeleton`` — no
    model was involved, which is the property a reviewer of an *executable*
    artifact most needs to see, and there is no skeleton to fall back to
    because a trace either re-validates or it does not.

    ``step_count`` is the number of replay steps in the draft, i.e. the number
    of approved mutations the session captured. ``web_target`` is the declared
    scope the draft binds a replay to, and is ``None`` for a flow with no
    browser step, which needs none and gets none rather than a target it would
    never use.

    ``declaration`` reports where the declaration sits relative to the first
    captured step — ``preceded`` (an authorization scope the session acted
    under), ``postdated`` (a scope fitted to a trace that had already begun)
    or ``indeterminate`` (both stamps are second-precision, so a same-second
    declaration cannot be ordered). It is a report, never a gate: corroboration
    of every observed origin against the declared one is the control, and a
    hard ordering gate would add friction without adding safety.
    """

    markdown: str
    mode: str
    validation: str
    suggested_filename: str
    step_count: int
    web_target: str | None
    declaration: str


# --- Model discovery (SPEC-024 R-2) ---


class AgentModelInfo(BaseModel):
    """Discovery-safe model entry: no credentials, no base URLs."""

    id: str
    label: str
    provider: Literal["dashscope", "deepseek", "openai", "luban"]
    default: bool


class AgentModelCatalog(BaseModel):
    """Envelope for ``GET /api/v2/models`` (credential-gated catalog)."""

    models: list[AgentModelInfo]
    default: str | None = None
    # SPEC-072 R-1: additive — whether per-turn routing is configured, so the
    # portal can offer an "Auto (routed)" choice. Defaults False (v0.52.0 shape);
    # ``auto`` is never a ``models[]`` entry.
    routing_available: bool = False


# --- Runtime metadata ---


class AgentRuntimeMetadata(BaseModel):
    runtime_mode: str
    runtime_state: Literal["ready", "not_configured", "provider_error"]
    provider: str
    model_name: str | None = None
    hint: str | None = None
    last_error: str | None = None


# --- Feature-flag inventory (SPEC-072 R-4) ---


class FeatureFlag(BaseModel):
    """One curated feature-flag entry (SPEC-072 R-4).

    Discovery-safe by construction: a stable snake_case ``name``, a boolean
    ``enabled``, and an optional human ``label`` — never a secret value. A flag
    whose knob is a secret (e.g. ``execution_signing_key``) reports only
    configured / not configured.
    """

    name: str
    enabled: bool
    label: str | None = None


class AgentFeatureFlags(BaseModel):
    """Envelope for ``GET /api/v2/runtime/flags`` (SPEC-072 R-4).

    The authenticated feature-flag inventory. Distinct from
    ``AgentRuntimeMetadata`` (the unauthenticated ``/api/v2/runtime`` probe),
    which stays flag-free and byte-unchanged.
    """

    feature_flags: list[FeatureFlag]


# --- Health ---


class AgentHealth(BaseModel):
    status: Literal["ready", "not_ready"]
    runtime_mode: str
    runtime_state: Literal["ready", "not_configured", "provider_error"] | None = None
    provider: str | None = None
    configured: bool
    session_store: str | None = None
    session_store_ready: bool | None = None
    agent_state: str | None = None
    agent_state_ready: bool | None = None
    # v0.23.4: tech-stack inventory for the portal's Settings table —
    # the frameworks and servers underneath the component, not the
    # component's own version (which follows the platform version).
    python_version: str | None = None
    fastapi_version: str | None = None
    agentscope_version: str | None = None
    session_store_version: str | None = None
    agent_state_version: str | None = None


# --- Operations document repository (SPEC-039) ---


class DocumentCreateRequest(BaseModel):
    """Creation request for a typed operations document (SPEC-039 R-1/R-3).

    The discriminator rides the request so each document type extends
    the enum, not the route. ``shift_summary`` ships in Phase 1;
    ``incident_report`` (SPEC-043) replaces the caller-supplied session
    list with exactly one caller-supplied incident id — the covered
    session is server-derived from the incident.
    """

    document_type: Literal["shift_summary", "incident_report"] = Field(
        description="Typed-document discriminator."
    )
    session_ids: list[str] = Field(
        default_factory=list,
        max_length=20,
        description=(
            "Covered sessions (bounded input) for shift_summary only. Own "
            "sessions contribute the full digest; foreign sessions "
            "(owner != requester) contribute metadata only, and only when "
            "the requester holds approvals:list. Must be empty for "
            "incident_report documents."
        ),
    )
    incident_id: str | None = Field(
        default=None,
        pattern=r"^inc-[a-z0-9-]+$",
        description=(
            "The covered incident for incident_report documents "
            "(SPEC-043 R-2): exactly one incident id, resolved against "
            "incident-service at creation. Must be absent for "
            "shift_summary documents."
        ),
    )
    label: str = Field(
        min_length=1,
        max_length=120,
        description="Owner-supplied human label for the document.",
    )
    include_prose: bool = Field(
        default=True,
        description=(
            "Request the generated handover narrative (SPEC-039 R-4, "
            "default since SPEC-040 R-2; pass false to opt out). The "
            "prompt sees the digest JSON only and must stay anchored "
            "to it; a generation failure yields a digest-only document "
            "(prose_status=failed)."
        ),
    )

    @model_validator(mode="after")
    def _check_type_fields(self) -> "DocumentCreateRequest":
        """Cross-type field mixing is a structural 400 (SPEC-043 R-2)."""
        if self.document_type == "shift_summary":
            if self.incident_id is not None:
                raise ValueError(
                    "incident_id is only valid for incident_report documents"
                )
            if not self.session_ids:
                raise ValueError(
                    "shift_summary documents require at least one session id"
                )
        else:
            if self.incident_id is None:
                raise ValueError(
                    "incident_report documents require exactly one incident id"
                )
            if self.session_ids:
                raise ValueError(
                    "incident_report coverage is the incident's own linked "
                    "session; session_ids must be empty"
                )
        return self


class SessionTitleUpdateRequest(BaseModel):
    """Owner session rename (SPEC-039 R-7): 1–80 chars after trimming."""

    title: str = Field(min_length=1, max_length=80)
