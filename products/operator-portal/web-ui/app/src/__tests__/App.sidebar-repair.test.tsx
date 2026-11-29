// Sidebar repair regression tests (antd 6.7.2 cssinjs batch-cleanup bug).
//
// antd 6.7.2's cssinjs can batch-remove the Menu css-var definition block
// while the Menu stays mounted (any view switch triggers the sweep), leaving
// var()-driven row metrics invalid: rows collapse to line-height 0 and the
// sidebar renders as icon-only garbage until a theme toggle re-injects the
// styles. The portal carries two guards:
//   1. App.tsx remounts the Menu on view switch (key={active}) so antd
//      re-registers the evicted block;
//   2. global.css pins the row metrics with literal var() fallbacks so the
//      sidebar stays readable even inside the eviction window.
// A third guard reconciles the Sider lg breakpoint from live window width on
// resize, because Safari can leave matchMedia stale across fullscreen
// transitions (Sider then reports "below lg" at full width).
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { SessionWorkspace } from "../sessions/useSessionWorkspace";

const { mockUseAuth, mockUseSessionWorkspace } = vi.hoisted(() => ({
  mockUseAuth: vi.fn(),
  mockUseSessionWorkspace: vi.fn(),
}));

vi.mock("../auth/AuthContext", () => ({ useAuth: mockUseAuth }));

vi.mock("../sessions/useSessionWorkspace", () => ({
  useSessionWorkspace: mockUseSessionWorkspace,
}));

// Views are inert markers: this suite asserts shell behavior only.
vi.mock("../views/control/ApprovalsView", () => ({
  default: () => <div data-testid="approvals-view" />,
  useApprovalsInbox: () => ({ pendingCount: 0 }),
}));
vi.mock("../chat/ChatView", () => ({
  default: () => <div data-testid="chat-view" />,
}));
vi.mock("../views/workspace/DocumentsView", () => ({
  default: () => <div data-testid="documents-view" />,
}));
vi.mock("../views/audit/AuditView", () => ({
  default: () => <div data-testid="audit-view" />,
}));
vi.mock("../views/control/PermissionsView", () => ({
  default: () => <div data-testid="permissions-view" />,
}));
vi.mock("../views/control/SettingsView", () => ({
  default: () => <div data-testid="settings-view" />,
}));
vi.mock("../views/control/SkillsView", () => ({
  default: () => <div data-testid="skills-view" />,
}));
vi.mock("../views/control/ToolsView", () => ({
  default: () => <div data-testid="tools-view" />,
}));
vi.mock("../views/incidents/IncidentsView", () => ({
  default: () => <div data-testid="incidents-view" />,
}));

function workspaceStub(): SessionWorkspace {
  return {
    sessions: [],
    loading: false,
    error: null,
    activeSessionId: null,
    setActiveSessionId: vi.fn(),
    refresh: vi.fn(async () => {}),
    createAndOpen: vi.fn(async () => null),
    createDevelopmentSession: vi.fn(async () => ({ ok: true, sessionId: null })),
    remove: vi.fn(async () => ({ ok: true })),
    rename: vi.fn(async () => ({ ok: true })),
    pinned: [],
    pinIncidentSession: vi.fn(() => "incident-1"),
  } as unknown as SessionWorkspace;
}

const stub = workspaceStub();

function signIn() {
  mockUseAuth.mockReturnValue({
    booting: false,
    session: { access_token: "token" },
    authError: null,
    username: "luban-admin",
    roles: ["platform-admin"],
    login: vi.fn(async () => {}),
    logout: vi.fn(async () => {}),
  });
}

function resizeTo(width: number) {
  // jsdom never evaluates media queries, so mirror what a real browser does
  // around a resize event: the live width changes, listeners then reconcile.
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    value: width,
  });
  act(() => {
    window.dispatchEvent(new Event("resize"));
  });
}

const globalStyles = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), "../theme/global.css"),
  "utf8",
);

beforeEach(() => {
  mockUseAuth.mockReset();
  mockUseSessionWorkspace.mockReset();
  mockUseSessionWorkspace.mockReturnValue(stub);
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    value: 1440,
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("sidebar repair — cssinjs css-var eviction guards", () => {
  it("remounts the sider Menu on view switch so antd re-registers evicted styles", async () => {
    signIn();
    const { container } = render(<App />);
    const menu = container.querySelector(".ant-layout-sider .ant-menu");
    expect(menu).not.toBeNull();
    // Tag the live node: a remount must replace it, dropping the tag.
    menu?.setAttribute("data-repair-probe", "chat");

    await act(async () => {
      fireEvent.click(screen.getAllByText("Audit trail")[0]);
    });

    const menuAfter = container.querySelector(".ant-layout-sider .ant-menu");
    expect(menuAfter).not.toBeNull();
    expect(menuAfter?.getAttribute("data-repair-probe")).toBeNull();
    expect(screen.getByTestId("audit-view")).toBeTruthy();
  });

  it("reconciles the Sider breakpoint from live width when matchMedia goes stale", () => {
    signIn();
    const { container } = render(<App />);
    const sider = () => container.querySelector(".ant-layout-sider");
    expect(sider()?.classList.contains("ant-layout-sider-collapsed")).toBe(false);

    // Shrink below the lg breakpoint: the Sider must fold.
    resizeTo(900);
    expect(sider()?.classList.contains("ant-layout-sider-collapsed")).toBe(true);

    // Grow back: a stale MediaQueryList would keep reporting "broken", but
    // the resize reconciliation must unfold the Sider again.
    resizeTo(1440);
    expect(sider()?.classList.contains("ant-layout-sider-collapsed")).toBe(false);
  });

  it("pins menu row metrics in global.css with literal var() fallbacks", () => {
    // The eviction window leaves --ant-menu-* undefined; the fallbacks keep
    // rows at their 40px geometry instead of collapsing to line-height 0.
    expect(globalStyles).toContain("var(--ant-menu-item-height, 40px) !important");
    expect(globalStyles).toContain(
      "var(--ant-menu-group-title-line-height, 1.5714) !important",
    );
  });
});
