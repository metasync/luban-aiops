// Draft-as-skill session action tests (SPEC-044 R-5, rewired by
// SPEC-045 R-5): role-matrix visibility (client-side mirror of
// allow-operators-skill-draft; the gateway re-enforces
// session:skill_draft regardless), the busy state, the shared preview
// modal opening with the mode badge instead of a blind download, and
// the structured 403/502/503 error toasts.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DraftAsSkillButton, PlanSkillDraftButton } from "../ChatView";

const { mockUseAuth, mockCreateSkillDraft, mockListPlans, mockPlanDraft } = vi.hoisted(() => ({
  mockUseAuth: vi.fn(),
  mockCreateSkillDraft: vi.fn(),
  mockListPlans: vi.fn(),
  mockPlanDraft: vi.fn(),
}));

vi.mock("../../auth/AuthContext", () => ({ useAuth: mockUseAuth }));
vi.mock("../../api/sessions", () => ({
  createSkillDraft: mockCreateSkillDraft,
  listPlanExports: mockListPlans,
  createPlanSkillDraft: mockPlanDraft,
  // ChatView imports the session fetch too; keep the binding present.
  getSession: vi.fn(),
}));

const DRAFT_RESPONSE = {
  markdown: "---\ntitle: \"Restart checkout\"\n---\n\nBody\n",
  mode: "generated",
  validation: "passed",
  suggested_filename: "restart-checkout.md",
};

function useRoles(roles: string[]) {
  mockUseAuth.mockReturnValue({ roles });
}

beforeEach(() => {
  // Call counts must not leak between tests (restoreAllMocks does not
  // clear vi.fn instances created in vi.hoisted).
  mockCreateSkillDraft.mockReset();
  mockListPlans.mockReset();
  mockPlanDraft.mockReset();
  mockUseAuth.mockReset();
  // jsdom lacks the Blob-URL surface the SPEC-040 R-4 download uses.
  URL.createObjectURL = vi.fn(() => "blob:mock");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const HISTORY = { plans: [{ plan_id: "plan-1", summary: "Restore checkout", outcome: "completed",
  stage: 1, step_count: 2, recorded_at: "2026-12-04T00:00:00Z" }] };
const PLAN_DRAFT = { ...DRAFT_RESPONSE, mode: "plan", markdown:
  "# Recovery\n\n## Step 1: Restart pod\nExpected postcondition: Pod is healthy\nExecution: completed; postcondition: confirmed\n\n" +
  "## Step 2: Restart deployment\nExpected postcondition: Deployment is healthy\nExecution: completed; postcondition: not_checked\n" };

async function openPlanMenu() {
  await act(async () => { fireEvent.click(screen.getByText("Save as skill draft")); });
  return screen.findByText("Restore checkout — completed · 2 steps");
}

describe("PlanSkillDraftButton (SPEC-081 R-10)", () => {
  beforeEach(() => {
    mockUseAuth.mockReturnValue({ username: "alice", roles: ["operator"] });
    mockListPlans.mockResolvedValue(HISTORY);
    mockPlanDraft.mockResolvedValue(PLAN_DRAFT);
  });

  it.each(["operator", "approver", "platform-admin"])("shows owner history for %s", async (role) => {
    mockUseAuth.mockReturnValue({ username: "alice", roles: [role] });
    render(<PlanSkillDraftButton sessionId="ses-1" settling={false} />);
    expect(await screen.findByText("Save as skill draft")).toBeTruthy();
    expect(mockListPlans).toHaveBeenCalledWith("ses-1", expect.any(AbortSignal));
  });

  it.each(["read-only-observer", "developer", "auditor"])("hides and skips requests for %s", async (role) => {
    mockUseAuth.mockReturnValue({ username: "alice", roles: [role] });
    await act(async () => { render(<PlanSkillDraftButton sessionId="ses-1" settling={false} />); });
    expect(mockListPlans).not.toHaveBeenCalled();
    expect(screen.queryByText("Save as skill draft")).toBeNull();
  });

  it.each(["foreign", "empty"])("hides unavailable %s history", async (kind) => {
    if (kind === "foreign") mockListPlans.mockRejectedValue(new Error("403"));
    else mockListPlans.mockResolvedValue({ plans: [] });
    await act(async () => { render(<PlanSkillDraftButton sessionId="ses-1" settling={false} />); });
    expect(screen.queryByText("Save as skill draft")).toBeNull();
    expect(mockPlanDraft).not.toHaveBeenCalled();
  });

  it("previews ordered outcomes without download; discard leaves no artifact", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<PlanSkillDraftButton sessionId="ses-1" settling={false} />);
    await screen.findByText("Save as skill draft");
    const item = await openPlanMenu();
    await act(async () => { fireEvent.click(item); });
    expect(mockPlanDraft).toHaveBeenCalledWith("ses-1", "plan-1", expect.any(AbortSignal));
    expect(await screen.findByText("plan template · proposal only")).toBeTruthy();
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("Pod is healthy");
    expect(dialog.textContent).toContain("postcondition: not_checked");
    expect(dialog.textContent!.indexOf("Step 1")).toBeLessThan(dialog.textContent!.indexOf("Step 2"));
    expect(click).not.toHaveBeenCalled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByText("Discard")); });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("prevents duplicate generation and drops a late result on session change", async () => {
    let release!: (value: typeof PLAN_DRAFT) => void;
    mockPlanDraft.mockReturnValue(new Promise((resolve) => { release = resolve; }));
    const view = render(<PlanSkillDraftButton sessionId="ses-1" settling={false} />);
    await screen.findByText("Save as skill draft");
    const item = await openPlanMenu();
    await act(async () => { fireEvent.click(item); fireEvent.click(item); });
    expect(mockPlanDraft).toHaveBeenCalledTimes(1);
    const signal = mockPlanDraft.mock.calls[0][2] as AbortSignal;
    await act(async () => { view.rerender(<PlanSkillDraftButton sessionId="ses-2" settling={false} />); });
    expect(signal.aborted).toBe(true);
    await act(async () => { release(PLAN_DRAFT); });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("drops late history on identity change and refreshes only when settled", async () => {
    let release!: (value: typeof HISTORY) => void;
    mockListPlans.mockReturnValueOnce(new Promise((resolve) => { release = resolve; }));
    const view = render(<PlanSkillDraftButton sessionId="ses-1" settling={false} />);
    const signal = mockListPlans.mock.calls[0][1] as AbortSignal;
    mockUseAuth.mockReturnValue({ username: "bob", roles: ["operator"] });
    await act(async () => { view.rerender(<PlanSkillDraftButton sessionId="ses-1" settling />); });
    expect(signal.aborted).toBe(true);
    expect(mockListPlans).toHaveBeenCalledTimes(1);
    await act(async () => { release(HISTORY); });
    expect(screen.queryByText("Save as skill draft")).toBeNull();
    await act(async () => { view.rerender(<PlanSkillDraftButton sessionId="ses-1" settling={false} />); });
    expect(mockListPlans).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("Save as skill draft")).toBeTruthy();
  });
});

describe("DraftAsSkillButton (SPEC-044 R-5)", () => {
  it.each([["operator"], ["approver"], ["platform-admin"]])(
    "renders for %s",
    (role) => {
      useRoles([role]);
      render(<DraftAsSkillButton sessionId="ses-1" />);
      expect(screen.getByLabelText("Draft as skill")).toBeTruthy();
    },
  );

  it.each([["read-only-observer"], ["developer"], ["auditor"]])(
    "stays hidden for %s",
    (role) => {
      useRoles([role]);
      render(<DraftAsSkillButton sessionId="ses-1" />);
      expect(screen.queryByLabelText("Draft as skill")).toBeNull();
    },
  );

  it("opens the preview modal with the generated badge and no download", async () => {
    useRoles(["operator"]);
    mockCreateSkillDraft.mockResolvedValue(DRAFT_RESPONSE);
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    render(<DraftAsSkillButton sessionId="ses-1" />);
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Draft as skill"));
    });
    expect(mockCreateSkillDraft).toHaveBeenCalledWith("ses-1");
    // Preview first: nothing downloads until the modal's Download .md.
    expect(clickSpy).not.toHaveBeenCalled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    expect(await screen.findByText("Skill draft preview")).toBeTruthy();
    expect(screen.getByText("generated")).toBeTruthy();
    expect(screen.getByText("restart-checkout.md")).toBeTruthy();
    expect(
      screen.getByLabelText("Download skill draft markdown"),
    ).toBeTruthy();
  });

  it("badges the facts-only skeleton mode in the preview modal", async () => {
    useRoles(["operator"]);
    mockCreateSkillDraft.mockResolvedValue({
      ...DRAFT_RESPONSE,
      mode: "skeleton",
      suggested_filename: "session-skill-draft.md",
    });
    render(<DraftAsSkillButton sessionId="ses-quiet" />);
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Draft as skill"));
    });
    expect(await screen.findByText("Skill draft preview")).toBeTruthy();
    expect(screen.getByText("facts-only skeleton")).toBeTruthy();
  });

  it("shows the busy state while generation runs", async () => {
    useRoles(["operator"]);
    let release: (value: typeof DRAFT_RESPONSE) => void = () => {};
    mockCreateSkillDraft.mockReturnValue(
      new Promise((resolve) => {
        release = resolve;
      }),
    );
    render(<DraftAsSkillButton sessionId="ses-1" />);
    const button = screen.getByLabelText("Draft as skill");
    await act(async () => {
      fireEvent.click(button);
    });
    // The antd loading state disables re-entry while generation runs.
    expect(button.closest("button")?.className).toContain("ant-btn-loading");
    fireEvent.click(button);
    expect(mockCreateSkillDraft).toHaveBeenCalledTimes(1);
    await act(async () => {
      release(DRAFT_RESPONSE);
    });
    expect(button.closest("button")?.className).not.toContain(
      "ant-btn-loading",
    );
  });

  it("maps a 403 to the role-denial toast without opening the preview", async () => {
    useRoles(["operator"]);
    const { ApiError } = await import("../../api/client");
    mockCreateSkillDraft.mockRejectedValue(
      new ApiError(403, "Request failed: 403 Forbidden"),
    );
    render(<DraftAsSkillButton sessionId="ses-1" />);
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Draft as skill"));
    });
    expect(screen.queryByText("Skill draft preview")).toBeNull();
    expect(
      await screen.findByText("Your role cannot draft skills from sessions."),
    ).toBeTruthy();
  });

  it("maps a 404 to the session-unavailable toast pointing at the incident", async () => {
    useRoles(["operator"]);
    const { ApiError } = await import("../../api/client");
    mockCreateSkillDraft.mockRejectedValue(
      new ApiError(404, "Request failed: 404 Not Found"),
    );
    render(<DraftAsSkillButton sessionId="incident-inc-1" />);
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Draft as skill"));
    });
    expect(screen.queryByText("Skill draft preview")).toBeNull();
    expect(
      await screen.findByText(
        "This session is no longer available to you (expired or owned by another operator) — draft from the incident detail instead.",
      ),
    ).toBeTruthy();
  });

  it("maps a 503 to the not-configured toast", async () => {
    useRoles(["operator"]);
    const { ApiError } = await import("../../api/client");
    mockCreateSkillDraft.mockRejectedValue(
      new ApiError(503, "Request failed: 503 Service Unavailable"),
    );
    render(<DraftAsSkillButton sessionId="ses-1" />);
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Draft as skill"));
    });
    expect(
      await screen.findByText("Skill validation is not configured right now."),
    ).toBeTruthy();
  });

  it("maps a 502 to the unreachable toast", async () => {
    useRoles(["operator"]);
    const { ApiError } = await import("../../api/client");
    mockCreateSkillDraft.mockRejectedValue(
      new ApiError(502, "Request failed: 502 Bad Gateway"),
    );
    render(<DraftAsSkillButton sessionId="ses-1" />);
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Draft as skill"));
    });
    expect(
      await screen.findByText(
        "Skill validation is unreachable — no draft returned.",
      ),
    ).toBeTruthy();
  });
});
