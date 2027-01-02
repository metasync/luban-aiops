// Policy-center approval inbox view (SPEC-090 R-5): the operator surface for
// the tenth product's approvals. A DISTINCT view from the SPEC-031
// confirmation inbox (ApprovalsView stays byte-frozen) because it is a
// distinct resource with its own record shape. Cards are metadata only —
// requester, tool, target, reason, matched rule, and a live TTL countdown
// from expires_at — with no session deep-link (ratified OQ-5). Decisions ride
// the plain POST proxy; a 409 already_resolved renders the winner's truthful
// outcome via a refresh (SPEC-087 UX), a 403 renders the denial reason, and a
// 502/503 renders an honest outage state — never a fabricated empty inbox.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Card, Empty, Pagination, Space, Spin, Tabs, Tag, Typography } from "antd";
import { CheckOutlined, CloseOutlined, ReloadOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import relativeTime from "dayjs/plugin/relativeTime";
import { ApiError } from "../../api/client";
import {
  decidePolicyApproval,
  getPolicyApprovalsInbox,
  type PolicyApprovalRecord,
} from "../../api/policyApprovals";
import { useAuth } from "../../auth/AuthContext";
import { APPROVAL_DECIDER_ROLES, hasAnyRole } from "../../roles";

dayjs.extend(relativeTime);

const POLL_INTERVAL_MS = 30_000;
const HISTORY_PAGE_SIZE = 10;
const TICK_MS = 1_000;

const STATUS_COLOR: Record<PolicyApprovalRecord["status"], string> = {
  pending: "gold",
  approved: "green",
  denied: "red",
  expired: "default",
};

function targetSummary(target?: Record<string, unknown>): string | null {
  if (!target) return null;
  const entries = Object.entries(target).filter(([, v]) => v !== null && v !== undefined);
  if (entries.length === 0) return null;
  return entries.map(([k, v]) => `${k}=${String(v)}`).join(" · ");
}

// A live "expires in" countdown from expires_at, honest to the second and
// frozen at "expired" once past TTL (the server sweep is the authority; this
// is only the visible cue).
function useNow(enabled: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!enabled) return;
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, [enabled]);
  return now;
}

function ttlLabel(expiresAt: string | undefined, now: number): string | null {
  if (!expiresAt) return null;
  const diffMs = dayjs(expiresAt).valueOf() - now;
  if (diffMs <= 0) return "expired";
  const secs = Math.floor(diffMs / 1000);
  const mins = Math.floor(secs / 60);
  if (mins >= 1) return `expires in ${mins}m ${secs % 60}s`;
  return `expires in ${secs}s`;
}

export interface PolicyApprovalsInboxState {
  pending: PolicyApprovalRecord[];
  history: PolicyApprovalRecord[];
  historyTotal: number;
  historyOffset: number;
  loading: boolean;
  error: string | null;
  conflict: string | null;
  busyApprovalId: string | null;
  unavailable: boolean;
  refresh: () => Promise<void>;
  setPageOffset: (offset: number) => void;
  decide: (approvalId: string, decision: "approve" | "deny", reason?: string) => Promise<void>;
}

// One inbox per signed-in decider: App owns the hook so the nav badge and the
// view share a single poll (30s + window focus), mirroring useApprovalsInbox.
export function usePolicyApprovalsInbox(enabled: boolean): PolicyApprovalsInboxState {
  const { username } = useAuth();
  const [pending, setPending] = useState<PolicyApprovalRecord[]>([]);
  const [history, setHistory] = useState<PolicyApprovalRecord[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<string | null>(null);
  const [busyApprovalId, setBusyApprovalId] = useState<string | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const historyOffsetRef = useRef(0);
  const pendingRef = useRef<PolicyApprovalRecord[]>([]);
  pendingRef.current = pending;

  const refresh = useCallback(async () => {
    try {
      const data = await getPolicyApprovalsInbox({
        historyLimit: HISTORY_PAGE_SIZE,
        historyOffset: historyOffsetRef.current,
      });
      setPending(data.pending);
      setHistory(data.history);
      setHistoryTotal(data.history_total);
      setError(null);
      setUnavailable(false);
    } catch (err) {
      // A 502/503 is an outage, never an empty inbox: keep the last good
      // lists and surface a distinct unavailable state (R-5).
      if (err instanceof ApiError && (err.status === 502 || err.status === 503)) {
        setUnavailable(true);
        setError(
          err.status === 503
            ? "Policy-center approval inbox is not configured on this gateway."
            : "Policy-center is unreachable. Showing the last loaded inbox.",
        );
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      setPending([]);
      setHistory([]);
      setHistoryTotal(0);
      historyOffsetRef.current = 0;
      setHistoryOffset(0);
      setLoading(false);
      return;
    }
    void refresh();
    const timer = setInterval(() => void refresh(), POLL_INTERVAL_MS);
    const onFocus = () => void refresh();
    window.addEventListener("focus", onFocus);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [enabled, refresh]);

  const setPageOffset = useCallback(
    (offset: number) => {
      historyOffsetRef.current = offset;
      setHistoryOffset(offset);
      void refresh();
    },
    [refresh],
  );

  const decide = useCallback(
    async (approvalId: string, decision: "approve" | "deny", reason?: string) => {
      const record = pendingRef.current.find(
        (entry) => entry.approval_id === approvalId && entry.status === "pending",
      );
      if (!record || busyApprovalId) return;
      setBusyApprovalId(approvalId);
      setConflict(null);
      try {
        const result = await decidePolicyApproval(approvalId, decision, reason);
        const updated: PolicyApprovalRecord = {
          ...record,
          status: result.status,
          approver: result.approver ?? username ?? undefined,
          decided_at: result.decided_at ?? new Date().toISOString(),
        };
        setPending((current) =>
          current.filter((entry) => entry.approval_id !== approvalId),
        );
        if (historyOffsetRef.current === 0) {
          setHistory((current) => [updated, ...current]);
          setHistoryTotal((current) => current + 1);
        }
        void refresh();
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          // Lost the race: another approver resolved it first. The refresh
          // brings back the winner's truthful settled record (SPEC-087 UX).
          setConflict(
            "This approval was already resolved by another approver. Refreshing to show the recorded outcome.",
          );
          setPending((current) =>
            current.filter((entry) => entry.approval_id !== approvalId),
          );
          void refresh();
        } else if (err instanceof ApiError && err.status === 403) {
          setError(err.detail ?? "You are not permitted to decide this approval.");
        } else {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        setBusyApprovalId(null);
      }
    },
    [busyApprovalId, refresh, username],
  );

  return {
    pending,
    history,
    historyTotal,
    historyOffset,
    loading,
    error,
    conflict,
    busyApprovalId,
    unavailable,
    refresh,
    setPageOffset,
    decide,
  };
}

function ApprovalCard({
  record,
  inbox,
  canDecide,
  now,
}: {
  record: PolicyApprovalRecord;
  inbox: PolicyApprovalsInboxState;
  canDecide: boolean;
  now: number;
}) {
  const target = targetSummary(record.target);
  const ttl = record.status === "pending" ? ttlLabel(record.expires_at, now) : null;
  const actionable = canDecide && record.status === "pending";
  return (
    <Card
      size="small"
      className="policy-approval-card"
      style={{ marginBottom: 8 }}
      title={
        <Space size={8} wrap>
          <Typography.Text strong>{record.tool}</Typography.Text>
          <Tag color={STATUS_COLOR[record.status]}>{record.status}</Tag>
          {ttl ? (
            <Tag color={ttl === "expired" ? "default" : "volcano"}>{ttl}</Tag>
          ) : null}
        </Space>
      }
      extra={
        actionable ? (
          <Space>
            <Button
              size="small"
              type="primary"
              icon={<CheckOutlined />}
              loading={inbox.busyApprovalId === record.approval_id}
              onClick={() => void inbox.decide(record.approval_id, "approve")}
            >
              Approve
            </Button>
            <Button
              size="small"
              danger
              icon={<CloseOutlined />}
              loading={inbox.busyApprovalId === record.approval_id}
              onClick={() => void inbox.decide(record.approval_id, "deny")}
            >
              Deny
            </Button>
          </Space>
        ) : null
      }
    >
      <Space orientation="vertical" size={2} style={{ width: "100%" }}>
        <Typography.Text type="secondary">
          Requested by {record.requested_by}
          {record.on_behalf_of ? ` on behalf of ${record.on_behalf_of}` : ""}
        </Typography.Text>
        {target ? <Typography.Text>Target: {target}</Typography.Text> : null}
        {record.reason ? <Typography.Text>Reason: {record.reason}</Typography.Text> : null}
        {record.policy_matched_rule ? (
          <Typography.Text type="secondary">
            Matched rule: {record.policy_matched_rule}
          </Typography.Text>
        ) : null}
        <Typography.Text type="secondary">
          Created {dayjs(record.created_at).fromNow()}
          {record.decided_at ? ` · decided ${dayjs(record.decided_at).fromNow()}` : ""}
          {record.approver ? ` by ${record.approver}` : ""}
        </Typography.Text>
      </Space>
    </Card>
  );
}

export default function PolicyApprovalsView({
  inbox,
}: {
  inbox: PolicyApprovalsInboxState;
}) {
  const { roles } = useAuth();
  const canDecide = hasAnyRole(roles, APPROVAL_DECIDER_ROLES);
  const now = useNow(!inbox.unavailable && inbox.pending.length > 0);
  const historyPages = Math.max(1, Math.ceil(inbox.historyTotal / HISTORY_PAGE_SIZE));
  const currentPage = Math.min(
    Math.floor(inbox.historyOffset / HISTORY_PAGE_SIZE) + 1,
    historyPages,
  );
  const pending = useMemo(
    () => inbox.pending.filter((record) => record.status === "pending"),
    [inbox.pending],
  );

  useEffect(() => {
    const maxOffset = (historyPages - 1) * HISTORY_PAGE_SIZE;
    if (inbox.historyOffset > maxOffset) {
      inbox.setPageOffset(maxOffset);
    }
  }, [historyPages, inbox]);

  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          Policy approvals
        </Typography.Title>
        <Button
          size="small"
          icon={<ReloadOutlined />}
          onClick={() => void inbox.refresh()}
          aria-label="Refresh policy approvals"
        >
          Refresh
        </Button>
      </div>
      <Typography.Text type="secondary" style={{ display: "block", margin: "4px 0 12px" }}>
        Policy-center approvals park here until decided — unanswered requests
        expire at their TTL. Your own bearer authorizes each decision, so
        policy-center attributes the verdict to you.
      </Typography.Text>
      {inbox.conflict ? (
        <Alert
          type="info"
          showIcon
          title={inbox.conflict}
          style={{ marginBottom: 12 }}
          closable
        />
      ) : null}
      {inbox.error ? (
        <Alert
          type={inbox.unavailable ? "error" : "warning"}
          showIcon
          title={inbox.error}
          style={{ marginBottom: 12 }}
        />
      ) : null}
      <Spin spinning={inbox.loading}>
        <Tabs
          defaultActiveKey="pending"
          items={[
            {
              key: "pending",
              label: `Pending (${pending.length})`,
              children:
                pending.length === 0 ? (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description="No policy approvals are waiting for a decision."
                  />
                ) : (
                  pending.map((record) => (
                    <ApprovalCard
                      key={record.approval_id}
                      record={record}
                      inbox={inbox}
                      canDecide={canDecide}
                      now={now}
                    />
                  ))
                ),
            },
            {
              key: "history",
              label: `History (${inbox.historyTotal})`,
              children:
                inbox.historyTotal === 0 ? (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description="No policy approval decisions yet."
                  />
                ) : (
                  <>
                    {inbox.history.map((record) => (
                      <ApprovalCard
                        key={record.approval_id}
                        record={record}
                        inbox={inbox}
                        canDecide={canDecide}
                        now={now}
                      />
                    ))}
                    {historyPages > 1 ? (
                      <div style={{ display: "flex", justifyContent: "flex-end" }}>
                        <Pagination
                          size="small"
                          current={currentPage}
                          pageSize={HISTORY_PAGE_SIZE}
                          total={inbox.historyTotal}
                          showSizeChanger={false}
                          onChange={(page) => inbox.setPageOffset((page - 1) * HISTORY_PAGE_SIZE)}
                          aria-label="Policy approval history pages"
                        />
                      </div>
                    ) : null}
                  </>
                ),
            },
          ]}
        />
      </Spin>
    </div>
  );
}
