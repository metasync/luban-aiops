// Policy-center approval inbox API client (SPEC-090 R-5, consuming the R-3
// gateway proxy). A distinct resource from the SPEC-031 confirmation inbox,
// so it carries its own honest vocabulary and its own record shape — exactly
// the delivered approval.schema.json field set. Metadata only; the gateway
// re-enforces policy_approvals:list / policy_approvals:decide on every call.
// The pending queue arrives complete while history pages server-side
// (history_limit + history_offset + history_total, the SPEC-036 R-4 posture).
import { requestJson } from "./client";

// Exactly the approval.schema.json field set — required core plus the
// optional fields serialize() emits only when present.
export interface PolicyApprovalRecord {
  approval_id: string;
  status: "pending" | "approved" | "denied" | "expired";
  tool: string;
  requested_by: string;
  created_at: string;
  target?: Record<string, unknown>;
  idempotency_key?: string;
  on_behalf_of?: string;
  reason?: string;
  approver?: string;
  policy_matched_rule?: string;
  expires_at?: string;
  decided_at?: string;
}

export interface PolicyApprovalsInboxResponse {
  pending: PolicyApprovalRecord[];
  history: PolicyApprovalRecord[];
  history_total: number;
}

export interface PolicyApprovalsInboxQuery {
  historyLimit?: number;
  historyOffset?: number;
  signal?: AbortSignal;
}

export async function getPolicyApprovalsInbox(
  query: PolicyApprovalsInboxQuery = {},
): Promise<PolicyApprovalsInboxResponse> {
  const params = new URLSearchParams({
    history_limit: String(query.historyLimit ?? 10),
    history_offset: String(query.historyOffset ?? 0),
  });
  const response = await requestJson<PolicyApprovalsInboxResponse>(
    `/api/v1/policy-approvals/inbox?${params.toString()}`,
    { signal: query.signal },
  );
  return {
    pending: response.pending ?? [],
    history: response.history ?? [],
    history_total: response.history_total ?? 0,
  };
}

export interface PolicyDecisionResult {
  approval_id: string;
  status: PolicyApprovalRecord["status"];
  approver?: string;
  decided_at?: string;
  reason?: string;
}

// The decision rides a plain POST proxy (no stream): the caller's own human
// bearer is forwarded unchanged, so policy-center attributes the verdict to
// the real decider. A 409 already_resolved surfaces as an ApiError whose
// status the hook detects — the winner's truthful outcome then arrives via
// the refreshed history (SPEC-087 UX).
export async function decidePolicyApproval(
  approvalId: string,
  decision: "approve" | "deny",
  reason?: string,
): Promise<PolicyDecisionResult> {
  return requestJson<PolicyDecisionResult>(
    `/api/v1/policy-approvals/${encodeURIComponent(approvalId)}/decision`,
    {
      method: "POST",
      body: reason !== undefined ? { decision, reason } : { decision },
    },
  );
}
