// Typed models for the platform SSE stream contract (stream schema v14).
// SPEC-023 R-2: these models are the only representation of the wire
// format that views consume — nothing outside src/stream/ parses frames.
// SPEC-080 R-3: v14 adds the read-only clarification_request / clarification_
// result frames (an agent-initiated AskUser park the owner answers in-line).
import type { ExecutionRecovery } from "../api/sessions";

export interface ToolEvidence {
  executedAt?: string;
  durationMs?: number;
  riskLevel?: string;
  sourceSystem?: string;
}

export interface ToolError {
  code?: string;
  message?: string;
}

export interface DeltaFrame {
  kind: "delta";
  text: string;
}

export interface TerminalFrame {
  kind: "terminal";
}

export interface ToolCallFrame {
  kind: "tool_call";
  callId?: string;
  toolName?: string;
  parameters?: Record<string, unknown>;
}

export type ToolResultStatus = "success" | "error" | "denied" | (string & {});

// Store-added size marker on persisted evidence (SPEC-025 R-1); never
// present on live-stream frames, always visible in the replay card.
export interface ToolTruncated {
  reason: "entry_cap" | "session_budget" | (string & {});
  originalChars?: number;
}

export interface ToolResultFrame {
  kind: "tool_result";
  callId?: string;
  toolName?: string;
  status: ToolResultStatus;
  evidence?: ToolEvidence;
  // Presence of `data` (full output) drives the expander UI; the
  // data_summary fallback renders only when data is absent (legacy parity).
  data?: unknown;
  dataSummary?: unknown;
  error?: ToolError;
  truncated?: ToolTruncated;
}

export interface SecretDeliveryFrame {
  kind: "secret_delivery";
  deliveryId: string;
  channel: "portal_copy";
  expiresAt: string;
}

// SPEC-070 v13: routing metadata only; never a mutation approval or provider URL.
export interface AuthorizationRequiredFrame {
  kind: "authorization_required";
  authChallengeId: string;
  target: string;
  expiresAt?: string;
}

export interface PendingCall {
  callId?: string;
  toolName?: string;
  parameters?: Record<string, unknown>;
  riskLevel?: string;
  // SPEC-030 R-5: the policy action the call was parked under; drives the
  // approval-tier badge (tools:mutate => tier_2 "approver required").
  action?: string;
  // SPEC-050 follow-up: human-readable element description for browser
  // interaction tools (web.click, web.type, etc.) so the confirmation card
  // shows what element will be affected, not just the raw ref number.
  displayHint?: string;
  // SPEC-054 R-3: the display-only change-request projection for an
  // individually-approved mutating call — the effect sentence the operator
  // approves plus its decision-relevant fields (secret values arrive
  // pre-masked from the kernel). Assembled as a sibling of `parameters`, so
  // it never touches the signed args_digest. Absent on flow cards and on
  // frames predating v11, which fall back to tool-level rendering.
  changeRequest?: ChangeRequest;
}

// SPEC-054 R-3: one label/value row of a change-request projection. A masked
// row keeps its label but hides the value (rendered as the mask token).
export interface ChangeRequestField {
  label: string;
  value: string;
  masked?: boolean;
}

// SPEC-054 R-3: the change-request projection riding an action card's pending
// call. `summary` is the lead decision line; `fields` is the optional
// decision-relevant detail table.
export interface ChangeRequest {
  summary: string;
  fields?: ChangeRequestField[];
  warning?: string;
  requiresAcknowledgment?: boolean;
}

// SPEC-051 R-6: the card-level browser-flow headline. Mirrors the kernel's
// FlowContext.summary() — the workflow the operator is approving, named by
// the skill's human-readable intent rather than a bare tool action.
export interface FlowSummary {
  skillId?: string;
  origin?: string;
  title?: string;
  description?: string;
  // SPEC-053 R-3: the skill-authored sentence describing what the flow's
  // gated mutating step achieves — rendered as the card's lead decision line.
  flowIntent?: string;
  riskClass?: string;
}

export interface PlanContext {
  planId: string;
  stepIndex: number;
  stepCount: number;
  summary: string;
}

export interface ConfirmationRequestFrame {
  planContext?: PlanContext;
  kind: "confirmation_request";
  confirmId: string;
  message?: string;
  pendingCalls: PendingCall[];
  // SPEC-021 R-3: any non-read pending call makes the batch mutating.
  mutating: boolean;
  // SPEC-051 R-6: browser-flow headline. When present the card leads with
  // the workflow intent (skill title/description + origin) instead of a
  // bare tool action like web.click; absent for non-browser cards.
  flowSummary?: FlowSummary;
  // SPEC-054 R-1: the parked batch's declared kind — "flow" (a bound browser
  // web-check flow, one gate per SPEC-051) or "action" (an individually-
  // approved mutating call). Stated by the kernel at park time, never inferred
  // from ambient session state; `flowSummary` is present iff this is "flow".
  // Absent on frames predating v11, which fall back to tool-level rendering.
  approvalKind?: "flow" | "action";
}

export interface ConfirmationResultFrame {
  kind: "confirmation_result";
  confirmId?: string;
  status: string;
}

// SPEC-080 R-6: one projected option on a clarification question. The
// single-select-only ``preview`` field is a named fast-follow — it never rides
// v14, so it is absent here by construction (the decoder drops it defensively).
export interface ClarificationOption {
  label: string;
  description: string;
}

// SPEC-080 R-6: one projected question — the platform-owned view of agentscope
// ``AskUserParams`` (header <=12 chars, 2-4 options, optional context,
// multi_select). Never the agentscope shape and never carrying ``preview``.
export interface ClarificationQuestion {
  question: string;
  header: string;
  context?: string;
  multiSelect: boolean;
  options: ClarificationOption[];
}

// SPEC-080 R-3: the owner's answer to one question (the platform-owned view of
// agentscope ``AskUserMetadata.answers``); ``selected`` holds the chosen option
// labels and the auto-"Other" free text rides ``other``.
export interface ClarificationAnswer {
  question: string;
  selected: string[];
  other?: string;
}

export interface ClarificationRequestFrame {
  kind: "clarification_request";
  clarificationId: string;
  questions: ClarificationQuestion[];
}

export interface ClarificationResultFrame {
  kind: "clarification_result";
  clarificationId?: string;
  // "answered" | "expired" | "interrupted" (v14 status enum).
  status: string;
  answers?: ClarificationAnswer[];
}

export interface ErrorFrame {
  kind: "error";
  message: string;
}

export type StreamFrame =
  | DeltaFrame
  | TerminalFrame
  | ToolCallFrame
  | ToolResultFrame
  | SecretDeliveryFrame
  | AuthorizationRequiredFrame
  | ConfirmationRequestFrame
  | ConfirmationResultFrame
  | ClarificationRequestFrame
  | ClarificationResultFrame
  | ErrorFrame;

// One decoded SSE `data:` event. Frames the decoder does not model (unknown
// types such as message_start) yield frame=null while still surfacing the
// session id so callers can keep the active session pointer current.
export interface DecodedEvent {
  sessionId?: string;
  frame: StreamFrame | null;
}

// Confirmation card lifecycle (ported from the legacy lockConfirmationCard
// semantics): a card is pending until a confirmation_result, an error
// frame, an HTTP 410, or an unexpected stream end locks it.
export type ConfirmationStatus =
  | "pending"
  | "approved"
  | "denied"
  | "expired"
  | "error";

// SPEC-080 R-7: clarification card lifecycle — pending until a
// clarification_result, an error frame, an HTTP 410, or an unexpected stream
// end locks it. The resolved state is "answered" (the read-only analogue of
// approved/denied); a clarification is owner-answered in-line, never routed to
// an approver, so there is no denied state.
export type ClarificationStatus =
  | "pending"
  | "answered"
  | "expired"
  | "error";

// SPEC-037 R-6: read-only receipt view-model for one signed execution
// closing an approved call; seeded from session-detail records, never
// produced by the live stream.
export type ExecutionReceiptStatus =
  | "requested"
  | "succeeded"
  | "failed"
  | "timeout"
  | "rejected";

export interface ExecutionReceipt {
  executionId: string;
  callId: string;
  toolName: string;
  status: ExecutionReceiptStatus;
  digestMatch?: boolean | null;
  rejectReason?: string;
  // SPEC-063 R-5a: the owner-scoped recovery projection for this execution,
  // seeded from the session-detail row. Read-only and never an original
  // response; undefined on live cards, legacy rows, and inbox records.
  recovery?: ExecutionRecovery;
}
