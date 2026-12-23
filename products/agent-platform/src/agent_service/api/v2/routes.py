"""Platform-owned agent-service contract v2 routes.

This module is the adapter layer between the HTTP boundary and the AgentScope
kernel. No AgentScope types leak through route signatures or response bodies.
Identity is conveyed via headers (X-User-ID, x-request-id), never in bodies.
The gateway-forwarded delegated token arrives as ``Authorization: Bearer`` and
is relayed opaquely to the kernel for tool calls (SPEC-008 R-5); the platform
never inspects or signs it.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from agent_service.core.config import get_settings
from agent_service.core.metrics import record_chat_request
from agent_service.schemas.v2 import (
    AgentChatConfirmRequest,
    AgentChatRequest,
    AgentChatResponse,
    AgentClarificationAnswer,
    AgentClarificationAnswerRequest,
    AgentDiagnoseRequest,
    AgentFeatureFlags,
    AgentHealth,
    AgentModelCatalog,
    AgentRuntimeMetadata,
    AgentSession,
    AgentSessionCreateRequest,
    AgentSessionList,
    AgentSessionSummary,
    AgentStreamEvent,
    ConfirmationRecordModel,
    DocumentCreateRequest,
    EvidenceTurn,
    RemediateRequest,
    SessionTitleUpdateRequest,
    SkillGraduationResponse,
    SkillTargetDeclaration,
    SkillTargetDeclareRequest,
)
from agent_service.services.agent_state_store import AGENT_STATE_STORE
from agent_service.services.audit_emitter import (
    build_audit_event,
    emit_audit_event,
)
from agent_service.services.authoring_trace import (
    AUTHORING_TRACE_STORE,
    TRACE_DISCARDED,
    TRACE_GRADUATED,
    origin_of_url,
    skill_target_scope,
)
from agent_service.services.confirmation_records import (
    CONFIRMATION_RECORD_STORE,
)
from agent_service.services.document_prose import generate_prose
from agent_service.services.evidence_store import EVIDENCE_STORE
from agent_service.services.execution_records import EXECUTION_RECORD_STORE
from agent_service.services.execution_protocol import ProtocolError
from agent_service.services.execution_recovery import ExecutionRecovery, read_owner_recovery_page
from agent_service.services.hitl_confirmations import (
    ConfirmationExpired,
    ConfirmationNotFound,
    redact_pending_calls,
)
from agent_service.services.incident_client import (
    IncidentClientRejected,
    IncidentDependencyNotConfigured,
    IncidentNotFound,
    IncidentServiceUnavailable,
    fetch_incident_bundle,
)
from agent_service.services.incident_report import (
    build_digest as build_incident_digest,
    document_summary as incident_document_summary,
)
from agent_service.services.model_catalog import (
    MODEL_CATALOG,
    RESERVED_AUTO_MODEL_ID,
)
from agent_service.services.operation_documents import (
    OPERATION_DOCUMENT_STORE,
    make_document,
)
from agent_service.services.orchestration import (
    FreeFormStepRejected,
    chain_next_plan_step,
    run_bounded_diagnosis,
    run_conversational_remediation,
    stage_remediation,
    stage_reviewed_plan,
)
from agent_service.services.runbooks import get_profile
from agent_service.services.runtime_dependencies import (
    get_confirmation_registry,
    get_runtime_kernel,
)
from agent_service.services.delegated_identity import DelegatedIdentityError, verify_delegated_human
from agent_service.services.session_service import (
    create_named_session,
    delete_session,
    ensure_session,
    get_session,
    list_sessions,
    mark_session_turn,
    pin_session_model,
    rename_session_title,
)
from agent_service.services.session_store import SESSION_STORE
from agent_service.services.session_transcript import extract_transcript
from agent_service.services.shift_summary import (
    MAX_LABEL_LENGTH,
    DevelopmentSessionRejected,
    DigestInputError,
    ForeignSessionDenied,
    UnknownSessionError,
    build_digest,
    document_summary,
)
from agent_service.services.incident_client import (
    IncidentClientRejected,
    IncidentDependencyNotConfigured,
    IncidentNotFound,
    IncidentServiceUnavailable,
)
from agent_service.services.skill_draft import (
    ANCHOR_INCIDENT,
    ANCHOR_SESSION,
    MODE_GENERATED,
    MODE_SKELETON,
    NoValidatedTriageReport,
    assemble_markdown,
    build_incident_skeleton,
    build_incident_skill_draft_bundle,
    build_skill_draft_bundle,
    build_skeleton,
    generate_skill_draft,
)
from agent_service.services.skill_graduation import (
    MODE_GRADUATED,
    build_executable_flow_draft,
    revalidate_blast_radius,
)
from agent_service.services.skills_client import (
    SkillsClientRejected,
    SkillsDependencyNotConfigured,
    SkillsServiceUnavailable,
    is_configured as skills_validation_configured,
    validate_skill_draft,
)

router = APIRouter(prefix="/api/v2")

LOGGER = logging.getLogger(__name__)


def _user_id(x_user_id: str | None) -> str:
    if not x_user_id:
        raise HTTPException(status_code=401, detail="X-User-ID header required")
    return x_user_id


def _bearer_token(authorization: str | None) -> str | None:
    """Extract the raw bearer token forwarded by the gateway (SPEC-008 R-5)."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token


async def _verified_requester(authorization: str | None, user_id: str):
    import asyncio

    settings = get_runtime_kernel().settings
    if not getattr(settings, "target_authorization_enabled", False):
        return None
    try:
        return await asyncio.to_thread(verify_delegated_human, settings, _bearer_token(authorization), user_id=user_id)
    except DelegatedIdentityError:
        raise HTTPException(status_code=401, detail="verified human identity required") from None


def _validated_skill_target(raw: str) -> str:
    """Trim, shape-check and scope a declared skill target (SPEC-055 R-4).

    Shared by the two declaration paths — the standalone endpoint and
    ``skill_target`` on session create — so both refuse the same targets with
    the same reasoning and both persist the same shape, and a future third
    path cannot drift.

    A target with no normalizable origin could never be corroborated against
    the session's captured steps, so refusing it at the point of input beats
    an opaque refusal at graduation. What survives is origin *and* path, and
    never a query, a fragment or ``user:password@`` userinfo
    (``skill_target_scope``): the path is the operator's narrowing and must
    reach the graduated draft's ``web_target``, while the rest is inert at
    replay and is where an address-bar paste carries a credential — storing
    one verbatim would put a secret in a table that outlives every receipt.

    Scoping runs *before* the shape check so the check judges the value that
    will actually be stored. Checking the paste instead would admit a target
    whose credentials were its whole netloc (``https://u:p@/path``): it has an
    origin as typed and none at all once scoped, and storing that would be a
    scope nothing can ever corroborate.
    """
    target = raw.strip()
    try:
        scoped = skill_target_scope(target)
    except ValueError:
        # ``urlparse`` itself rejected the string. Let the shape check below
        # refuse it with the operator-facing 422 rather than a 500.
        scoped = target
    if origin_of_url(scoped) is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "skill target must be an absolute http(s) URL — a target with "
                "no origin can never be corroborated against the session's "
                "captured steps"
            ),
        )
    return scoped


async def _reject_if_parked(
    session_id: str, pinned_model: str | None = None
) -> None:
    """SPEC-020 R-2: a parked session rejects new turns until resolved.

    A TTL-expired park is closed through ``expire_confirmation``
    (``UserInterruptEvent``) before the new turn proceeds — the kernel
    cannot accept a fresh message while a reply sits parked, so silent
    eviction would wedge the session.

    ``pinned_model`` is the session's stored pin. Expiry must interrupt the
    agent that parked the reply, so it resolves through the same
    request > pinned > default ladder as the resume path (SPEC-024 R-3);
    passing nothing would rebuild that agent on the provider default and
    the interrupt would land on an agent with no parked reply.
    """
    kernel = get_runtime_kernel()
    pending = get_confirmation_registry().peek_parked(session_id)
    if pending is None:
        return
    # SPEC-080 R-4: name the parked kind in the 409 so the client routes to the
    # right resolution — a read-only clarification is answered in-line by its
    # owner, a mutating confirmation goes through the approval bridge. Both
    # occupy the same one-per-session slot (R-1), so one guard covers both.
    is_clarification = pending.park_kind == "clarification"
    busy_detail = (
        "clarification pending: the parked question is being resolved; "
        "retry shortly"
        if is_clarification
        else "confirmation pending: the parked tool confirmation "
        "is being resolved; retry shortly"
    )
    parked_detail = (
        "clarification pending: answer or expire the parked question "
        "before sending a new message"
        if is_clarification
        else "confirmation pending: answer or expire the parked "
        "tool confirmation before sending a new message"
    )
    if pending.is_expired(kernel.settings.hitl_confirm_timeout):
        try:
            expire_model, expire_selected_by = _resolve_model(
                None, pinned_model, kernel.routing_available()
            )
            await kernel.expire_confirmation(
                session_id,
                pending.confirm_id,
                expire_model,
                expire_selected_by in _ROUTING_SELECTED_BY,
            )
        except ConfirmationNotFound:
            # A concurrent confirm or expiry claimed the entry first — the
            # session is still busy with the resumed stream, so the new
            # turn stays rejected until that stream resolves the entry.
            raise HTTPException(
                status_code=409,
                detail=busy_detail,
            ) from None
        return
    raise HTTPException(
        status_code=409,
        detail=parked_detail,
    )


# SPEC-072 R-2: provenance values that arm per-turn routing. ``default`` (no
# explicit choice) and ``auto`` (the reserved sentinel) both route; a concrete
# ``request``/``pin`` never does (SPEC-071 precedence request > pin > routed >
# default). Centralized so the five ``_resolve_model`` callers cannot drift.
_ROUTING_SELECTED_BY = frozenset({"auto", "default"})


def _resolve_model(
    requested: str | None,
    pinned: str | None,
    routing_available: bool = False,
) -> tuple[str | None, str]:
    """Resolve the model id for a turn (SPEC-024 R-3): request > pinned > default.

    Returns ``(model_id, selected_by)`` where ``selected_by ∈ {request, pin,
    auto, default}`` records the provenance of the choice (SPEC-071 R-2,
    extended by SPEC-072 R-2) so per-turn routing arms only for
    auto/default-resolved turns (see ``_ROUTING_SELECTED_BY``). The request/pin
    fail-closed and catalog-normalization semantics are unchanged.

    An explicitly requested id must exist in the credential-gated
    catalog — unknown ids fail closed with 422, never a silent default.
    A pinned id is honored only while it still exists in the catalog
    (a key revocation degrades the session back to the default).
    Resolved ids are normalized to the concrete catalog entry (bare
    provider names alias to the provider default, SPEC-026 R-3), so
    pinning and audit attribution carry model names.

    SPEC-072 R-2: the reserved sentinel ``"auto"`` is the one accepted value
    that is not a catalog id. An explicit ``auto`` request arms routing and
    uses the catalog default as its base model — but only when
    ``routing_available``; otherwise it fails closed with 422 (never a silent
    default). A *pinned* ``auto`` re-arms while routing stays available and
    degrades to a plain ``default`` (no raise) if routing was later disabled,
    mirroring the revoked-pin posture.
    """
    default = MODEL_CATALOG.default_entry()
    default_id = default.id if default is not None else None
    if requested:
        if requested == RESERVED_AUTO_MODEL_ID:
            if not routing_available:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "model 'auto' requires per-turn model routing to be "
                        "enabled on this deployment"
                    ),
                )
            return default_id, "auto"
        entry = MODEL_CATALOG.get(requested)
        if entry is None:
            raise HTTPException(
                status_code=422,
                detail=f"unknown model id: {requested}",
            )
        return entry.id, "request"
    if pinned:
        if pinned == RESERVED_AUTO_MODEL_ID:
            # A prior turn chose Auto: re-arm while routing is available, else
            # degrade to a plain default (no raise) like a revoked pin.
            return default_id, ("auto" if routing_available else "default")
        entry = MODEL_CATALOG.get(pinned)
        if entry is not None:
            return entry.id, "pin"
    return default_id, "default"


# --- Chat ---


@router.post("/chat", response_model=AgentChatResponse)
async def chat(
    body: AgentChatRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> AgentChatResponse:
    user_id = _user_id(x_user_id)
    request_id = x_request_id or "untracked"
    record_chat_request()
    requester = await _verified_requester(authorization, user_id)
    session = ensure_session(body.session_id, user_id, **({"requester": requester} if requester else {}))
    await _reject_if_parked(session.session_id, session.model)
    resolved_model, selected_by = _resolve_model(
        body.model, session.model, get_runtime_kernel().routing_available()
    )
    # SPEC-071 R-2: pin only an explicit per-turn request, so a session pin
    # always means "a human chose this model" and never an auto-pinned default.
    # This keeps per-turn routing armed for default-resolved turns while an
    # explicit choice still sticks (request > pinned > routed > default). It
    # refines *when* SPEC-024 writes the pin, not its resolution precedence.
    # SPEC-072 R-2: an explicit "auto" pins the sentinel (not the resolved base)
    # so a later model-less turn re-arms routing from the pin.
    if body.model:
        pin_session_model(
            session.session_id,
            RESERVED_AUTO_MODEL_ID
            if body.model == RESERVED_AUTO_MODEL_ID
            else resolved_model,
        )
    routing_allowed = selected_by in _ROUTING_SELECTED_BY
    # SPEC-024 R-4: the serving model rides the audit trail via the
    # response; the structured log keeps the runtime-side view.
    LOGGER.info(
        "chat turn model resolved",
        extra={
            "request_id": request_id,
            "session_id": session.session_id,
            "model": resolved_model,
            "requested_model": body.model,
            "model_selected_by": selected_by,
        },
    )
    mark_session_turn(session.session_id, body.message)
    if body.remediation_intent:
        # SPEC-078 R-1: an opt-in remediation-intent turn drives the delivered
        # diagnose → propose → stage composition in-process. Fail closed on an
        # unknown or diagnosis-only profile *before* any fan-out (mirrors
        # /remediate). The route binds no role and dispatches nothing: the
        # executor's single proposal parks on the existing HITL card
        # (staged_by_role="executor") for a distinct human approver, and the
        # narrative rides the existing AgentChatResponse frame (no agent_role).
        profile = (
            get_profile(body.remediation_profile)
            if body.remediation_profile
            else None
        )
        if profile is None:
            raise HTTPException(
                status_code=422,
                detail=f"unknown diagnosis profile: {body.remediation_profile}",
            )
        if profile.remediation_shape is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"profile {body.remediation_profile} is diagnosis-only: it "
                    "declares no remediation to stage"
                ),
            )
        try:
            result = await run_conversational_remediation(
                get_runtime_kernel(),
                profile=profile,
                goal=body.message,
                session_id=session.session_id,
                user_name=user_id,
                bearer_token=_bearer_token(authorization),
                model_id=resolved_model, request_id=request_id,
            )
        except FreeFormStepRejected as exc:
            # SPEC-081 R-1: a free-form step that violates the guardrail package
            # fails closed — the WHOLE plan is refused with ZERO parks and ZERO
            # dispatch (never a silent declared-step fallback). Surface it as a
            # bounded 422 (mirroring the diagnosis-only fail-closed above), so a
            # refused plan is a clean client answer, never an uncaught 500.
            # SPEC-082 R-4 (Option C): log the machine-readable refusal code at
            # this boundary so a refused free-form plan is observable in logs
            # without widening the client-facing 422 detail. The code rides the
            # message (printf-style), not extra=: configure_logging() installs
            # basicConfig's default formatter, which renders only the message and
            # drops LogRecord extras, so an extra-only refusal_code is invisible
            # in the very logs this boundary is meant to make it observable in.
            LOGGER.warning(
                "free-form remediation plan refused: code=%s session_id=%s "
                "request_id=%s",
                exc.code,
                session.session_id,
                request_id,
            )
            raise HTTPException(
                status_code=422,
                detail=f"remediation plan refused: {exc.code}",
            )
        return AgentChatResponse(
            session_id=session.session_id,
            request_id=request_id,
            status="partial" if (result.diagnosis.budget_limited
                                 or result.staging_reply.confirmation_request
                                 or result.clarification_request
                                 or result.staging_reply.authorization_required) else "ok",
            authorization_required=result.staging_reply.authorization_required,
            content=result.narrative,
            model=getattr(result.staging_reply, "effective_model", None)
            or resolved_model,
        )
    reply = await get_runtime_kernel().reply_text(
        message=body.message,
        session_id=session.session_id,
        user_name=user_id,
        bearer_token=_bearer_token(authorization),
        response_schema=body.response_schema,
        model_id=resolved_model,
        read_only=body.read_only,
        routing_allowed=routing_allowed,
    )
    content, structured_output = reply
    # SPEC-071 R-2: surface the model that actually served the turn — the
    # routed candidate when the router fired, else the resolved model.
    effective_model = getattr(reply, "effective_model", None) or resolved_model
    return AgentChatResponse(
        session_id=session.session_id,
        request_id=request_id,
        authorization_required=getattr(reply, "authorization_required", None),
        status="partial" if getattr(reply, "authorization_required", None) else "ok",
        content=content,
        structured_output=structured_output,
        model=effective_model,
    )


@router.post("/diagnose", response_model=AgentChatResponse)
async def diagnose(
    body: AgentDiagnoseRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> AgentChatResponse:
    """Operator-invoked bounded read-only diagnosis (SPEC-076 R-7).

    The phase-5 trigger: a human operator names a declared runbook ``profile``
    and a ``goal``; this runs **one** bounded read-only orchestration
    (``run_bounded_diagnosis``) and returns the synthesized diagnosis. It is the
    *only* entry that reaches the orchestration frame, and the frame inside the
    loop is the *only* role-binder (SPEC-073/074/075 R-5) — this route binds no
    ``agent_role`` itself and the request body carries none.

    The diagnosis surfaces through the **existing** ``AgentChatResponse`` (a
    normal assistant turn), so no new frame is added (OQ-5) and
    ``agent-stream-event``/``execution-request`` stay byte-unchanged. A
    budget-limited partial diagnosis (R-1 fail-closed) reports ``status="partial"``;
    the member provenance rides the SPEC-025 evidence / SPEC-075 audit record
    (R-6), never the response frame. The loop is read-only and cannot mutate: a
    profile that declares a remediation is *staged* separately by an executor
    onto the existing HITL card (R-4) — never dispatched here.
    """
    user_id = _user_id(x_user_id)
    request_id = x_request_id or "untracked"
    record_chat_request()
    # Fail closed on an unknown profile: never coerce to a wider runbook.
    profile = get_profile(body.profile)
    if profile is None:
        raise HTTPException(
            status_code=422,
            detail=f"unknown diagnosis profile: {body.profile}",
        )
    requester = await _verified_requester(authorization, user_id)
    session = ensure_session(
        body.session_id, user_id, **({"requester": requester} if requester else {})
    )
    await _reject_if_parked(session.session_id, session.model)
    resolved_model, _selected_by = _resolve_model(
        body.model, session.model, get_runtime_kernel().routing_available()
    )
    goal = body.goal
    if body.incident_id:
        # Anchor the goal on an existing incident record (spec R-7). The anchor
        # is context only — never a wire role, never a widening of the read.
        goal = f"{goal} (incident {body.incident_id})"
    LOGGER.info(
        "bounded diagnosis started",
        extra={
            "request_id": request_id,
            "session_id": session.session_id,
            "profile": profile.name,
            "model": resolved_model,
            "incident_id": body.incident_id,
        },
    )
    mark_session_turn(session.session_id, goal)
    result = await run_bounded_diagnosis(
        get_runtime_kernel(),
        profile=profile,
        goal=goal,
        session_id=session.session_id,
        user_name=user_id,
        bearer_token=_bearer_token(authorization),
        model_id=resolved_model,
    )
    return AgentChatResponse(
        session_id=session.session_id,
        request_id=request_id,
        status="partial" if result.budget_limited else "ok",
        content=result.diagnosis,
        model=resolved_model,
    )


@router.post("/remediate", response_model=AgentChatResponse)
async def remediate(
    body: RemediateRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> AgentChatResponse:
    """Operator-initiated diagnose→act bridge (SPEC-077 R-1).

    The **production trigger** that reaches the delivered-but-unwired
    ``stage_remediation(...)``: a human operator who has already run and read a
    bounded diagnosis (``POST /api/v2/diagnose``) asks the platform to *stage* a
    proposed remediation from it. Per OQ-2 (ratified **request-carried**) the
    ``goal`` + ``diagnosis`` ride the request — the bounded fan-out is **not**
    re-run and nothing new is persisted. ``stage_remediation`` binds
    ``AgentRole.EXECUTOR`` for **one** ``read_only=False`` turn on
    ``{session_id}::orch::staging`` over the *same* delegated token and lets the
    executor's full toolkit *propose* the single mutating call, which the kernel
    parks as the **existing** SPEC-020/030/031 confirmation card labelled
    ``staged_by_role="executor"`` for a **distinct human** approver.

    This route binds no role, carries none in the body (R-6), and dispatches
    **nothing** — the signed at-most-one-dispatch worker (SPEC-037/038/063) alone
    dispatches an approved proposal and the SPEC-030 self-approval block fires
    unchanged (the stager can never be the approver). The proposal surfaces
    through the **existing** ``AgentChatResponse`` + SPEC-031 card frame, so no
    new frame is added and ``agent-stream-event``/``execution-request`` stay
    byte-unchanged (R-6). Like ``/diagnose``, this is not a streaming route: the
    parked card rides the confirmation registry, never the response body.
    """
    user_id = _user_id(x_user_id)
    request_id = x_request_id or "untracked"
    record_chat_request()
    # Fail closed on an unknown profile: never coerce to a wider runbook
    # (mirrors /diagnose). Checked before any session or executor turn is opened.
    profile = get_profile(body.profile)
    if profile is None:
        raise HTTPException(
            status_code=422,
            detail=f"unknown diagnosis profile: {body.profile}",
        )
    # R-2 fail closed on a diagnosis-only profile: a profile with no declared
    # remediation_shape has nothing to stage, so refuse it here rather than
    # opening an executor turn (the delivered ValueError guard inside
    # stage_remediation stays as the inner backstop). The trigger must never
    # widen a read-only runbook into a mutation to "finish" it.
    if profile.remediation_shape is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"profile {body.profile} is diagnosis-only: it declares no "
                "remediation to stage"
            ),
        )
    requester = await _verified_requester(authorization, user_id)
    session = ensure_session(
        body.session_id, user_id, **({"requester": requester} if requester else {})
    )
    await _reject_if_parked(session.session_id, session.model)
    resolved_model, _selected_by = _resolve_model(
        body.model, session.model, get_runtime_kernel().routing_available()
    )
    LOGGER.info(
        "remediation staging started",
        extra={
            "request_id": request_id,
            "session_id": session.session_id,
            "profile": profile.name,
            "model": resolved_model,
        },
    )
    mark_session_turn(session.session_id, body.goal)
    # The delivered mechanism binds EXECUTOR internally, parks the proposed
    # mutating call, and returns the staging turn's BlockingReply unchanged.
    reply = await stage_remediation(
        get_runtime_kernel(),
        profile=profile,
        goal=body.goal,
        diagnosis=body.diagnosis,
        session_id=session.session_id,
        user_name=user_id,
        bearer_token=_bearer_token(authorization),
        model_id=resolved_model,
    )
    content, structured_output = reply
    # SPEC-071 R-2: surface the model that actually served the staging turn —
    # the routed candidate when the router fired, else the resolved model.
    effective_model = getattr(reply, "effective_model", None) or resolved_model
    return AgentChatResponse(
        session_id=session.session_id,
        request_id=request_id,
        authorization_required=getattr(reply, "authorization_required", None),
        status="partial" if (getattr(reply, "authorization_required", None)
                             or getattr(reply, "confirmation_request", None)) else "ok",
        content=content,
        structured_output=structured_output,
        model=effective_model,
    )


@router.get("/chat/stream")
async def chat_stream(
    message: str,
    session_id: str | None = None,
    # SPEC-024 R-3: per-turn model selection, resolved request > pinned >
    # default; unknown ids fail closed with 422 before headers go out.
    model: str | None = None,
    # SPEC-023 R-4: voice-readiness parity with POST /chat's body field —
    # modality is metadata only and never changes policy or HITL outcomes.
    input_modality: Literal["text", "voice"] = "text",
    # SPEC-078 R-1: the opt-in conversational-remediation affordance mirrors
    # POST /chat's body flag on the SSE query surface. Defaults off, so an unset
    # turn streams the unscoped single-agent path byte-identically. The reused
    # deny-by-default remediate:stage policy gate rides the platform-gateway
    # (Stage 3), exactly as it does for POST /api/v2/remediate.
    remediation_intent: bool = False,
    remediation_profile: str | None = None,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> StreamingResponse:
    user_id = _user_id(x_user_id)
    request_id = x_request_id or "untracked"
    record_chat_request()
    requester = await _verified_requester(authorization, user_id)
    session = ensure_session(session_id, user_id, **({"requester": requester} if requester else {}))
    await _reject_if_parked(session.session_id, session.model)
    resolved_model, selected_by = _resolve_model(
        model, session.model, get_runtime_kernel().routing_available()
    )
    # SPEC-071 R-2: pin only an explicit request (see ``chat``); routing arms
    # for default-resolved turns and the routed model rides the message_end
    # frame's existing ``model`` field (no schema change). SPEC-072 R-2: an
    # explicit "auto" pins the sentinel so a later model-less turn re-arms.
    if model:
        pin_session_model(
            session.session_id,
            RESERVED_AUTO_MODEL_ID
            if model == RESERVED_AUTO_MODEL_ID
            else resolved_model,
        )
    routing_allowed = selected_by in _ROUTING_SELECTED_BY
    LOGGER.info(
        "chat stream model resolved",
        extra={
            "request_id": request_id,
            "session_id": session.session_id,
            "model": resolved_model,
            "requested_model": model,
            "model_selected_by": selected_by,
        },
    )
    mark_session_turn(session.session_id, message)
    bearer_token = _bearer_token(authorization)

    if remediation_intent:
        # SPEC-078 R-1: fail closed on an unknown or diagnosis-only profile
        # *before* headers go out (mirrors the unknown-model 422 above and POST
        # /chat), so the SSE branch never starts a stream it must abort mid-flight.
        profile = (
            get_profile(remediation_profile) if remediation_profile else None
        )
        if profile is None:
            raise HTTPException(
                status_code=422,
                detail=f"unknown diagnosis profile: {remediation_profile}",
            )
        if profile.remediation_shape is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"profile {remediation_profile} is diagnosis-only: it "
                    "declares no remediation to stage"
                ),
            )

        async def _remediation_events() -> AsyncIterator[str]:
            # The composition runs the delivered blocking diagnose → propose →
            # stage pair verbatim (parking the single proposal through the
            # ConfirmationCoordinator, staged_by_role="executor"), then projects
            # the diagnosis narrative through the existing TurnStreamer seam as
            # the one session stream (single-voice, R-5). No new frame: the
            # message_start/delta/end projection is contract-conformant and the
            # parked card rides the existing SPEC-031 registry + approval inbox,
            # exactly as POST /api/v2/remediate does.
            try:
                result = await run_conversational_remediation(
                    get_runtime_kernel(),
                    profile=profile,
                    goal=message,
                    session_id=session.session_id,
                    user_name=user_id,
                    bearer_token=bearer_token,
                    model_id=resolved_model, request_id=request_id,
                )
            except FreeFormStepRejected:
                # SPEC-081 R-1 fail-closed: the plan is refused with ZERO parks.
                # The stream has already opened, so project a bounded refusal
                # narrative (the abort-path precedent) rather than aborting
                # mid-flight with an uncaught exception on the wire.
                async for chunk in get_runtime_kernel().fallback_stream(
                    request_id, session.session_id, PLAN_REFUSED_NARRATIVE
                ):
                    event = _normalize_stream_event(
                        chunk, session.session_id, request_id
                    )
                    yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
                return
            async for frame in _project_remediation_result(
                get_runtime_kernel(),
                result,
                request_id,
                session.session_id,
                resolved_model,
            ):
                yield frame

        return StreamingResponse(
            _remediation_events(), media_type="text/event-stream"
        )

    async def _events() -> AsyncIterator[str]:
        async for chunk in get_runtime_kernel().stream_events(
            message=message,
            request_id=request_id,
            session_id=session.session_id,
            user_name=user_id,
            bearer_token=bearer_token,
            model_id=resolved_model,
            routing_allowed=routing_allowed,
        ):
            event = _normalize_stream_event(chunk, session.session_id, request_id)
            yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"

    return StreamingResponse(_events(), media_type="text/event-stream")


@router.post("/chat/confirm")
async def chat_confirm(
    body: AgentChatConfirmRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> StreamingResponse:
    """Answer a parked kernel confirmation and stream the resumed turn.

    SPEC-020 R-2, relaxed by SPEC-030 R-3: who may decide is enforced by
    the platform-gateway approval-tier bridge before the decision is
    proxied, so the session lookup no longer asserts ownership — a
    tier_2 approver legitimately confirms a session they do not own.
    Registry errors still map to 404/410, and the entry is claimed
    before any headers go out, so a duplicate confirm fails closed with
    404 instead of double-resuming the parked batch.
    """
    user_id = _user_id(x_user_id)
    request_id = x_request_id or "untracked"
    kernel = get_runtime_kernel()
    try:
        session = get_session(body.session_id)
    except HTTPException as exc:
        # SPEC-087 R-2: a TTL-evicted session can leave a durable pending
        # orphan; past its TTL the confirm answers 410 (an outcome), not an
        # opaque 404. Verify the requester first — the reconciliation is a
        # decision-path answer, not an unauthenticated probe. Unknown
        # sessions/ids keep the anti-enumeration 404.
        if exc.status_code != 404:
            raise
        await _verified_requester(authorization, user_id)
        _reconcile_orphaned_confirmation(
            body.session_id,
            body.confirm_id,
            kernel.settings.hitl_confirm_timeout,
        )
        raise
    await _verified_requester(authorization, user_id)
    registry = get_confirmation_registry()
    candidate = registry.peek_parked(session.session_id)
    if (
        candidate is not None and candidate.confirm_id == body.confirm_id
        and body.decision == "approve"
        and candidate.requires_recipient_acknowledgment()
        and not body.recipient_warning_acknowledged
    ):
        raise HTTPException(status_code=422, detail="recipient warning acknowledgment required")
    try:
        pending = registry.claim(
            session.session_id,
            body.confirm_id,
            kernel.settings.hitl_confirm_timeout,
        )
    except ConfirmationExpired:
        try:
            # Same ladder as the resume below: the interrupt must reach the
            # agent that parked the reply, not a rebuild on the default.
            expire_model, expire_selected_by = _resolve_model(
                None, session.model, kernel.routing_available()
            )
            await kernel.expire_confirmation(
                session.session_id,
                body.confirm_id,
                expire_model,
                expire_selected_by in _ROUTING_SELECTED_BY,
            )
        except ConfirmationNotFound:
            # A concurrent request already closed the expired entry.
            pass
        raise HTTPException(
            status_code=410, detail="confirmation expired"
        ) from None
    except ConfirmationNotFound:
        # SPEC-031 R-4: a record that already resolved answers with its
        # outcome (stale tab, racing approver) instead of an opaque 404;
        # genuinely unknown ids stay 404 for anti-enumeration.
        record = _resolved_record(session.session_id, body.confirm_id)
        if record is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "already_resolved",
                    "status": record["status"],
                    "decider_user_id": record["decider_user_id"],
                    "decision": record["decision"],
                    "decided_at": record["decided_at"],
                },
            ) from None
        # SPEC-087 R-2: a past-TTL pending record whose registry entry is
        # gone reconciles to 410 expired; within-TTL misses keep the 404.
        _reconcile_orphaned_confirmation(
            session.session_id,
            body.confirm_id,
            kernel.settings.hitl_confirm_timeout,
        )
        raise HTTPException(
            status_code=404, detail="confirmation not found"
        ) from None

    # SPEC-031 R-4: persist the outcome at claim time — the claim is
    # single-flight and the decision irrevocable once claimed, so racing
    # approvers answering while the resumed turn still streams get the
    # structured 409 above instead of an opaque 404. The resume's
    # ``finally`` write remains as an idempotent safety net.
    _persist_claimed_outcome(
        session.session_id, body.confirm_id, body.decision, user_id
    )

    async def _events() -> AsyncIterator[str]:
        # SPEC-071 R-2: the resumed turn reuses the parked turn's routing
        # posture — a default-resolved park (null session pin) resolves to
        # ``default`` again, so ``routing_allowed`` matches and ``ensure_agent``
        # hits the same cached (router-armed) agent; the router then replays its
        # stored ``middle_context[reply_id]`` choice instead of re-routing.
        resume_model, resume_selected_by = _resolve_model(
            None, session.model, kernel.routing_available()
        )
        # SPEC-081 R-2: hold the resume's terminal frame. When the just-executed
        # park was a plan step whose declared post-condition a fresh re-diagnosis
        # confirms, step k+1's freshly-staged card REPLACES it as the terminal
        # frame (the same card-as-terminal posture as the conversational SSE path
        # and the in-resume re-park); on divergence the deterministic re-plan
        # clarification card replaces it instead. A non-plan session, a denial,
        # or the final step yields the buffered frame unchanged (byte-identical
        # to v0.62.x).
        terminal_event: AgentStreamEvent | None = None
        plan_resume_failed = False
        # Capture the existing ephemeral requester token before resume cleanup
        # erases it. Free-form discovery must never borrow the approver's token.
        chain_owner_token = pending.requester_delegated_token
        async for chunk in kernel.resume_confirmation(
            session_id=session.session_id,
            pending=pending,
            decision=body.decision,
            user_name=user_id,
            request_id=request_id,
            bearer_token=_bearer_token(authorization),
            # SPEC-024 R-3: the resumed stream stays on the model that
            # parked it; a stale pin (evicted by discovery refresh or
            # key revocation) degrades to the default like other turns
            # instead of raising UnknownModelError mid-resume.
            model_id=resume_model,
            # SPEC-054 R-2: a card the resumed turn parks is owned by the
            # SESSION OWNER (the original requester), not this approver,
            # so a tier_2 approver can decide the next unbound per-action
            # card instead of tripping the self-approval block.
            owner_user_name=session.user_id,
            routing_allowed=resume_selected_by in _ROUTING_SELECTED_BY,
        ):
            if pending.plan_id and chunk.get("type") == "error":
                plan_resume_failed = True
                terminal_event = None
            if chunk.get("event") in ("message_end", "reply_end"):
                if plan_resume_failed:
                    continue
                if pending.plan_id and chunk.get("event") == "reply_end":
                    chunk = {**chunk, "event": "message_end"}
                terminal_event = _normalize_stream_event(
                    chunk, session.session_id, request_id
                )
                continue
            event = _normalize_stream_event(
                chunk, session.session_id, request_id
            )
            yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
        # SPEC-081 R-2: chain the next plan step in the SAME resumed stream, only
        # when the resume ended normally (a buffered terminal frame — a natural
        # in-resume re-park ends without one and is never chained over). The chain
        # re-diagnoses the post-execution state, confirms step k's post-condition,
        # and stages step k+1 as a fresh park; it dispatches nothing (composition
        # carries no authority, ADR-0011). Knob-off / single-proposal / non-plan
        # sessions correlate to no active plan and chain nothing.
        if terminal_event is not None:
            from agent_service.services.hitl_confirmations import PLAN_REGISTRY
            active_plan = PLAN_REGISTRY.get(session.session_id)
            chain_token = (chain_owner_token if active_plan is not None
                           and active_plan.plan.source == "freeform"
                           else _bearer_token(authorization))
            chain = await chain_next_plan_step(
                kernel,
                session_id=session.session_id,
                user_name=session.user_id,
                bearer_token=chain_token,
                model_id=resume_model,
                executed_confirm_id=pending.confirm_id,
                decision=body.decision, request_id=request_id,
            )
            # A "staged" outcome carries step k+1's confirmation card; a "replan"
            # outcome carries the deterministic re-plan clarification card. Either
            # replaces the buffered terminal frame (card-as-terminal).
            if chain.frame is not None:
                event = _normalize_stream_event(
                    chain.frame, session.session_id, request_id
                )
                yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
                return
        if terminal_event is not None:
            yield f"data: {terminal_event.model_dump_json(exclude_none=True)}\n\n"

    return StreamingResponse(_events(), media_type="text/event-stream")


@router.post("/sessions/{session_id}/clarification/answer")
async def answer_clarification(
    session_id: str,
    body: AgentClarificationAnswerRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> StreamingResponse:
    """Answer a parked read-only clarification and stream the resumed turn.

    SPEC-080 R-4: the sibling to ``chat_confirm`` for the clarification park
    kind. The session OWNER answers in-line (OQ-5) — there is no approver and no
    approval-tier bridge — so the session lookup asserts ownership. The answer is
    validated against the parked questions BEFORE the single-flight claim (a bad
    answer never consumes the claim, so the park stays answerable for a corrected
    retry); a duplicate/stale answer fails closed with the structured
    ``already_resolved`` 409 (the SPEC-031 R-4 posture). The resumed turn re-drives
    the SAME assistant turn (SPEC-025 R-1) and mutates nothing on its own: AskUser
    is read-only (R-2).
    """
    user_id = _user_id(x_user_id)
    request_id = x_request_id or "untracked"
    session = get_session(session_id, user_id)
    kernel = get_runtime_kernel()
    await _verified_requester(authorization, user_id)
    registry = get_confirmation_registry()
    # Peek (never claim) to check the park kind and validate the answers, so a
    # mis-routed or malformed answer leaves the park intact for the right
    # endpoint / a corrected retry. A replica that did not park (candidate None)
    # skips the pre-checks; ``claim`` below raises the authoritative error.
    candidate = registry.peek_parked(session.session_id)
    if candidate is not None and candidate.confirm_id == body.clarification_id:
        if candidate.park_kind != "clarification":
            raise HTTPException(
                status_code=409,
                detail="confirmation pending: this park is a tool confirmation; "
                "answer it via the confirmation endpoint",
            )
        _validate_clarification_answers(candidate.questions, body.answers)
    from agent_service.services.hitl_confirmations import PLAN_REGISTRY

    review_plan = PLAN_REGISTRY.get(session.session_id)
    is_review = (
        review_plan is not None
        and review_plan.review_confirm_id == body.clarification_id
    )
    # Validate advisory choices before claiming, so malformed retries do not
    # consume the proposal. A lost synthetic cursor cannot resume an SDK turn.
    review_choice = _plan_review_choice(body.answers) if is_review else None
    if (candidate is not None and candidate.confirm_id == body.clarification_id
            and not candidate.reply_id and not is_review
            and not (review_plan and review_plan.replan_confirm_id == body.clarification_id)):
        raise HTTPException(status_code=409, detail="plan context is no longer available")
    try:
        pending = registry.claim(
            session.session_id,
            body.clarification_id,
            kernel.settings.hitl_confirm_timeout,
        )
    except ConfirmationExpired:
        try:
            expire_model, expire_selected_by = _resolve_model(
                None, session.model, kernel.routing_available()
            )
            await kernel.expire_confirmation(
                session.session_id,
                body.clarification_id,
                expire_model,
                expire_selected_by in _ROUTING_SELECTED_BY,
            )
        except ConfirmationNotFound:
            pass
        raise HTTPException(
            status_code=410, detail="clarification expired"
        ) from None
    except ConfirmationNotFound:
        # SPEC-031 R-4 posture: a clarification that already resolved answers
        # with its outcome (stale tab, racing retry) instead of an opaque 404;
        # genuinely unknown ids stay 404 for anti-enumeration.
        record = _resolved_record(session.session_id, body.clarification_id)
        if record is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "already_resolved",
                    "status": record["status"],
                    "decider_user_id": record["decider_user_id"],
                    "decision": record["decision"],
                    "decided_at": record["decided_at"],
                },
            ) from None
        raise HTTPException(
            status_code=404, detail="clarification not found"
        ) from None

    answers = [answer.model_dump(exclude_none=True) for answer in body.answers]
    # SPEC-031 R-4: persist the ``answered`` outcome at claim time so a racing
    # second answer during the resumed stream gets the structured 409 above;
    # the resume's ``finally`` write remains an idempotent safety net.
    _persist_claimed_outcome(
        session.session_id, body.clarification_id, "answer", user_id,
        status="answered",
    )

    # SPEC-081 R-2: a re-plan clarification (parked deterministically when a plan
    # step's post-condition diverged) is answered through this endpoint like any
    # clarification, but it RESUMES differently: it carries no parked ``AskUser``
    # tool call, so it never re-drives an agent turn. It recomposes a NEW plan id
    # from the owner's revision (fresh diagnosis + fresh per-step gates) or stops.
    # Correlate it to the diverged plan off the in-process PLAN_REGISTRY — a
    # genuine agent clarification never matches, so it keeps the resume path.
    diverged_plan = PLAN_REGISTRY.get(session.session_id)
    is_replan = (
        diverged_plan is not None
        and diverged_plan.diverged
        and diverged_plan.replan_confirm_id == body.clarification_id
    )

    async def _plan_review_events(resume_model: str | None) -> AsyncIterator[str]:
        try:
            event = _normalize_stream_event({
                "type": "clarification_result", "clarification_id": pending.confirm_id,
                "status": "answered", "answers": answers,
            }, session.session_id, request_id)
            yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
            choice, revision = review_choice
            if choice == "continue":
                result = await stage_reviewed_plan(
                    kernel, session_id=session.session_id,
                    review_confirm_id=pending.confirm_id, user_name=user_id,
                    bearer_token=_bearer_token(authorization), model_id=resume_model,
                )
            else:
                registry.resolve(session.session_id, pending.confirm_id)
                PLAN_REGISTRY.clear(
                    session.session_id, outcome="aborted" if choice == "abort" else "superseded",
                )
                if choice == "abort":
                    async for chunk in kernel.fallback_stream(
                        request_id, session.session_id, "Plan aborted. No step was staged."
                    ):
                        event = _normalize_stream_event(chunk, session.session_id, request_id)
                        yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
                    return
                # Revision/reordering is a new proposal with a new id and a new
                # review, even if it composes down to a single step. Never stage
                # a model-rewritten plan without showing it to the owner first.
                try:
                    result = await run_conversational_remediation(
                        kernel, profile=review_plan.profile,
                        goal=f"{review_plan.goal}\n\nPlan revision/reordering: {revision}",
                        session_id=session.session_id, user_name=user_id,
                        bearer_token=_bearer_token(authorization), model_id=resume_model,
                        require_plan_review=True, prior_plan=review_plan.plan,
                        request_id=request_id,
                    )
                except FreeFormStepRejected:
                    # SPEC-081 R-1 fail-closed: a refused revision/reorder
                    # re-plan projects the same bounded refusal narrative as the
                    # other stream boundaries, never the generic error. Nothing
                    # stages (the `finally` clears the review plan at step 0).
                    async for chunk in kernel.fallback_stream(
                        request_id, session.session_id, PLAN_REFUSED_NARRATIVE
                    ):
                        event = _normalize_stream_event(
                            chunk, session.session_id, request_id
                        )
                        yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
                    return
            async for frame in _project_remediation_result(
                kernel, result, request_id, session.session_id, resume_model
            ):
                yield frame
        except Exception:
            event = _normalize_stream_event({
                "type": "error",
                "message": "Plan review could not continue. Start a new remediation turn.",
            }, session.session_id, request_id)
            yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
        finally:
            registry.resolve(session.session_id, pending.confirm_id)
            if (PLAN_REGISTRY.get(session.session_id) is review_plan
                    and review_plan.parked_step_index == 0):
                PLAN_REGISTRY.clear(session.session_id, outcome="failed")

    async def _replan_events(
        resume_model: str | None,
    ) -> AsyncIterator[str]:
        # Mirror the clarification resume's opening frame so the client sees the
        # answer registered, then free the one-per-session slot BEFORE composing
        # so the new plan's step-1 park can register (R-2 one-park guard).
        result_frame = {
            "type": "clarification_result",
            "clarification_id": pending.confirm_id,
            "status": "answered",
            "answers": answers,
            "request_id": request_id,
            "session_id": session.session_id,
        }
        event = _normalize_stream_event(
            result_frame, session.session_id, request_id
        )
        yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
        registry.resolve(session.session_id, pending.confirm_id)
        choice, revision = _replan_choice(answers)
        plan = PLAN_REGISTRY.get(session.session_id)
        if choice == "stop" or plan is None:
            # Abort: clear plan state; nothing further stages (R-2/R-6).
            PLAN_REGISTRY.clear(session.session_id, outcome="aborted")
            async for chunk in kernel.fallback_stream(
                request_id, session.session_id, REPLAN_STOP_NARRATIVE
            ):
                stop_event = _normalize_stream_event(
                    chunk, session.session_id, request_id
                )
                yield f"data: {stop_event.model_dump_json(exclude_none=True)}\n\n"
            return
        # Accepted revision: recompose a NEW plan id from the owner's revised
        # direction, superseding the diverged plan. This reuses the fresh-turn
        # composition verbatim (it arms its own turn context from the bearer
        # token), registers the new plan, and parks its step 1 as the terminal
        # card — a parked/approved step of the OLD plan is never edited in place.
        revised_goal = revision or plan.goal
        profile = plan.profile
        PLAN_REGISTRY.clear(session.session_id, outcome="superseded")
        try:
            result = await run_conversational_remediation(
                kernel,
                profile=profile,
                goal=revised_goal,
                session_id=session.session_id,
                user_name=user_id,
                bearer_token=_bearer_token(authorization),
                model_id=resume_model,
                prior_plan=plan.plan, request_id=request_id,
            )
        except FreeFormStepRejected:
            # SPEC-081 R-1 fail-closed: a refused re-plan projects the bounded
            # refusal narrative on the already-open stream, never a mid-flight
            # crash. Nothing stages (the diverged plan stays cleared).
            async for chunk in kernel.fallback_stream(
                request_id, session.session_id, PLAN_REFUSED_NARRATIVE
            ):
                event = _normalize_stream_event(
                    chunk, session.session_id, request_id
                )
                yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
            return
        async for frame in _project_remediation_result(
            kernel, result, request_id, session.session_id, resume_model
        ):
            yield frame

    async def _events() -> AsyncIterator[str]:
        # SPEC-071 R-2 / SPEC-024 R-3: the resumed turn reuses the parked turn's
        # routing posture and stays on the model that parked it, exactly as the
        # confirmation resume does.
        resume_model, resume_selected_by = _resolve_model(
            None, session.model, kernel.routing_available()
        )
        if is_review:
            async for frame in _plan_review_events(resume_model):
                yield frame
            return
        if is_replan:
            async for frame in _replan_events(resume_model):
                yield frame
            return
        async for chunk in kernel.resume_clarification(
            session_id=session.session_id,
            pending=pending,
            answers=answers,
            user_name=user_id,
            request_id=request_id,
            bearer_token=_bearer_token(authorization),
            model_id=resume_model,
            routing_allowed=resume_selected_by in _ROUTING_SELECTED_BY,
        ):
            event = _normalize_stream_event(
                chunk, session.session_id, request_id
            )
            yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"

    return StreamingResponse(_events(), media_type="text/event-stream")


def _plan_review_choice(answers: list[AgentClarificationAnswer]) -> tuple[str, str]:
    """Only an unambiguous Continue stages; Other always requests a revision."""
    if len(answers) != 1:
        raise HTTPException(status_code=422, detail="answer exactly one plan-review question")
    answer = answers[0]
    revision = (answer.other or "").strip()
    if answer.selected == ["Abort"] and not revision:
        return "abort", ""
    if answer.selected == ["Continue"] and not revision:
        return "continue", ""
    if not answer.selected and revision:
        return "revise", revision
    raise HTTPException(status_code=422, detail="choose Continue, Abort, or Other with revision instructions")


def _validate_clarification_answers(
    parked_questions: list[dict] | None,
    answers: list[AgentClarificationAnswer],
) -> None:
    """Validate an answer batch against the parked questions (SPEC-080 R-4).

    Every answer must name a question the agent actually parked, and every
    selected label must be one of that question's projected options; the
    free-text ``other`` is always allowed (the client's auto-"Other"
    affordance). A mismatch is a 422 — an answer that cannot be correlated to
    the park is rejected rather than silently resumed.
    """
    options_by_question: dict[str, set[str]] = {}
    for question in parked_questions or []:
        if not isinstance(question, dict):
            continue
        text = question.get("question")
        if not isinstance(text, str):
            continue
        options_by_question[text] = {
            option.get("label")
            for option in (question.get("options") or [])
            if isinstance(option, dict) and isinstance(option.get("label"), str)
        }
    for answer in answers:
        allowed = options_by_question.get(answer.question)
        if allowed is None:
            raise HTTPException(
                status_code=422,
                detail="answer names a question that was not asked: "
                f"{answer.question!r}",
            )
        unknown = [label for label in answer.selected if label not in allowed]
        if unknown:
            raise HTTPException(
                status_code=422,
                detail="answer selects unknown option(s) for "
                f"{answer.question!r}: {unknown}",
            )


@router.get("/chat/pending-confirmation")
async def get_pending_confirmation(
    session_id: str,
    x_user_id: str | None = Header(None),
) -> dict:
    """Parked-confirmation metadata for the approval bridge (SPEC-030 R-3).

    The platform-gateway confirm bridge reads the parked batch's policy
    action and the owner username before proxying a decision, so the
    tier checks (decider role, self-approval) run against authoritative
    state. No ownership assertion here — the gateway decides who may
    approve; unknown or unparked sessions 404.
    """
    _user_id(x_user_id)
    # Unknown session ids stay indistinguishable from unparked ones.
    get_session(session_id)
    pending = get_confirmation_registry().peek_parked(session_id)
    if pending is not None:
        from agent_service.services.hitl_confirmations import PLAN_REGISTRY

        plan = PLAN_REGISTRY.get(session_id)
        # Trusted internal metadata for the gateway's widening check when a
        # review answer is about to stage step 1. Never accept a client hint.
        reviewing = plan is not None and plan.review_confirm_id == pending.confirm_id
        return {
            "session_id": session_id,
            "confirm_id": pending.confirm_id,
            "owner_user_id": pending.user_id,
            "action": "remediate:stage" if reviewing else pending.highest_action(),
            **({"plan_id": pending.plan_id, "step_index": pending.step_index,
                "step_count": pending.step_count, "stage": pending.plan_stage}
               if pending.plan_id else {}),
            # SPEC-055 R-7: redact the live batch so this bridge stays
            # consistent with the durable-record branch below (redacted at
            # park time). The gateway tier check reads only ``action`` +
            # ``owner_user_id``, never the parameters.
            "pending_calls": redact_pending_calls(
                pending, pending.pending_calls_payload()
            ),
        }
    # SPEC-031 R-1: the durable record answers the approval bridge when
    # the in-memory registry does not hold the park (a replica that did
    # not park it). Resume still requires the parking process; the bridge
    # only needs the authoritative metadata for its tier checks.
    record = CONFIRMATION_RECORD_STORE.load_pending_for_session(session_id)
    if record is None:
        raise HTTPException(
            status_code=404, detail="no pending confirmation"
        )
    return {
        "session_id": session_id,
        "confirm_id": record["confirm_id"],
        "owner_user_id": record["owner_user_id"],
        "action": record["action"],
        "pending_calls": record["pending_calls"],
        **({key: record[key] for key in ("plan_id", "step_index", "step_count")}
           if record.get("plan_id") else {}),
    }


def _persist_claimed_outcome(
    session_id: str,
    confirm_id: str,
    decision: str,
    decider_user_id: str,
    status: str | None = None,
) -> None:
    """Best-effort durable outcome write at claim time (SPEC-031 R-4).

    Mirrors the kernel's resolution write posture: a store failure only
    degrades the race response and persisted history, never the decision
    itself (the resumed stream still flows). ``status`` overrides the
    approve/deny mapping for a park kind with its own outcome vocabulary —
    SPEC-080 R-4 writes an answered clarification as ``answered``.
    """
    resolved_status = status or ("approved" if decision == "approve" else "denied")
    try:
        CONFIRMATION_RECORD_STORE.mark_resolved(
            session_id, confirm_id, resolved_status, decider_user_id, decision
        )
    except Exception as exc:
        LOGGER.warning(
            "confirmation record claim-time resolution failed for session %s: %s",
            session_id,
            exc,
        )


def _resolved_record(session_id: str, confirm_id: str) -> dict | None:
    """A durable record that already resolved (SPEC-031 R-4).

    ``None`` for unknown ids and for records still pending (a pending
    record without a registry entry cannot be resumed here; it keeps the
    404 posture of the confirm path instead of masquerading as decided).
    """
    try:
        record = CONFIRMATION_RECORD_STORE.load_record(session_id, confirm_id)
    except Exception as exc:
        LOGGER.warning(
            "confirmation record store unreadable for %s: %s",
            session_id,
            exc,
        )
        return None
    if record is None or record["status"] == "pending":
        return None
    return record


def _reconcile_orphaned_confirmation(
    session_id: str, confirm_id: str, timeout: float
) -> None:
    """SPEC-087 R-2: reconcile a past-TTL pending orphan on the confirm path.

    A durable pending record whose live entry is gone and whose TTL has
    elapsed is definitionally unconfirmable: close it claim-once (racing
    the inbox sweep to exactly one outcome) and answer 410 with the same
    expired detail the live-expiry branch uses. TTL alone is the authority
    — no registry/session consultation. The claim-once write is re-read
    afterwards: a racing approve that won the durable outcome answers the
    truthful structured 409 instead of a false "expired". Unknown ids,
    within-TTL records, and store failures keep the caller's existing 404
    posture.
    """
    try:
        record = CONFIRMATION_RECORD_STORE.load_record(session_id, confirm_id)
    except Exception as exc:
        LOGGER.warning(
            "confirmation record store unreadable for %s: %s",
            session_id,
            exc,
        )
        return
    if record is None or record["status"] != "pending":
        return
    try:
        parked = datetime.fromisoformat(
            str(record.get("parked_at") or "").replace("Z", "+00:00")
        )
    except ValueError:
        return
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=max(timeout, 0))
    if parked > cutoff:
        return
    try:
        CONFIRMATION_RECORD_STORE.mark_resolved(
            session_id, confirm_id, "expired", None, None
        )
    except Exception as exc:
        LOGGER.warning(
            "confirmation orphan reconciliation failed for %s/%s: %s",
            session_id,
            confirm_id,
            exc,
        )
        return
    # The write is claim-once: a racing within-TTL approve (owning replica
    # clock ahead of ours) may have won the durable outcome in the
    # claim→persist window. Re-read and answer the truthful outcome —
    # never a false "expired" over an approved record (v0.69.1 review M-1,
    # mirroring the memory sweep's post-write guard).
    try:
        record = CONFIRMATION_RECORD_STORE.load_record(session_id, confirm_id)
    except Exception:
        return
    if record is not None and record["status"] in ("approved", "denied"):
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "already_resolved",
                "status": record["status"],
                "decider_user_id": record["decider_user_id"],
                "decision": record["decision"],
                "decided_at": record["decided_at"],
            },
        )
    if record is None or record["status"] != "expired":
        return
    LOGGER.info(
        "confirmation reconciled: session=%s confirm=%s status=expired "
        "(past TTL, live entry gone)",
        session_id,
        confirm_id,
    )
    raise HTTPException(status_code=410, detail="confirmation expired")


_STREAM_EVENT_TYPES = frozenset(
    {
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
    }
)

_TOOL_RESULT_STATUSES = frozenset(
    {"success", "error", "denied", "approved", "expired", "interrupted", "answered"}
)

# v6 stream schema allows these risk levels on pending_calls entries.
_PENDING_CALL_RISK_LEVELS = frozenset({"read", "write", "admin"})

# v8 (SPEC-030 R-3): the policy action a parked call maps to, derived
# from its risk tier; the confirm bridge evaluates this action.
_PENDING_CALL_ACTIONS = frozenset({"tools:invoke", "tools:mutate"})

# v9 (SPEC-051 R-6): the card-level browser-flow headline fields the
# stream schema allows on a confirmation_request frame. Mirrors the
# kernel's FlowContext.summary() and the durable record's flow_summary.
# v10 (SPEC-053 R-2) adds ``flow_intent`` — the author-written gated-step
# intent the card renders as its lead decision line (display-only).
_FLOW_SUMMARY_FIELDS = (
    "skill_id",
    "origin",
    "title",
    "description",
    "flow_intent",
    "risk_class",
)


def _normalize_stream_event(
    raw: dict[str, object], session_id: str, request_id: str
) -> AgentStreamEvent:
    """Translate a kernel stream chunk into a contract-conformant event.

    tool_call / tool_result frames carry the evidence-panel payload
    (SPEC-011 R-1) and must pass through untouched; anything unrecognized
    still degrades to message_delta for safety.
    """
    event_type = str(raw.get("event", raw.get("type", "message_delta")))
    if event_type not in _STREAM_EVENT_TYPES:
        event_type = "message_delta"
    if event_type == "authorization_required":
        # Closed sibling projection: never carry approval fields, arbitrary
        # tool data, or provider error text into an authorization frame.
        return AgentStreamEvent(
            type="authorization_required", session_id=session_id, request_id=request_id,
            auth_challenge_id=(raw.get("auth_challenge_id")
                               if isinstance(raw.get("auth_challenge_id"), str) else None),
            target=raw.get("target") if isinstance(raw.get("target"), str) else None,
            expires_at=raw.get("expires_at") if isinstance(raw.get("expires_at"), str) else None,
        )
    return AgentStreamEvent(
        type=event_type,  # type: ignore[arg-type]
        session_id=session_id,
        request_id=request_id,
        delta=raw.get("delta") if isinstance(raw.get("delta"), str) else None,
        message=raw.get("message") if isinstance(raw.get("message"), str) else None,
        confirm_id=(
            raw.get("confirm_id")
            if isinstance(raw.get("confirm_id"), str)
            else None
        ),
        delivery_id=raw.get("delivery_id") if isinstance(raw.get("delivery_id"), str) else None,
        channel=raw.get("channel") if isinstance(raw.get("channel"), str) else None,
        expires_at=raw.get("expires_at") if isinstance(raw.get("expires_at"), str) else None,
        recipient=raw.get("recipient") if isinstance(raw.get("recipient"), str) else None,
        pending_calls=_coerce_pending_calls(raw.get("pending_calls")),
        # SPEC-051 R-6: the browser-flow headline rides confirmation_request
        # frames so the live operator card matches the durable record the
        # approver inbox renders; coerced to the contract fields or None.
        flow_summary=_coerce_flow_summary(raw.get("flow_summary")),
        # SPEC-054 R-1: the parked batch's declared kind rides the
        # confirmation_request frame so the live card and the durable record
        # agree without re-inferring from session state; coerced to the
        # contract enum or None (an absent/legacy kind renders today's card).
        approval_kind=(
            raw.get("approval_kind")
            if raw.get("approval_kind") in ("flow", "action")
            else None
        ),
        # SPEC-081 R-4: the multi-step remediation-plan correlation rides the
        # confirmation_request frame so the live chat card renders ``Step i of
        # N — <summary>`` exactly as the durable inbox record will; coerced to
        # the contract types or None (an absent/legacy plan renders a v14 card).
        plan_id=raw.get("plan_id") if isinstance(raw.get("plan_id"), str) else None,
        step_index=(
            raw.get("step_index")
            if isinstance(raw.get("step_index"), int)
            and not isinstance(raw.get("step_index"), bool)
            else None
        ),
        step_count=(
            raw.get("step_count")
            if isinstance(raw.get("step_count"), int)
            and not isinstance(raw.get("step_count"), bool)
            else None
        ),
        plan_summary=(
            raw.get("plan_summary")
            if isinstance(raw.get("plan_summary"), str)
            else None
        ),
        tool_name=raw.get("tool_name") if isinstance(raw.get("tool_name"), str) else None,
        call_id=raw.get("call_id") if isinstance(raw.get("call_id"), str) else None,
        parameters=(
            raw.get("parameters") if isinstance(raw.get("parameters"), dict) else None
        ),
        status=(
            raw.get("status")  # type: ignore[arg-type]
            if raw.get("status") in _TOOL_RESULT_STATUSES
            else None
        ),
        evidence=raw.get("evidence") if isinstance(raw.get("evidence"), dict) else None,
        data_summary=_coerce_data_summary(raw.get("data_summary")),
        # SPEC-024 R-3: message_end frames carry the serving model id.
        model=raw.get("model") if isinstance(raw.get("model"), str) else None,
        # Full tool payload (v5): already size-capped by the evidence
        # middleware, so pass it through untouched.
        data=raw.get("data"),
        error=raw.get("error") if isinstance(raw.get("error"), dict) else None,
        # SPEC-080 R-3: the read-only clarification park's correlator and its
        # projected questions / answers ride clarification_request /
        # clarification_result frames; coerced to the contract shape or None.
        clarification_id=(
            raw.get("clarification_id")
            if isinstance(raw.get("clarification_id"), str)
            else None
        ),
        questions=_coerce_questions(raw.get("questions")),
        answers=_coerce_answers(raw.get("answers")),
    )


# SPEC-081 R-2: the terminal narration for an owner who stops a diverged plan
# instead of accepting a re-plan. No further step stages; an already-executed
# step's effect remains in place (no cross-step rollback, R-3).
REPLAN_STOP_NARRATIVE = (
    "The remediation plan has been stopped. No further step was staged, and any "
    "already-executed step's effect remains in place. Start a new remediation "
    "turn to re-plan."
)

# SPEC-081 R-1: the terminal narration when a free-form step violates the R-1
# guardrail package and the WHOLE plan is refused (fail closed — ZERO parks, ZERO
# dispatch). Projected on the already-open SSE stream so a refused plan is a
# bounded narrative, never an uncaught mid-flight crash.
PLAN_REFUSED_NARRATIVE = (
    "I could not compose a safe remediation plan for this request: a proposed "
    "step was not admitted. Nothing was staged. Refine the request and try again."
)


async def _project_remediation_result(
    kernel,
    result,
    request_id: str,
    session_id: str,
    resolved_model: str | None,
) -> AsyncIterator[str]:
    """Project a ``ConversationalRemediationResult`` onto the SSE contract.

    SPEC-078 R-1 / SPEC-081 R-2: the single-voice diagnosis+proposal narrative
    rides the deterministic ``fallback_stream``, and the parked step card (if any)
    REPLACES the terminal ``message_end`` (card-as-terminal) so it renders on the
    owner's session and rides the SPEC-031 approval inbox. Shared by the fresh
    conversational remediation turn and the re-plan revision answer so both
    project identically. Never carries a dispatch handle or an ``agent_role``.
    """
    # SPEC-024 R-3 / SPEC-071 R-2: attribute the serving model on the terminal
    # frame, consistent with the unscoped stream_events path (rides the existing
    # ``model`` field — no schema change).
    serving_model = (
        getattr(result.staging_reply, "effective_model", None) or resolved_model
    )
    async for chunk in kernel.fallback_stream(
        request_id, session_id, result.narrative
    ):
        if chunk.get("event") == "message_end":
            if result.clarification_request:
                chunk = result.clarification_request
            elif result.staging_reply.confirmation_request:
                chunk = result.staging_reply.confirmation_request
            else:
                if result.staging_reply.authorization_required:
                    challenge = result.staging_reply.authorization_required.model_dump(mode="json")
                    auth_frame = {"type": "authorization_required",
                                  "auth_challenge_id": challenge.pop("challenge_id"),
                                  **challenge}
                    event = _normalize_stream_event(auth_frame, session_id, request_id)
                    yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
                chunk = {**chunk, "model": serving_model}
        event = _normalize_stream_event(chunk, session_id, request_id)
        yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"


def _replan_choice(answers: list[dict]) -> tuple[str, str | None]:
    """Map a re-plan clarification answer to ``("re-plan"|"stop", revision)``.

    SPEC-081 R-2: the owner picks the ``Re-plan`` option (optionally typing a
    revised direction in the free-text ``other``) or ``Stop``. Fail-safe: an
    empty/absent answer, an explicit ``Stop``, or an ambiguous answer aborts —
    the plan is never recomposed without a clear ``Re-plan`` choice.
    """
    if not answers or not isinstance(answers[0], dict):
        return ("stop", None)
    first = answers[0]
    selected = first.get("selected") or []
    other = first.get("other")
    revision = other.strip() if isinstance(other, str) and other.strip() else None
    labels = [str(label).lower() for label in selected]
    if any("stop" in label for label in labels):
        return ("stop", None)
    if any("re-plan" in label for label in labels) or revision is not None:
        return ("re-plan", revision)
    return ("stop", None)


def _coerce_data_summary(value: object) -> dict[str, object] | None:
    """The contract requires an object; wrap non-object summaries safely."""
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    return {"value": value}


# SPEC-080 R-3/R-6: the wire bounds of a projected clarification question,
# mirroring agentscope ``AskUserParams`` minus the deferred ``preview`` field.
_CLARIFICATION_HEADER_MAX = 12
_CLARIFICATION_OPTIONS_MIN = 2
_CLARIFICATION_OPTIONS_MAX = 4


def _coerce_questions(value: object) -> list[dict[str, object]] | None:
    """Keep a clarification_request question batch schema-conformant (R-3).

    A platform-owned projection: only the contract fields survive, an option
    keeps ``label``/``description`` (never the deferred ``preview``), and a
    malformed question is dropped rather than passed through. Returns ``None``
    for a non-list so the field is omitted on every other frame type.
    """
    if not isinstance(value, list):
        return None
    questions: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        question = item.get("question")
        header = item.get("header")
        raw_options = item.get("options")
        if not isinstance(question, str) or not isinstance(header, str):
            continue
        if not isinstance(raw_options, list):
            continue
        options: list[dict[str, object]] = []
        for option in raw_options:
            if not isinstance(option, dict):
                continue
            label = option.get("label")
            description = option.get("description")
            if not isinstance(label, str) or not isinstance(description, str):
                continue
            options.append({"label": label, "description": description})
        if not (_CLARIFICATION_OPTIONS_MIN <= len(options) <= _CLARIFICATION_OPTIONS_MAX):
            continue
        entry: dict[str, object] = {
            "question": question,
            "header": header[:_CLARIFICATION_HEADER_MAX],
            "options": options,
        }
        context = item.get("context")
        if isinstance(context, str) and context:
            entry["context"] = context
        entry["multi_select"] = bool(item.get("multi_select", False))
        questions.append(entry)
    return questions or None


def _coerce_answers(value: object) -> list[dict[str, object]] | None:
    """Keep a clarification_result answer batch schema-conformant (R-3).

    Each answer carries the verbatim ``question``, the ``selected`` labels and
    the optional ``other`` free text (the auto-Other affordance). A malformed
    entry is dropped; ``None`` omits the field on every other frame type.
    """
    if not isinstance(value, list):
        return None
    answers: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        question = item.get("question")
        if not isinstance(question, str):
            continue
        raw_selected = item.get("selected")
        selected = (
            [label for label in raw_selected if isinstance(label, str)]
            if isinstance(raw_selected, list)
            else []
        )
        entry: dict[str, object] = {"question": question, "selected": selected}
        other = item.get("other")
        if isinstance(other, str) and other:
            entry["other"] = other
        answers.append(entry)
    return answers or None


def _coerce_pending_calls(value: object) -> list[dict[str, object]] | None:
    """Keep confirmation_request batches schema-conformant (SPEC-020 R-1)."""
    if not isinstance(value, list):
        return None
    calls: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        call_id = item.get("call_id")
        tool_name = item.get("tool_name")
        parameters = item.get("parameters")
        entry: dict[str, object] = {
            "call_id": call_id if isinstance(call_id, str) else "",
            "tool_name": tool_name if isinstance(tool_name, str) else "",
            "parameters": (
                parameters if isinstance(parameters, dict) else {}
            ),
        }
        # v6 (SPEC-021 R-3): the portal flags mutating batches from this
        # field, so pass through schema-conformant values and omit the
        # optional field otherwise (task tools carry no risk level).
        risk_level = item.get("risk_level")
        if isinstance(risk_level, str) and risk_level in _PENDING_CALL_RISK_LEVELS:
            entry["risk_level"] = risk_level
        # v8 (SPEC-030 R-3): pass the bridged policy action through when
        # schema-conformant; omitted for calls without a gateway risk tier.
        action = item.get("action")
        if isinstance(action, str) and action in _PENDING_CALL_ACTIONS:
            entry["action"] = action
        # SPEC-050 follow-up: pass the element description for browser
        # interaction tools so the portal shows what element will be
        # affected, not just the raw ref number.
        display_hint = item.get("display_hint")
        if isinstance(display_hint, str) and display_hint:
            entry["display_hint"] = display_hint
        # SPEC-054 R-3: an ``action`` card carries the secret-masked
        # change-request projection as a sibling of ``parameters`` (never
        # inside it, so args_digest is unaffected). Pass it through when it is
        # a schema-conformant object — a summary sentence — else omit it so
        # the card falls back to today's collapsed tool-level detail.
        change_request = item.get("change_request")
        if isinstance(change_request, dict) and isinstance(
            change_request.get("summary"), str
        ):
            entry["change_request"] = change_request
        calls.append(entry)
    return calls or None


def _coerce_flow_summary(value: object) -> dict[str, object] | None:
    """Keep the confirmation_request flow headline schema-conformant
    (SPEC-051 R-6). Returns None when no browser flow is bound so the
    card falls back to plain tool-action rendering; only the contract's
    string fields survive, so a malformed summary can never make the
    frame fail additionalProperties:false validation."""
    if not isinstance(value, dict):
        return None
    summary: dict[str, object] = {}
    for field in _FLOW_SUMMARY_FIELDS:
        item = value.get(field)
        if isinstance(item, str):
            summary[field] = item
    return summary or None


# --- Sessions ---


def _load_evidence_turns(session_id: str) -> list[EvidenceTurn] | None:
    """Persisted evidence groups for the session-detail surface (SPEC-025 R-2).

    Empty list when the session stored none; ``None`` when the evidence
    store is unreadable — degrades like ``transcript_available=false``,
    never a 500.
    """
    try:
        return [
            EvidenceTurn(**turn) for turn in EVIDENCE_STORE.load_turns(session_id)
        ]
    except Exception as exc:
        LOGGER.warning(
            "evidence store unreadable for session %s: %s", session_id, exc
        )
        return None


def _load_confirmation_cards(
    session_id: str,
    *,
    user_id: str | None = None,
    recovery_page: dict | None = None,
    evidence_turns: list[EvidenceTurn] | None = None,
) -> list[ConfirmationRecordModel] | None:
    """Durable confirmation cards for the session detail (SPEC-031 R-2).

    ``None`` when the record store is unreadable — degrades like
    ``evidence_turns``, never a 500. Approved-execution rows ride each
    card under ``executions`` (SPEC-037 R-4).

    SPEC-063 R-5a: the owner-scoped ledger page is already read independently
    of these presentation stores. Merge by execution/confirmation identity;
    missing presentation rows get a read-only recovery card. Retain the
    original turn ordinal where available; never invent one when it is lost.
    A missing page leaves legacy behavior unchanged (admission disabled).
    """
    try:
        records = CONFIRMATION_RECORD_STORE.load_for_session(session_id)
    except Exception:
        LOGGER.warning("confirmation record store unreadable for session %s", session_id)
        records = None
    if records is None and recovery_page is None:
        return None
    try:
        executions = EXECUTION_RECORD_STORE.load_for_session(session_id)
    except Exception:
        LOGGER.warning("execution record store unreadable for session %s", session_id)
        executions = []
    # Never mutate a presentation store's in-memory rows during a read.
    by_id = {row["execution_id"]: dict(row) for row in executions}
    if recovery_page is not None:
        if recovery_page["availability"] == "unavailable":
            for row in by_id.values():
                row["recovery"] = ExecutionRecovery.empty("unavailable", row["execution_id"], replay=False)
        for projection in recovery_page["executions"]:
            execution_id = projection["execution_id"]
            row = by_id.get(execution_id, {"status": "requested"})
            row.update({field: projection[field] for field in (
                "execution_id", "confirm_id", "call_id", "session_id", "tool_name", "requested_at")})
            row["recovery"] = projection
            by_id[execution_id] = row
    executions = list(by_id.values())
    by_confirm: dict[str, list[dict]] = {}
    for row in executions:
        by_confirm.setdefault(row["confirm_id"], []).append(row)
    cards = {record["confirm_id"]: dict(record) for record in records or []}
    for confirm_id, rows in by_confirm.items():
        if not any(row.get("recovery", {}).get("availability") == "available"
                   for row in rows if row.get("recovery")):
            continue
        old = cards.get(confirm_id)
        if old is not None and old["status"] != "pending":
            continue
        # A signed registered request proves approval, but does not recover
        # the original presentation or a missing parking ordinal.
        call_ids = {row["call_id"] for row in rows}
        anchors = {group.turn_index for group in evidence_turns or []
                   if any(frame.get("confirm_id") == confirm_id or frame.get("call_id") in call_ids
                          for frame in group.frames)}
        cards[confirm_id] = {
            **(old or {}), "confirm_id": confirm_id, "session_id": session_id,
            "owner_user_id": user_id, "status": "approved", "pending_calls": [],
            "recovery_only": True,
            "turn_index": old.get("turn_index") if old and old.get("turn_index") is not None
            else next(iter(anchors)) if len(anchors) == 1 else None,
            "message": "Execution recovery; original confirmation details are unavailable.",
        }
    if records is None and not cards:
        return None
    return [ConfirmationRecordModel(**record, executions=by_confirm.get(confirm_id, []))
            for confirm_id, record in cards.items()]


@router.post("/sessions", response_model=AgentSession, status_code=201)
async def create_session(
    body: AgentSessionCreateRequest | None = None,
    x_user_id: str | None = Header(None),
    authorization: str | None = Header(None),
) -> AgentSession:
    """Open a session, optionally as a develop-as-you-go one (SPEC-055 R-4).

    ``skill_target`` names the web target the session will work against. It is
    the *birth* declaration, and being at birth is the whole point: nothing can
    have been captured yet, so the target is structurally an authorization
    scope the operator set before acting rather than a claim fitted to a trace
    afterwards. ``POST /sessions/{id}/skill-target`` remains for a
    *development* session opened unscoped — SPEC-056 R-2/R-3 make the birth
    target optional, so declaring it mid-session from Studio is a first-class
    path — and it never re-types anything: ``session_type`` is fixed at birth
    (R-1), so "declare a target" is not "become a development session".

    The ``skill_target`` declaration stays inert and is deliberately **not**
    dual-gated with ``session:skill_graduate`` the way SPEC-045 dual-gates its
    skill-draft route: declaring a scope grants nothing and only narrows what a
    later graduation may emit, so refusing *session creation itself* over an
    inert field would be a worse outcome than an observer scoping their own
    session. **Opening a ``development`` session is a different matter** and is
    now gated at the **platform-gateway** boundary (SPEC-056 R-6 / plan §4):
    the gateway's create route dual-gates ``session:create`` plus
    ``session:skill_graduate`` when ``session_type == "development"``, because a
    session whose only distinguishing power is graduation should require the
    graduation grant to open. The gate lives at the gateway, not here, because
    the agent v2 API holds no role information (identity is ``X-User-ID``;
    roles are resolved and enforced at the boundary). Graduation, the
    consequential act, stays behind ``session:skill_graduate``.

    ``session_type`` (SPEC-056 R-1) is written exactly once here, at birth, and
    is **decoupled** from ``skill_target``: a development session may name no
    target yet, and declaring one never sets the type. First declaration wins,
    so an idempotent re-create of a named session carrying a different target
    cannot move a scope already in force — and cannot re-type it either (the
    stored record's birth type is returned, never the requested one).
    """
    user_id = _user_id(x_user_id)
    requested_id = body.session_id.strip() if body and body.session_id else ""
    # SPEC-056 R-1: the birth entry, defaulting to ``operation`` so a body-less
    # create (the historical one-click Chat path) behaves exactly as before.
    session_type = body.session_type if body else "operation"
    # Shape-checked before the session exists: a refused target must not leave
    # a half-created session behind, and the 422 should read as being about the
    # target rather than about a create that already happened.
    skill_target = (
        _validated_skill_target(body.skill_target)
        if body and body.skill_target
        else None
    )
    requester = await _verified_requester(authorization, user_id)
    requester_args = {"requester": requester} if requester else {}
    if requested_id:
        # Dedicated named session (SPEC-015 R-3): idempotent for the owner.
        session = create_named_session(requested_id, user_id, session_type, **requester_args)
    else:
        session = ensure_session(None, user_id, session_type, **requester_args)
    if skill_target:
        AUTHORING_TRACE_STORE.declare_target(session.session_id, skill_target)
    return AgentSession(
        session_id=session.session_id,
        user_id=session.user_id or user_id,
        created_at=session.created_at,
        status=session.status,  # type: ignore[arg-type]
        session_type=session.session_type,
    )


@router.get("/sessions", response_model=AgentSessionList)
async def list_sessions_route(
    x_user_id: str | None = Header(None),
    session_type: Literal["operation", "development"] | None = Query(None),
) -> AgentSessionList:
    """The caller's sessions, most-recently-active first, capped (SPEC-022 R-1).

    SPEC-056 R-2/R-4: ``session_type`` is an **optional** additive scope — each
    portal entry lists its own type (Chat ``operation``, Studio ``development``)
    and the shift-summary picker consumes the ``operation`` scope. Omitted
    returns every session exactly as before (backward compatible). The filter is
    applied server-side in the store query, so the picker cannot be coerced into
    listing a development session; ownership scoping is unchanged, preserving the
    anti-enumeration posture.
    """
    user_id = _user_id(x_user_id)
    registry = get_confirmation_registry()
    return AgentSessionList(
        sessions=[
            AgentSessionSummary(
                session_id=record.session_id,
                session_type=record.session_type,
                title=record.title,
                created_at=record.created_at,
                last_active_at=record.last_active_at,
                pending_confirmation=registry.has_pending(record.session_id),
            )
            for record in list_sessions(user_id, session_type)
        ]
    )


@router.get("/sessions/{session_id}", response_model=AgentSession)
async def read_session(
    session_id: str,
    execution: str | None = Query(None, max_length=36),
    execution_cursor: str | None = Query(None, max_length=2048),
    page_size: int = Query(50, ge=1, le=100),
    x_user_id: str | None = Header(None),
) -> AgentSession:
    user_id = _user_id(x_user_id)
    session = get_session(session_id, user_id)
    transcript_available, transcript = extract_transcript(session.session_id)
    # SPEC-063 R-5a: the bounded owner recovery path, read from the durable
    # ledger independently of the legacy presentation stores. ``None`` (the
    # default, admission disabled) keeps the session detail byte-identical and
    # reports availability ``unavailable``; a foreign/unknown session already
    # 404'd at get_session, and an execution id, request header, or decider
    # identity never bypasses that owner check.
    recovery = get_runtime_kernel()._execution_recovery()
    recovery_page = None
    if recovery is not None:
        try:
            recovery_page = recovery.owner_session_recovery(
                session_id, user_id, execution=execution, cursor=execution_cursor, page_size=page_size)
        except ProtocolError:
            raise HTTPException(status_code=400, detail="Invalid recovery query") from None
    evidence_turns = _load_evidence_turns(session.session_id)
    return AgentSession(
        session_id=session.session_id,
        user_id=session.user_id or user_id,
        created_at=session.created_at,
        status=session.status,  # type: ignore[arg-type]
        session_type=session.session_type,
        title=session.title,
        last_active_at=session.last_active_at,
        model=session.model,
        pending_confirmation=get_confirmation_registry().has_pending(
            session.session_id
        ),
        transcript_available=transcript_available,
        transcript=transcript,
        evidence_turns=evidence_turns,
        confirmations=_load_confirmation_cards(
            session.session_id, user_id=user_id, recovery_page=recovery_page,
            evidence_turns=evidence_turns,
        ),
        execution_recovery_availability=(
            recovery_page["availability"] if recovery_page is not None else "unavailable"
        ),
        executions_truncated=recovery_page["executions_truncated"] if recovery_page else False,
        next_execution_cursor=recovery_page["next_execution_cursor"] if recovery_page else None,
    )


@router.delete("/sessions/{session_id}")
async def delete_session_route(
    session_id: str,
    x_user_id: str | None = Header(None),
) -> dict:
    """Owner-only session delete (SPEC-022 R-1).

    Foreign or unknown ids 404 per the anti-enumeration house convention;
    a session holding a parked confirmation 409s so a delete can never
    orphan an awaiting-approval workflow.

    Known limitation: the parked check is check-then-act. If a chat turn
    is still in flight on this session during the delete, its tail may
    park a confirmation and re-snapshot agent state after the delete
    completed, recreating the durable snapshot. Avoid deleting a session
    while its last turn is still streaming; a conditional-delete design
    is tracked as follow-up hardening.
    """
    user_id = _user_id(x_user_id)
    session = get_session(session_id, user_id)
    if get_confirmation_registry().has_pending(session.session_id):
        raise HTTPException(
            status_code=409,
            detail="session has a parked confirmation: resolve it before "
            "deleting the session",
        )
    if not delete_session(session.session_id, user_id):
        raise HTTPException(status_code=404, detail="session not found")
    get_runtime_kernel().forget_session(session.session_id)
    # SPEC-081 R-6: a session delete is the operator's chat-abort. The parked
    # check above already 409s while a step awaits approval, so this only clears
    # a stale plan cursor left behind by an in-flight turn's tail — defensive,
    # so a recreated session id can never resume an orphaned multi-step plan.
    from agent_service.services.hitl_confirmations import PLAN_REGISTRY

    PLAN_REGISTRY.clear(session.session_id)
    return {"session_id": session.session_id, "deleted": True}


@router.patch("/sessions/{session_id}/title", response_model=AgentSession)
async def rename_session_route(
    session_id: str,
    body: SessionTitleUpdateRequest,
    x_user_id: str | None = Header(None),
) -> AgentSession:
    """Owner session rename (SPEC-039 R-7).

    Supersedes the SPEC-022 server-minted set-once title: the rename
    overwrites whatever title the session carries. 1–80 characters after
    trimming; foreign or unknown ids answer 404 per the anti-enumeration
    convention. Renames are not audited (owner-side cosmetic act on
    one's own record; recorded design decision).
    """
    user_id = _user_id(x_user_id)
    title = " ".join(body.title.split())
    if not title or len(title) > 80:
        raise HTTPException(
            status_code=400,
            detail="title must be 1-80 characters after trimming",
        )
    session = rename_session_title(session_id, title, user_id)
    return AgentSession(
        session_id=session.session_id,
        user_id=session.user_id or user_id,
        created_at=session.created_at,
        status=session.status,  # type: ignore[arg-type]
        session_type=session.session_type,
        title=session.title,
        last_active_at=session.last_active_at,
        model=session.model,
    )


# --- Skill-draft export (SPEC-044) ---


async def _validate_skill_markdown(
    settings, request_id: str | None, markdown: str
) -> tuple[bool, str | None]:
    """Validate a draft on skills-hub's own ingestion code path (R-2).

    Structured errors map to the house posture: not configured 503,
    unreachable or upstream 5xx 502, any other 4xx passed through — an
    unvalidated draft is never returned.
    """
    try:
        return await validate_skill_draft(settings, request_id, markdown)
    except SkillsDependencyNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except SkillsServiceUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except SkillsClientRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None


def _plan_export_session(session_id: str, user_id: str, request_id: str | None):
    session = SESSION_STORE.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    if session.user_id != user_id:
        emit_audit_event(get_settings(), build_audit_event(
            "policy_decision", request_id, "deny", subject=user_id, username=user_id,
            details={"action": "remediation:skill_draft", "reason": "session_owner_required",
                     "session_id": session_id},
        ))
        raise HTTPException(status_code=403, detail="session owner required")
    return session


@router.get("/sessions/{session_id}/plans")
async def list_plan_exports(
    session_id: str, x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> dict:
    session = _plan_export_session(session_id, _user_id(x_user_id), x_request_id)
    return {"plans": [{
        "plan_id": row["plan_id"], "summary": row["summary"], "outcome": row["outcome"],
        "stage": row["stage"], "step_count": len(row["steps"]), "recorded_at": row["recorded_at"],
    } for row in SESSION_STORE.load_plan_exports(session)]}


@router.post("/sessions/{session_id}/plans/{plan_id}/skill-draft")
async def create_plan_skill_draft(
    session_id: str, plan_id: str, x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> dict:
    from agent_service.services.plan_exports import build_plan_skill_draft

    user_id = _user_id(x_user_id)
    session = _plan_export_session(session_id, user_id, x_request_id)
    snapshot = next((row for row in SESSION_STORE.load_plan_exports(session)
                     if row["plan_id"] == plan_id), None)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="retained plan not found")
    try:
        markdown, slug = build_plan_skill_draft(snapshot)
    except ValueError:
        raise HTTPException(status_code=409, detail="plan cannot be exported within draft bounds") from None
    valid, _ = await _validate_skill_markdown(get_settings(), x_request_id, markdown)
    if not valid:
        raise HTTPException(status_code=502, detail="plan draft failed skills validation")
    # Recheck the exact session birth after validation; deletion cannot release a draft.
    if not any(row["plan_id"] == plan_id for row in SESSION_STORE.load_plan_exports(session)):
        raise HTTPException(status_code=404, detail="retained plan no longer available")
    _emit_document_audit("remediation_skill_draft_generated", user_id, x_request_id, {
        "session_id": session_id, "plan_id": plan_id, "step_count": len(snapshot["steps"]),
        "plan_outcome": snapshot["outcome"], "mode": "plan", "validation": "passed",
    })
    return {"markdown": markdown, "mode": "plan", "validation": "passed",
            "suggested_filename": f"{slug}.md"}


@router.post("/sessions/{session_id}/skill-draft")
async def create_skill_draft(
    session_id: str,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> dict:
    """Generate a validated skill draft from one session (SPEC-044 R-1/R-2).

    Authorization (``session:skill_draft``) is enforced by the
    platform-gateway; ownership is re-checked server-side — foreign or
    unknown ids answer the structural 404. The draft is validated against
    Skill Format v1 before it is returned: validation not configured 503,
    unreachable 502 — an unvalidated draft is never returned. Nothing is
    persisted; the response is the artifact (ephemeral by construction).
    """
    user_id = _user_id(x_user_id)
    session = get_session(session_id, user_id)
    settings = get_settings()
    if not skills_validation_configured(settings):
        raise HTTPException(
            status_code=503,
            detail="skills service not configured for skill-draft validation",
        )
    bundle, incident_id = await build_skill_draft_bundle(
        settings, user_id, session.session_id, x_request_id
    )

    markdown, slug, mode = await _validated_draft_sequence(
        settings,
        x_request_id,
        bundle,
        session_id=session.session_id,
        incident_id=incident_id,
        skeleton_builder=build_skeleton,
    )

    details: dict = {
        "session_id": session.session_id,
        "mode": mode,
        "validation": "passed",
    }
    if incident_id:
        details["incident_id"] = incident_id
    _emit_document_audit("skill_draft_generated", user_id, x_request_id, details)
    LOGGER.info(
        "skill draft generated",
        extra={
            "request_id": x_request_id,
            "session_id": session.session_id,
            "incident_id": incident_id,
            "user_id": user_id,
            "mode": mode,
        },
    )
    return {
        "markdown": markdown,
        "mode": mode,
        "validation": "passed",
        "suggested_filename": f"{slug}.md",
    }


async def _validated_draft_sequence(
    settings,
    request_id: str | None,
    bundle: dict,
    *,
    session_id: str | None,
    incident_id: str | None,
    skeleton_builder,
    anchor: str = ANCHOR_SESSION,
) -> tuple[str, str, str]:
    """Shared generate → validate → bounded-regenerate → skeleton sequence.

    Both anchors run the identical SPEC-044 sequence (shared helpers,
    SPEC-045 R-1): generation never raises — any failure degrades to the
    anchor's facts-only skeleton, which is always format-valid; a second
    validation failure answers 502, never an unvalidated draft.
    Returns ``(markdown, slug, mode)``.
    """

    async def _generate(rejection_reason: str | None = None):
        if anchor == ANCHOR_SESSION:
            # The v0.26.0 call shape, pinned by the session suite.
            return await generate_skill_draft(
                get_runtime_kernel(), bundle, rejection_reason
            )
        return await generate_skill_draft(
            get_runtime_kernel(), bundle, rejection_reason, anchor=anchor
        )

    parsed = await _generate()
    if parsed is not None:
        frontmatter, body = parsed
        mode = MODE_GENERATED
    else:
        frontmatter, body = skeleton_builder(bundle)
        mode = MODE_SKELETON
    markdown, slug = assemble_markdown(
        frontmatter, body, session_id, incident_id, mode
    )

    valid, reason = await _validate_skill_markdown(settings, request_id, markdown)
    if not valid and mode == MODE_GENERATED:
        # One bounded regeneration with the rejection reason in the prompt.
        parsed = await _generate(reason)
        if parsed is not None:
            frontmatter, body = parsed
            markdown, slug = assemble_markdown(
                frontmatter, body, session_id, incident_id, MODE_GENERATED
            )
            valid, reason = await _validate_skill_markdown(
                settings, request_id, markdown
            )
    if not valid:
        # Second failure degrades to the facts-only skeleton, validated on
        # the same path — the operator always holds a format-valid file.
        frontmatter, body = skeleton_builder(bundle)
        mode = MODE_SKELETON
        markdown, slug = assemble_markdown(
            frontmatter, body, session_id, incident_id, mode
        )
        valid, reason = await _validate_skill_markdown(
            settings, request_id, markdown
        )
        if not valid:
            raise HTTPException(
                status_code=502,
                detail="skill-draft skeleton failed format validation",
            )
    return markdown, slug, mode


@router.post("/incidents/{incident_id}/skill-draft")
async def create_incident_skill_draft(
    incident_id: str,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> dict:
    """Generate a validated skill draft from one incident (SPEC-045 R-1).

    Authorization (``incident:skill_draft`` dual-gated with
    ``incident:read``) is enforced by the platform-gateway. The bundle is
    the incident envelope (``triage_raw`` stripped) plus the validated
    triage report — never anyone's session. Without a validated triage
    report the route answers a deterministic 409 before any generation
    work. The draft is validated against Skill Format v1 before it is
    returned: validation not configured 503, unreachable 502 — an
    unvalidated draft is never returned. Nothing is persisted.
    """
    user_id = _user_id(x_user_id)
    settings = get_settings()
    if not skills_validation_configured(settings):
        raise HTTPException(
            status_code=503,
            detail="skills service not configured for skill-draft validation",
        )
    try:
        bundle = await build_incident_skill_draft_bundle(
            settings, x_request_id, incident_id
        )
    except IncidentDependencyNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except IncidentServiceUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail="incident not found") from exc
    except IncidentClientRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    except NoValidatedTriageReport as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "no validated triage report to draft from — run triage first"
            ),
        ) from exc

    markdown, slug, mode = await _validated_draft_sequence(
        settings,
        x_request_id,
        bundle,
        session_id=None,
        incident_id=incident_id,
        skeleton_builder=build_incident_skeleton,
        anchor=ANCHOR_INCIDENT,
    )

    details: dict = {
        "incident_id": incident_id,
        "mode": mode,
        "validation": "passed",
    }
    _emit_document_audit(
        "incident_skill_draft_generated", user_id, x_request_id, details
    )
    LOGGER.info(
        "incident skill draft generated",
        extra={
            "request_id": x_request_id,
            "incident_id": incident_id,
            "user_id": user_id,
            "mode": mode,
        },
    )
    return {
        "markdown": markdown,
        "mode": mode,
        "validation": "passed",
        "suggested_filename": f"{slug}.md",
    }


# --- Skill graduation (SPEC-055 R-4) ---


@router.post("/sessions/{session_id}/skill-target")
async def declare_skill_target(
    session_id: str,
    body: SkillTargetDeclareRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> SkillTargetDeclaration:
    """Declare the web target a skill-development session works against (R-4).

    The develop-as-you-go model has an operator name the target *before*
    mutating anything, which is what makes the declaration an authorization
    scope rather than a claim about the past: the session's captured steps
    are then corroborated against a target that already existed when they ran.
    Graduation reads it as the draft's ``web_target`` — the security parameter
    a replayed flow binds its origin guard and step budget to — and R-2's
    per-step observations prove every mutation landed there.

    The primary path declares at birth (``skill_target`` on session create),
    where nothing can have been captured yet. This endpoint is the path for a
    *development* session opened unscoped: SPEC-056 R-2/R-3 make the birth
    target optional, so declaring it mid-session from Studio is a first-class
    path. Such a declaration can therefore postdate the first captured step —
    which is why graduation checks the ordering rather than assuming it, and
    why this endpoint cannot be used to widen a scope that is already in
    force. It never re-types anything: ``session_type`` is fixed at birth
    (R-1), so "declare a target" is not "become a development session".

    Authorized by the same ``session:skill_graduate`` action as graduation
    itself (enforced by the platform-gateway): declaring a target is part of
    graduating, not a separate capability, and both need the same operational
    roles. Ownership is re-checked server-side — a foreign or unknown id
    answers the structural 404, per the anti-enumeration convention.

    The **first** declaration wins and the response reports the target
    actually in force, never an echo of the request: a scope an operator
    could move after the fact would corroborate nothing.
    ``_validated_skill_target`` shape-checks and scopes it — refusing a target
    with no normalizable origin, which could never be corroborated, and
    keeping origin and path while dropping everything a replay is not bound
    by (query, fragment, any ``user:password@``), which is also where a pasted
    address bar carries a credential. Nothing else is persisted and no draft
    is produced.
    """
    user_id = _user_id(x_user_id)
    session = get_session(session_id, user_id)
    target = _validated_skill_target(body.target)
    # No read before the write: ``declare_target`` is first-wins on both
    # backends — ``INSERT … ON CONFLICT DO NOTHING`` plus a same-transaction
    # read-back, or the dict check in memory — and returns the target actually
    # in force, so pre-reading spends a second connection to learn what this
    # call already reports. ``already_declared`` is therefore decided by the
    # store rather than by which branch ran, which is exactly what a
    # declaration concurrent with this one requires: first-wins is the store's
    # invariant, and the response must not claim an effect this call did not
    # have. An identical concurrent declaration is indistinguishable from this
    # one and immaterial — the scope is the same either way.
    existing = AUTHORING_TRACE_STORE.declare_target(session.session_id, target)
    already_declared = existing != target
    LOGGER.info(
        "skill development target declared",
        extra={
            "request_id": x_request_id,
            "session_id": session.session_id,
            "user_id": user_id,
            # The origin rather than the declared target: it is what
            # graduation corroborates the captured steps against, so it is the
            # value an operator troubleshooting a refusal needs to find.
            "target_origin": origin_of_url(existing),
            "already_declared": already_declared,
        },
    )
    return SkillTargetDeclaration(
        session_id=session.session_id,
        target=existing,
        already_declared=already_declared,
    )


@router.post("/sessions/{session_id}/skill-graduate")
async def graduate_session_skill(
    session_id: str,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> SkillGraduationResponse:
    """Graduate a session's authoring trace into an executable-flow draft (R-4).

    Contrast ``create_skill_draft`` beside this: that endpoint asks a model to
    synthesize knowledge prose and falls back to a facts-only skeleton, so it
    always returns something. This one renders what the session actually did
    and refuses when the trace cannot support a replay — no model call, no
    skeleton, and no step that was not approved by a human and signed before it
    ran.

    Authorization (``session:skill_graduate``, distinct from
    ``session:skill_draft`` because the artifact is an executable *mutating*
    one — OQ-3) is enforced by the platform-gateway; ownership is re-checked
    server-side, so a foreign or unknown id answers the structural 404 per the
    anti-enumeration convention.

    ``revalidate_blast_radius`` runs **before** the draft exists, re-applying
    at graduation the guards the tool-gateway applies at replay: the step
    budget, every observed origin inside the declared target's origin, a
    write-class declaration with no read-tier step in it, no unresolved
    credential hole, and no argument shaped like a secret literal. A trace that
    fails is not graduable, and the 409 names every guard it failed with the
    steps responsible — one reason at a time would send the operator back for a
    second round-trip to discover the next.

    The draft is then validated on skills-hub's own ingestion path, so a
    document that reaches the operator is one their skills repo will accept. A
    failure here is a 502 rather than a refusal: re-validation already passed,
    so the renderer and ingestion disagree, which is a platform fault worth
    surfacing verbatim rather than a judgement about the operator's session.

    Only then does the trace lifecycle flip to ``graduated``, which is terminal
    — no later approval appends to it and the idle-GC never reclaims it, so the
    graduated artifact and the trace it came from cannot drift apart. Flipping
    before validation would strand a session's trace as graduated with no draft
    to show for it whenever the validation leg is down, and the flip is
    deliberately not best-effort: a draft returned while the lifecycle write
    failed would leave the operator believing the session is graduated while the
    platform still considers it open. A re-graduation of an already-graduated
    trace is an idempotent re-export — the same document on the same UTC date,
    the provenance block's ``date:`` being the rendering's only wall-clock
    input — which is what an operator who lost the download needs, and it is
    audited again because it is another act producing an executable artifact.

    A ``discarded`` trace is refused: it is a deliberately dropped candidate and
    graduation must not resurrect it. Nothing else is persisted — the draft is
    the response, ephemeral by construction, for a human to review and merge
    into the team's Git skills repo. The platform never auto-publishes it.
    """
    user_id = _user_id(x_user_id)
    session = get_session(session_id, user_id)
    settings = get_settings()
    if not skills_validation_configured(settings):
        raise HTTPException(
            status_code=503,
            detail="skills service not configured for skill-graduation validation",
        )
    if AUTHORING_TRACE_STORE.trace_status(session.session_id) == TRACE_DISCARDED:
        raise HTTPException(
            status_code=409,
            detail=(
                "this session's authoring trace was discarded and cannot be "
                "graduated"
            ),
        )

    steps = AUTHORING_TRACE_STORE.load_for_session(session.session_id)
    declaration = AUTHORING_TRACE_STORE.target_declaration(session.session_id)
    target = declaration["target"] if declaration else None
    report = revalidate_blast_radius(
        steps,
        target=target,
        declared_at=declaration["declared_at"] if declaration else None,
        # The operator's replay budget rather than the module default, so the
        # twin of ``GATEWAY_BROWSER_FLOW_MAX_STEPS`` moves with it.
        max_steps=settings.skill_graduation_max_steps,
        recovery_page=read_owner_recovery_page(session.session_id, session.user_id or ""),
    )
    if not report.graduable:
        raise HTTPException(
            status_code=409,
            detail="this session cannot be graduated: " + "; ".join(report.refusals),
        )

    markdown, slug = build_executable_flow_draft(
        steps,
        report=report,
        session_id=session.session_id,
        # The operator's own session title, so the skill is named for what they
        # called the work rather than for a string this endpoint invented;
        # ``postprocess`` clamps it to the contract's cap and a session with no
        # title falls back to the declared scope.
        title=session.title,
        declared_target=target,
    )
    valid, reason = await _validate_skill_markdown(settings, x_request_id, markdown)
    if not valid:
        raise HTTPException(
            status_code=502,
            detail=f"graduated draft failed format validation: {reason}",
        )

    graduated_now = AUTHORING_TRACE_STORE.close_trace(
        session.session_id, TRACE_GRADUATED
    )
    details: dict = {
        "session_id": session.session_id,
        "mode": MODE_GRADUATED,
        "validation": "passed",
        "step_count": report.step_count,
        # The scoped declaration rather than the whole target row: it is what a
        # reviewer reads to know which origin the graduated flow is bound to.
        "web_target": report.web_target,
        "declaration": report.declaration,
    }
    _emit_document_audit("skill_graduated", user_id, x_request_id, details)
    LOGGER.info(
        "session skill graduated",
        extra={
            "request_id": x_request_id,
            "session_id": session.session_id,
            "user_id": user_id,
            "mode": MODE_GRADUATED,
            "step_count": report.step_count,
            "target_origin": origin_of_url(report.web_target or target),
            "declaration": report.declaration,
            # False on a re-export of an already-graduated trace, which is
            # idempotent and still audited.
            "graduated_now": graduated_now,
            "unguarded_steps": len(report.unguarded_positions),
        },
    )
    return SkillGraduationResponse(
        markdown=markdown,
        mode=MODE_GRADUATED,
        validation="passed",
        suggested_filename=f"{slug}.md",
        step_count=report.step_count,
        web_target=report.web_target,
        declaration=report.declaration,
    )


# --- Operations document repository (SPEC-039) ---


def _emit_document_audit(
    event_type: str,
    user_id: str,
    request_id: str | None,
    details: dict,
) -> None:
    """Fire-and-forget document audit event (SPEC-039 R-5).

    Emission failures never block the document operation; an
    unconfigured audit service keeps the historical log-only behavior.
    """
    event = build_audit_event(
        event_type,
        request_id,
        "success",
        details=details,
        subject=user_id,
        username=user_id,
    )
    emit_audit_event(get_settings(), event)


@router.post("/documents", status_code=201)
async def create_document(
    body: DocumentCreateRequest,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
    x_foreign_coverage: str | None = Header(default=None),
) -> dict:
    """Create a typed operations document (SPEC-039 R-1/R-3, SPEC-043).

    Authorization (``documents:create``, plus ``incident:read`` for
    ``incident_report``) is enforced by the platform-gateway.
    ``X-Foreign-Coverage`` is the gateway-computed ``approvals:list``
    capability marker (trusted internal header, same trust model as
    ``X-User-ID``); it fails closed — an absent or unrecognized value
    denies foreign coverage.
    """
    user_id = _user_id(x_user_id)
    label = " ".join(body.label.split())
    if not label or len(label) > MAX_LABEL_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"label must be 1-{MAX_LABEL_LENGTH} characters after trimming",
        )
    can_view_foreign = (x_foreign_coverage or "").strip().lower() == "allowed"
    if body.document_type == "incident_report":
        digest, provenance = await _build_incident_report_digest(
            user_id, body.incident_id, can_view_foreign, x_request_id
        )
        summary = incident_document_summary(digest)
    else:
        try:
            digest, provenance = build_digest(
                user_id, list(body.session_ids), can_view_foreign
            )
        except UnknownSessionError as exc:
            # Structural rejection; nothing about ownership is revealed.
            raise HTTPException(
                status_code=400, detail=f"unknown session ids: {exc.session_ids}"
            ) from None
        except ForeignSessionDenied as exc:
            raise HTTPException(
                status_code=403,
                detail=(
                    "foreign session coverage requires the approvals:list "
                    f"capability: {exc.session_ids}"
                ),
            ) from None
        except DevelopmentSessionRejected as exc:
            # SPEC-056 R-4: a development session is Studio authoring work,
            # never operational shift material. A structural 400 beside the
            # unknown-session rejection — it names the offending ids and
            # reveals nothing about ownership (the caller supplied them).
            raise HTTPException(
                status_code=400,
                detail=(
                    "development sessions are not shift-summary material: "
                    f"{exc.session_ids}"
                ),
            ) from None
        except DigestInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        # SPEC-041 R-4: counts-only list summary, derived at creation.
        summary = document_summary(digest)

    if body.include_prose:
        prose, blurb, prose_status = await generate_prose(
            get_runtime_kernel(), body.document_type, digest
        )
    else:
        prose, blurb, prose_status = None, None, "not_requested"

    document_id = f"doc-{uuid.uuid4()}"
    document = make_document(
        document_id=document_id,
        document_type=body.document_type,
        owner_user_id=user_id,
        label=label,
        provenance=provenance,
        digest=digest,
        prose=prose,
        prose_status=prose_status,
        summary=summary,
        # v0.23.3: the AI one-liner rides with the prose reply.
        blurb=blurb,
    )
    OPERATION_DOCUMENT_STORE.create(document)
    own_count = sum(
        1 for row in provenance["sessions"] if row["coverage"] == "owner"
    )
    foreign_count = len(provenance["sessions"]) - own_count
    cited_count = sum(
        len(row["cited_record_ids"]) for row in provenance["sessions"]
    )
    audit_details = {
        "document_id": document_id,
        "document_type": body.document_type,
        "own_session_count": own_count,
        "foreign_session_count": foreign_count,
        "cited_record_count": cited_count,
        "prose_status": prose_status,
    }
    # SPEC-043 R-5: the only audit payload addition — the covered
    # incident id rides document_created as provenance.
    if body.document_type == "incident_report":
        audit_details["incident_id"] = provenance.get("incident_id")
    _emit_document_audit(
        "document_created",
        user_id,
        x_request_id,
        audit_details,
    )
    LOGGER.info(
        "operation document created",
        extra={
            "request_id": x_request_id,
            "document_id": document_id,
            "document_type": body.document_type,
            "user_id": user_id,
            "prose_status": prose_status,
            "incident_id": provenance.get("incident_id"),
        },
    )
    return OPERATION_DOCUMENT_STORE.load(document_id) or document


async def _build_incident_report_digest(
    user_id: str,
    incident_id: str | None,
    can_view_foreign: bool,
    request_id: str | None,
) -> tuple[dict, dict]:
    """Fetch the incident bundle and assemble the digest (SPEC-043 R-2).

    Degradation is the house posture, never a 500: not configured is
    503, an unreachable incident-service is 502, an unknown incident id
    answers the same structural 404 the incidents surface returns, and
    any other upstream 4xx passes through.
    """
    try:
        bundle = await fetch_incident_bundle(
            get_settings(), request_id, incident_id or ""
        )
    except IncidentDependencyNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except IncidentServiceUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except IncidentNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail=f"unknown incident id: {exc.incident_id}",
        ) from None
    except IncidentClientRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    return build_incident_digest(user_id, bundle, can_view_foreign)


@router.get("/documents")
async def list_documents(
    scope: Literal["mine", "published"] = Query(default="mine"),
    x_user_id: str | None = Header(None),
) -> dict:
    """List document envelopes (SPEC-039 R-2).

    ``mine`` returns the caller's drafts and published documents;
    ``published`` returns the team-visible surface — drafts never
    appear there for anyone, including admins.

    Rows are envelope-only: ``digest`` and ``prose`` are stripped so
    the full content of someone else's document is only ever served
    by the single fetch below, which is the audited surface (R-5).
    """
    user_id = _user_id(x_user_id)
    if scope == "mine":
        rows = OPERATION_DOCUMENT_STORE.list_for_owner(user_id)
    else:
        rows = OPERATION_DOCUMENT_STORE.list_published()
    envelopes = [
        {key: value for key, value in row.items() if key not in ("digest", "prose")}
        for row in rows
    ]
    return {"documents": envelopes}


@router.get("/documents/{document_id}")
async def read_document(
    document_id: str,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> dict:
    """Read one document; drafts stay owner-only (SPEC-039 R-2).

    Cross-owner reads of published documents are the policed surface
    and always emit ``document_read`` (SPEC-039 R-5); own reads are
    not audited.
    """
    user_id = _user_id(x_user_id)
    document = OPERATION_DOCUMENT_STORE.load(document_id)
    # Foreign drafts are indistinguishable from unknown documents.
    if document is None or (
        document["state"] == "draft" and document["owner_user_id"] != user_id
    ):
        raise HTTPException(status_code=404, detail="document not found")
    if document["owner_user_id"] != user_id:
        _emit_document_audit(
            "document_read",
            user_id,
            x_request_id,
            {
                "document_id": document_id,
                "document_type": document["document_type"],
                "owner_user_id": document["owner_user_id"],
            },
        )
    return document


@router.post("/documents/{document_id}/publish")
async def publish_document(
    document_id: str,
    x_user_id: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> dict:
    """Publish one's own draft (SPEC-039 R-1: one-way owner action)."""
    user_id = _user_id(x_user_id)
    document = OPERATION_DOCUMENT_STORE.load(document_id)
    if document is None or document["owner_user_id"] != user_id:
        raise HTTPException(status_code=404, detail="document not found")
    if document["state"] == "published":
        raise HTTPException(
            status_code=409, detail="document is already published"
        )
    if not OPERATION_DOCUMENT_STORE.publish(user_id, document_id):
        raise HTTPException(
            status_code=409, detail="document could not be published"
        )
    _emit_document_audit(
        "document_published",
        user_id,
        x_request_id,
        {
            "document_id": document_id,
            "document_type": document["document_type"],
        },
    )
    return OPERATION_DOCUMENT_STORE.load(document_id)


@router.delete("/documents/{document_id}")
async def delete_document(
    document_id: str,
    x_user_id: str | None = Header(None),
) -> dict:
    """Delete one's own document (SPEC-039 R-1).

    Published documents can be deleted by their owner but never edited;
    own deletes are not audited (no cross-user surface is policed).
    """
    user_id = _user_id(x_user_id)
    document = OPERATION_DOCUMENT_STORE.load(document_id)
    if document is None or document["owner_user_id"] != user_id:
        raise HTTPException(status_code=404, detail="document not found")
    OPERATION_DOCUMENT_STORE.delete(user_id, document_id)
    return {"document_id": document_id, "deleted": True}


# --- Approvals inbox (SPEC-031 R-3) ---


@router.get("/confirmations")
async def list_confirmations(
    history_limit: int = Query(default=10, ge=1, le=50),
    history_offset: int = Query(default=0, ge=0),
    x_user_id: str | None = Header(None),
) -> dict:
    """Cross-session confirmation inbox for designated approvers.

    Authorization lives in the platform-gateway (`approvals:list` is
    granted to decider roles only); this endpoint serves the durable
    records with metadata only, never the owner's transcript text
    (SPEC-030 Q-1 posture). SPEC-036 R-3: the pending queue is always
    complete (hiding parked work must stay impossible) while the
    resolved history pages server-side — the combined payload's old
    100-row cap silently dropped older decisions as volume grew.
    """
    _user_id(x_user_id)

    # SPEC-087 R-1: reconcile past-TTL pending orphans before loading the
    # queue — TTL alone is the authority (multi-replica-safe), claim-once
    # against a racing approve. Bounded staleness with an idle inbox is the
    # ratified trade-off (no background sweeper); a sweep failure never
    # fails the inbox load (best-effort store posture).
    try:
        reconciled = CONFIRMATION_RECORD_STORE.expire_stale_pending(
            get_runtime_kernel().settings.hitl_confirm_timeout
        )
    except Exception as exc:
        LOGGER.warning("confirmation expiry sweep failed: %s", exc)
        reconciled = []
    for row in reconciled:
        LOGGER.info(
            "confirmation reconciled: session=%s confirm=%s status=expired "
            "(inbox TTL sweep)",
            row["session_id"],
            row["confirm_id"],
        )

    def _shape(record: dict) -> dict:
        session = SESSION_STORE.get_session(record["session_id"])
        return ConfirmationRecordModel(
            **record,
            session_title=session.title if session is not None else None,
        ).model_dump()

    pending = [
        _shape(record)
        for record in CONFIRMATION_RECORD_STORE.load_pending_inbox()
    ]
    history_rows, history_total = CONFIRMATION_RECORD_STORE.load_inbox_history(
        history_limit, history_offset
    )
    return {
        "confirmations": pending,
        "history": [_shape(record) for record in history_rows],
        "history_total": history_total,
    }


# --- Model discovery (SPEC-024 R-2) ---


@router.get("/models", response_model=AgentModelCatalog)
async def list_models(x_user_id: str | None = Header(None)) -> AgentModelCatalog:
    """Credential-gated model catalog, discovery-safe by construction.

    Returns only id/label/provider/default — never credentials or base
    URLs (SPEC-024 R-2). Always 200; an empty list when no model is
    configured, mirroring the ``not_configured`` runtime posture.
    """
    _user_id(x_user_id)
    # SPEC-072 R-1: the envelope signals whether an "Auto (routed)" choice is
    # meaningful, sourced from the same kernel accessor the router arms on.
    payload = MODEL_CATALOG.public_models(
        routing_available=get_runtime_kernel().routing_available()
    )
    return AgentModelCatalog.model_validate(payload)


# --- Runtime metadata ---


@router.get("/runtime", response_model=AgentRuntimeMetadata)
async def runtime_metadata() -> AgentRuntimeMetadata:
    kernel = get_runtime_kernel()
    meta = kernel.runtime_metadata()
    return AgentRuntimeMetadata(
        runtime_mode=str(meta.get("runtime_mode", kernel.mode())),
        runtime_state=str(meta.get("runtime_state", kernel.runtime_state())),  # type: ignore[arg-type]
        provider=str(meta.get("provider", kernel.provider_name())),
        model_name=meta.get("model_name") if isinstance(meta.get("model_name"), str) else None,
        hint=meta.get("hint") if isinstance(meta.get("hint"), str) else None,
        last_error=meta.get("last_error") if isinstance(meta.get("last_error"), str) else None,
    )


@router.get("/runtime/flags", response_model=AgentFeatureFlags)
async def runtime_feature_flags(
    x_user_id: str | None = Header(None),
) -> AgentFeatureFlags:
    """Authenticated feature-flag inventory (SPEC-072 R-4).

    A *new* endpoint distinct from the unauthenticated ``/api/v2/runtime``
    probe above, which stays byte-unchanged and flag-free. Requires
    ``X-User-ID`` (the ``list_models`` posture); the platform-gateway enforces
    the ``runtime:flags`` policy action ahead of it (R-5). Discovery-safe by
    construction — each entry is a name + boolean (+ optional label), never a
    secret value.
    """
    _user_id(x_user_id)
    return AgentFeatureFlags.model_validate(
        {"feature_flags": get_runtime_kernel().feature_flags()}
    )


# --- Health (v2-conformant) ---


def _tech_versions() -> dict[str, str | None]:
    """Best-effort tech-stack versions for the platform inventory (v0.23.4).

    Informational only — any lookup failure yields ``None`` for that
    entry rather than disturbing the readiness contract.
    """
    import platform as _platform

    def _pkg(name: str) -> str | None:
        try:
            from importlib.metadata import version as _v

            return _v(name)
        except Exception:
            return None

    return {
        "python_version": _platform.python_version(),
        "fastapi_version": _pkg("fastapi"),
        "agentscope_version": _pkg("agentscope"),
    }


@router.get("/health", response_model=AgentHealth)
async def health() -> AgentHealth:
    kernel = get_runtime_kernel()
    configured = kernel.is_configured()
    tech = _tech_versions()
    return AgentHealth(
        status="ready" if configured else "not_ready",
        runtime_mode=kernel.mode(),
        runtime_state=kernel.runtime_state(),  # type: ignore[arg-type]
        provider=kernel.provider_name(),
        configured=configured,
        session_store=SESSION_STORE.backend_name,
        session_store_ready=SESSION_STORE.is_ready(),
        agent_state=AGENT_STATE_STORE.backend_name,
        agent_state_ready=AGENT_STATE_STORE.is_ready(),
        python_version=tech["python_version"],
        fastapi_version=tech["fastapi_version"],
        agentscope_version=tech["agentscope_version"],
        session_store_version=SESSION_STORE.server_version(),
        agent_state_version=AGENT_STATE_STORE.server_version(),
    )
