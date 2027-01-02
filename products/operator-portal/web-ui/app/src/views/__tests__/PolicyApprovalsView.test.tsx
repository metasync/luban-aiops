// Policy-center approval inbox UI tests (SPEC-090 R-5). Renders the real
// PolicyApprovalsView under jsdom: metadata-only cards (tool, requester,
// target, reason, matched rule, live TTL countdown), decider-gated
// Approve/Deny wiring, Pending/History tabs, and the honest error states —
// a 409 already_resolved conflict notice + refresh, a 403 denial reason, and
// a distinct 502/503 outage banner that never masquerades as an empty inbox.
// The hook's state transitions are exercised directly via renderHook.
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import type { PolicyApprovalRecord } from "../../api/policyApprovals";
import PolicyApprovalsView, {
  usePolicyApprovalsInbox,
  type PolicyApprovalsInboxState,
} from "../control/PolicyApprovalsView";

const { mockUseAuth, mockGetInbox, mockDecide } = vi.hoisted(() => ({
  mockUseAuth: vi.fn(),
  mockGetInbox: vi.fn(),
  mockDecide: vi.fn(),
}));

vi.mock("../../auth/AuthContext", () => ({ useAuth: mockUseAuth }));
vi.mock("../../api/policyApprovals", () => ({
  getPolicyApprovalsInbox: mockGetInbox,
  decidePolicyApproval: mockDecide,
}));

const PENDING: PolicyApprovalRecord = {
  approval_id: "apr-1",
  status: "pending",
  tool: "kubernetes.restart_deployment",
  requested_by: "alice",
  on_behalf_of: "bob",
  created_at: "2027-01-02T00:00:00Z",
  target: { namespace: "prod", deployment: "api" },
  reason: "restart during incident",
  policy_matched_rule: "require-approval-prod-writes",
  expires_at: "2099-01-02T00:10:00Z",
};

const SETTLED: PolicyApprovalRecord = {
  approval_id: "apr-0",
  status: "approved",
  tool: "kubernetes.get_pod_logs",
  requested_by: "bob",
  created_at: "2027-01-01T23:00:00Z",
  approver: "carol",
  decided_at: "2027-01-01T23:01:00Z",
};

function state(overrides: Partial<PolicyApprovalsInboxState> = {}): PolicyApprovalsInboxState {
  return {
    pending: [PENDING],
    history: [],
    historyTotal: 0,
    historyOffset: 0,
    loading: false,
    error: null,
    conflict: null,
    busyApprovalId: null,
    unavailable: false,
    refresh: vi.fn(),
    setPageOffset: vi.fn(),
    decide: vi.fn(),
    ...overrides,
  };
}

beforeEach(() => {
  mockUseAuth.mockReset();
  mockUseAuth.mockReturnValue({ username: "carol", roles: ["approver"] });
  mockGetInbox.mockReset();
  mockGetInbox.mockResolvedValue({ pending: [PENDING], history: [SETTLED], history_total: 1 });
  mockDecide.mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("PolicyApprovalsView rendering", () => {
  it("renders a metadata-only pending card with a live TTL countdown", () => {
    render(<PolicyApprovalsView inbox={state()} />);
    expect(screen.getByText("kubernetes.restart_deployment")).toBeTruthy();
    expect(screen.getByText(/Requested by alice on behalf of bob/)).toBeTruthy();
    expect(screen.getByText(/namespace=prod/)).toBeTruthy();
    expect(screen.getByText(/Reason: restart during incident/)).toBeTruthy();
    expect(screen.getByText(/Matched rule: require-approval-prod-writes/)).toBeTruthy();
    // expires_at is far future ⇒ a live countdown, never a fabricated value.
    expect(screen.getByText(/expires in/)).toBeTruthy();
    // Metadata only: no session deep-link (ratified OQ-5).
    expect(screen.queryByText(/open session/i)).toBeNull();
  });

  it("wires Approve/Deny to decide for a decider role", () => {
    const inbox = state();
    render(<PolicyApprovalsView inbox={inbox} />);
    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));
    expect(inbox.decide).toHaveBeenCalledWith("apr-1", "approve");
    fireEvent.click(screen.getByRole("button", { name: /Deny/ }));
    expect(inbox.decide).toHaveBeenCalledWith("apr-1", "deny");
  });

  it("hides decision buttons for a non-decider role (gateway re-enforces)", () => {
    mockUseAuth.mockReturnValue({ username: "op", roles: ["operator"] });
    render(<PolicyApprovalsView inbox={state()} />);
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Deny/ })).toBeNull();
  });

  it("shows the History tab with the settled record and total", () => {
    render(
      <PolicyApprovalsView
        inbox={state({ pending: [], history: [SETTLED], historyTotal: 1 })}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: /History \(1\)/ }));
    expect(screen.getByText("kubernetes.get_pod_logs")).toBeTruthy();
    // The settled card names its decider (unique to the history record).
    expect(screen.getByText(/by carol/)).toBeTruthy();
  });

  it("renders the empty pending state honestly", () => {
    render(<PolicyApprovalsView inbox={state({ pending: [] })} />);
    expect(screen.getByText(/No policy approvals are waiting/)).toBeTruthy();
  });

  it("renders a 409 conflict notice and a distinct outage banner", () => {
    const { rerender } = render(
      <PolicyApprovalsView
        inbox={state({ conflict: "already resolved by another approver" })}
      />,
    );
    expect(screen.getByText(/already resolved by another approver/)).toBeTruthy();
    rerender(
      <PolicyApprovalsView
        inbox={state({ unavailable: true, error: "Policy-center is unreachable." })}
      />,
    );
    expect(screen.getByText(/Policy-center is unreachable/)).toBeTruthy();
  });
});

describe("usePolicyApprovalsInbox behavior", () => {
  it("loads the inbox on enable", async () => {
    const { result } = renderHook(() => usePolicyApprovalsInbox(true));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.pending).toHaveLength(1);
    expect(result.current.historyTotal).toBe(1);
    expect(result.current.unavailable).toBe(false);
  });

  it("maps a 409 decide to a conflict notice and refreshes the winner's outcome", async () => {
    // Server truth: the initial load lists the pending; after the lost race
    // the refresh returns the winner's settled (denied) record, no pending.
    mockGetInbox.mockReset();
    mockGetInbox.mockResolvedValueOnce({ pending: [PENDING], history: [SETTLED], history_total: 1 });
    mockGetInbox.mockResolvedValue({
      pending: [],
      history: [{ ...PENDING, status: "denied", approver: "someone.else" }],
      history_total: 2,
    });
    mockDecide.mockRejectedValue(new ApiError(409, "conflict"));
    const { result } = renderHook(() => usePolicyApprovalsInbox(true));
    await waitFor(() => expect(result.current.pending).toHaveLength(1));
    await act(async () => {
      await result.current.decide("apr-1", "approve");
    });
    // decide fires refresh() fire-and-forget; await it settling so no promise
    // outlives cleanup (the React 19/jsdom teardown race, see test/setup.ts).
    await waitFor(() => expect(mockGetInbox).toHaveBeenCalledTimes(2));
    expect(result.current.conflict).toMatch(/already resolved by another approver/);
    expect(result.current.pending).toHaveLength(0);
    // refresh re-reads the server truth: the winner's denied outcome, not a
    // fabricated pending and not the loser's own approve.
    expect(result.current.history[0]).toMatchObject({ status: "denied", approver: "someone.else" });
  });

  it("maps a 403 decide to the denial reason", async () => {
    mockDecide.mockRejectedValue(new ApiError(403, "denied", "self-approval forbidden"));
    const { result } = renderHook(() => usePolicyApprovalsInbox(true));
    await waitFor(() => expect(result.current.pending).toHaveLength(1));
    await act(async () => {
      await result.current.decide("apr-1", "approve");
    });
    expect(result.current.error).toBe("self-approval forbidden");
  });

  it("maps a 502/503 inbox load to a distinct unavailable state, never an empty inbox", async () => {
    for (const status of [502, 503]) {
      mockGetInbox.mockRejectedValue(new ApiError(status, "outage"));
      const { result } = renderHook(() => usePolicyApprovalsInbox(true));
      await waitFor(() => expect(result.current.loading).toBe(false));
      expect(result.current.unavailable).toBe(true);
      expect(result.current.error).toBeTruthy();
      cleanup();
    }
  });

  it("moves a successfully decided approval out of pending into history", async () => {
    // Server truth: after the approve lands, the refresh lists it settled.
    mockGetInbox.mockReset();
    mockGetInbox.mockResolvedValueOnce({ pending: [PENDING], history: [SETTLED], history_total: 1 });
    mockGetInbox.mockResolvedValue({
      pending: [],
      history: [{ ...PENDING, status: "approved", approver: "carol" }],
      history_total: 2,
    });
    mockDecide.mockResolvedValue({ approval_id: "apr-1", status: "approved", approver: "carol" });
    const { result } = renderHook(() => usePolicyApprovalsInbox(true));
    await waitFor(() => expect(result.current.pending).toHaveLength(1));
    await act(async () => {
      await result.current.decide("apr-1", "approve");
    });
    await waitFor(() => expect(mockGetInbox).toHaveBeenCalledTimes(2));
    expect(result.current.pending).toHaveLength(0);
    expect(result.current.history[0]).toMatchObject({ approval_id: "apr-1", status: "approved" });
  });
});
