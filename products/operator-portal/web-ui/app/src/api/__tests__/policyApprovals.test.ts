// Policy-center approval inbox client tests (SPEC-090 R-5): the inbox maps
// the delivered approval field set verbatim and normalizes a sparse payload,
// the query params forward the SPEC-036 R-4 pagination, and a decision rides
// a plain POST whose 409 already_resolved surfaces as an ApiError the hook
// detects (the winner's truthful outcome then arrives via refresh).
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../client";
import { decidePolicyApproval, getPolicyApprovalsInbox } from "../policyApprovals";

afterEach(() => {
  vi.unstubAllGlobals();
});

const INBOX = {
  pending: [
    {
      approval_id: "apr-1",
      status: "pending",
      tool: "kubernetes.restart_deployment",
      requested_by: "alice",
      created_at: "2027-01-02T00:00:00Z",
      target: { namespace: "prod", deployment: "api" },
      reason: "restart during incident",
      policy_matched_rule: "require-approval-prod-writes",
      expires_at: "2027-01-02T00:10:00Z",
    },
  ],
  history: [
    {
      approval_id: "apr-0",
      status: "approved",
      tool: "kubernetes.get_pod_logs",
      requested_by: "bob",
      created_at: "2027-01-01T23:00:00Z",
      approver: "carol",
      decided_at: "2027-01-01T23:01:00Z",
    },
  ],
  history_total: 1,
};

describe("getPolicyApprovalsInbox", () => {
  it("maps a full inbox payload verbatim and forwards pagination params", async () => {
    let seenUrl = "";
    vi.stubGlobal("fetch", (url: string) => {
      seenUrl = url;
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(INBOX) });
    });
    const inbox = await getPolicyApprovalsInbox({ historyLimit: 5, historyOffset: 2 });
    expect(seenUrl).toContain("/api/v1/policy-approvals/inbox?");
    expect(seenUrl).toContain("history_limit=5");
    expect(seenUrl).toContain("history_offset=2");
    expect(inbox.pending).toHaveLength(1);
    expect(inbox.pending[0]).toMatchObject({
      approval_id: "apr-1",
      tool: "kubernetes.restart_deployment",
      policy_matched_rule: "require-approval-prod-writes",
    });
    expect(inbox.history_total).toBe(1);
  });

  it("defaults pagination to limit 10 / offset 0", async () => {
    let seenUrl = "";
    vi.stubGlobal("fetch", (url: string) => {
      seenUrl = url;
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
    });
    const inbox = await getPolicyApprovalsInbox();
    expect(seenUrl).toContain("history_limit=10");
    expect(seenUrl).toContain("history_offset=0");
    // A sparse payload normalizes to empty lists and an honest zero total —
    // never undefined leaking into the view.
    expect(inbox).toEqual({ pending: [], history: [], history_total: 0 });
  });

  it("throws ApiError on a non-2xx response (outage, never an empty inbox)", async () => {
    vi.stubGlobal("fetch", () =>
      Promise.resolve({ ok: false, status: 502, statusText: "Bad Gateway", json: () => Promise.resolve({}) }),
    );
    await expect(getPolicyApprovalsInbox()).rejects.toBeInstanceOf(ApiError);
    await expect(getPolicyApprovalsInbox()).rejects.toMatchObject({ status: 502 });
  });
});

describe("decidePolicyApproval", () => {
  it("POSTs the decision body and maps a settled result", async () => {
    let seenInit: RequestInit | undefined;
    let seenUrl = "";
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      seenUrl = url;
      seenInit = init;
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () =>
          Promise.resolve({ approval_id: "apr-1", status: "approved", approver: "carol" }),
      });
    });
    const result = await decidePolicyApproval("apr-1", "approve", "looks safe");
    expect(seenUrl).toContain("/api/v1/policy-approvals/apr-1/decision");
    expect(seenInit?.method).toBe("POST");
    expect(JSON.parse(String(seenInit?.body))).toEqual({ decision: "approve", reason: "looks safe" });
    expect(result).toMatchObject({ approval_id: "apr-1", status: "approved" });
  });

  it("omits reason from the body when not supplied", async () => {
    let seenInit: RequestInit | undefined;
    vi.stubGlobal("fetch", (_url: string, init?: RequestInit) => {
      seenInit = init;
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ approval_id: "apr-1", status: "denied" }) });
    });
    await decidePolicyApproval("apr-1", "deny");
    expect(JSON.parse(String(seenInit?.body))).toEqual({ decision: "deny" });
  });

  it("surfaces a 409 already_resolved as an ApiError the hook detects", async () => {
    vi.stubGlobal("fetch", () =>
      Promise.resolve({
        ok: false,
        status: 409,
        statusText: "Conflict",
        json: () =>
          Promise.resolve({
            detail: { reason: "already_resolved", status: "denied", approver: "someone.else" },
          }),
      }),
    );
    await expect(decidePolicyApproval("apr-1", "approve")).rejects.toBeInstanceOf(ApiError);
    await expect(decidePolicyApproval("apr-1", "approve")).rejects.toMatchObject({ status: 409 });
  });
});
