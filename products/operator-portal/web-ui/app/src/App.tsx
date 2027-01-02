import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuthorizationReturn } from "./sessions/useAuthorizationReturn";
import {
  Alert,
  Avatar,
  Badge,
  Button,
  Drawer,
  Layout,
  Menu,
  Spin,
  Tag,
  Typography,
  type MenuProps,
} from "antd";
import {
  AuditOutlined,
  BulbOutlined,
  CheckSquareOutlined,
  ExperimentOutlined,
  FileTextOutlined,
  LoginOutlined,
  LogoutOutlined,
  MenuOutlined,
  MessageOutlined,
  MoonOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  SunOutlined,
  ToolOutlined,
  WarningOutlined,
} from "@ant-design/icons";
import { useAuth } from "./auth/AuthContext";
import { useThemeMode } from "./theme/ThemeContext";
import ChatView from "./chat/ChatView";
import {
  APPROVAL_DECIDER_ROLES,
  AUDIT_ROLES,
  DOCUMENT_ROLES,
  INCIDENT_VIEW_ROLES,
  STUDIO_ROLES,
  hasAnyRole,
} from "./roles";
import { useSessionWorkspace } from "./sessions/useSessionWorkspace";
import AuditView from "./views/audit/AuditView";
import ApprovalsView, {
  useApprovalsInbox,
} from "./views/control/ApprovalsView";
import PolicyApprovalsView, {
  usePolicyApprovalsInbox,
} from "./views/control/PolicyApprovalsView";
import PermissionsView from "./views/control/PermissionsView";
import DocumentsView from "./views/workspace/DocumentsView";
import SettingsView from "./views/control/SettingsView";
import SkillsView from "./views/control/SkillsView";
import ToolsView from "./views/control/ToolsView";
import IncidentsView from "./views/incidents/IncidentsView";
import { PLATFORM_VERSION } from "./version";

export type ViewId =
  | "chat"
  | "studio"
  | "incidents"
  | "approvals"
  | "policy-approvals"
  | "documents"
  | "audit"
  | "permissions"
  | "tools"
  | "skills"
  | "settings";

// Initials for the user-card avatar: up to two letters from the username,
// split on non-alphanumerics ("luban-admin" -> "LA").
export function userInitials(username: string): string {
  const parts = username.split(/[^a-zA-Z0-9]+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2);
  return parts[0][0] + parts[1][0];
}

// Tracks the antd Sider lg breakpoint (992px): below it the inline sidebar
// auto-collapses and navigation moves into the drawer.
function useNarrowViewport(): boolean {
  const [narrow, setNarrow] = useState(
    () => window.matchMedia("(max-width: 991px)").matches,
  );
  useEffect(() => {
    const query = window.matchMedia("(max-width: 991px)");
    const update = (event: MediaQueryListEvent) => setNarrow(event.matches);
    // Safari can leave the MediaQueryList stale across fullscreen
    // transitions (the Sider then reports "below lg" at full width);
    // resize events still fire, so reconcile from the live width.
    const reconcile = () => setNarrow(window.innerWidth < 992);
    setNarrow(query.matches);
    query.addEventListener("change", update);
    window.addEventListener("resize", reconcile);
    return () => {
      query.removeEventListener("change", update);
      window.removeEventListener("resize", reconcile);
    };
  }, []);
  return narrow;
}

function SidebarContent({
  active,
  onNavigate,
  collapsed,
  pendingApprovals,
  pendingPolicyApprovals,
}: {
  active: ViewId;
  onNavigate: (view: ViewId) => void;
  collapsed: boolean;
  // SPEC-031 R-5: pending-count badge on the Approvals entry; the count
  // shares the inbox poll owned by App (no second request stream).
  pendingApprovals: number;
  // SPEC-090 R-5: pending-count badge on the distinct Policy approvals
  // entry; shares the policy-inbox poll owned by App.
  pendingPolicyApprovals: number;
}) {
  const { username, roles, session, login, logout, authError } = useAuth();
  const { mode, toggleTheme } = useThemeMode();
  // antd 6.7.2 cssinjs batch cleanup can evict the Menu css-var definition
  // block while the Menu stays mounted (any view switch triggers it),
  // leaving var()-driven row metrics invalid: rows collapse to line-height 0
  // and the sidebar renders as icon-only garbage. Remounting the Menu on
  // view switch re-registers its styles; global.css pins the row geometry
  // as a backstop for the eviction window.
  const menuShellRef = useRef<HTMLElement | null>(null);
  const menuHadFocus = useRef(false);
  useEffect(() => {
    if (!menuHadFocus.current) return;
    menuHadFocus.current = false;
    // The remount drops focus to <body>; hand it back to the selected row
    // so keyboard navigation continues where the user left it.
    menuShellRef.current
      ?.querySelector<HTMLElement>(".ant-menu-item-selected")
      ?.focus();
  }, [active]);
  const signedIn = Boolean(username);
  // SPEC-056 R-2/R-6: Studio is the authoring power — visible exactly to the
  // roles that hold session:skill_graduate (the gateway dual-gates opening a
  // development session on it). developer / read-only-observer / auditor keep
  // Chat only; Chat's own gating below is unchanged.
  const studioVisible = signedIn && hasAnyRole(roles, STUDIO_ROLES);

  // Section wrappers (SPEC-019 R-1): a group header hides automatically
  // when every entry in its section is hidden.
  const controlVisible = {
    incidents: hasAnyRole(roles, INCIDENT_VIEW_ROLES),
    // The inbox is decider-only (client-side mirror of approvals:list;
    // the gateway re-enforces it on every request).
    approvals: signedIn && hasAnyRole(roles, APPROVAL_DECIDER_ROLES),
    // SPEC-090 R-5: the policy-center approval inbox is a distinct resource
    // from the SPEC-031 confirmation inbox, so it gets its own nav entry —
    // gated by the same decider roles (client-side mirror of
    // policy_approvals:list; the gateway re-enforces it on every request).
    policyApprovals: signedIn && hasAnyRole(roles, APPROVAL_DECIDER_ROLES),
    audit: hasAnyRole(roles, AUDIT_ROLES),
    permissions: signedIn,
  };
  const workspaceVisible = {
    // Documents (SPEC-039 R-6, moved per SPEC-040 R-3): the shift
    // handover workflow is a daily workspace artifact, not oversight.
    // Authoring-roles mirror of documents:read.
    documents: signedIn && hasAnyRole(roles, DOCUMENT_ROLES),
    tools: signedIn,
    skills: signedIn,
    settings: true,
  };

  const items = useMemo<MenuProps["items"]>(() => {
    const entries: MenuProps["items"] = [
      { key: "chat", icon: <MessageOutlined />, label: "Chat" },
    ];
    // SPEC-056 R-2: Studio sits beside Chat as a peer top-level entry, gated
    // to STUDIO_ROLES. It renders the same ChatView core in development mode.
    if (studioVisible) {
      entries.push({
        key: "studio",
        icon: <ExperimentOutlined />,
        label: "Studio",
      });
    }
    const controlItems: NonNullable<MenuProps["items"]> = [];
    if (controlVisible.incidents) {
      controlItems.push({
        key: "incidents",
        icon: <WarningOutlined />,
        label: "Incidents",
      });
    }
    if (controlVisible.approvals) {
      controlItems.push({
        key: "approvals",
        icon: <CheckSquareOutlined />,
        label: (
          <Badge count={pendingApprovals} size="small" offset={[10, 0]}>
            <span>Approvals</span>
          </Badge>
        ),
      });
    }
    if (controlVisible.policyApprovals) {
      controlItems.push({
        key: "policy-approvals",
        icon: <SafetyCertificateOutlined />,
        label: (
          <Badge count={pendingPolicyApprovals} size="small" offset={[10, 0]}>
            <span>Policy approvals</span>
          </Badge>
        ),
      });
    }
    if (controlVisible.audit) {
      controlItems.push({
        key: "audit",
        icon: <AuditOutlined />,
        label: "Audit trail",
      });
    }
    if (controlVisible.permissions) {
      controlItems.push({
        key: "permissions",
        icon: <SafetyCertificateOutlined />,
        label: "Permissions",
      });
    }
    if (controlItems.length > 0) {
      entries.push({
        key: "section-control",
        type: "group",
        label: "Control",
        children: controlItems,
      });
    }
    const workspaceItems: NonNullable<MenuProps["items"]> = [];
    if (workspaceVisible.documents) {
      workspaceItems.push({
        key: "documents",
        icon: <FileTextOutlined />,
        label: "Documents",
      });
    }
    if (workspaceVisible.tools) {
      workspaceItems.push({
        key: "tools",
        icon: <ToolOutlined />,
        label: "Tools",
      });
    }
    if (workspaceVisible.skills) {
      workspaceItems.push({
        key: "skills",
        icon: <BulbOutlined />,
        label: "Skills",
      });
    }
    if (workspaceVisible.settings) {
      workspaceItems.push({
        key: "settings",
        icon: <SettingOutlined />,
        label: "Settings",
      });
    }
    if (workspaceItems.length > 0) {
      entries.push({
        key: "section-workspace",
        type: "group",
        label: "Workspace",
        children: workspaceItems,
      });
    }
    return entries;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roles, signedIn, pendingApprovals, pendingPolicyApprovals]);

  return (
    <div className="sidebar-content">
      {collapsed ? (
        // Folded rail: the brand shrinks to a spacer keeping the icon
        // menu clear of the pinned trigger; the version tag returns
        // with the expanded brand below.
        <div className="sidebar-brand-spacer" aria-hidden="true" />
      ) : (
        <div className="sidebar-brand" style={{ padding: "12px 16px" }}>
          {/* Title and version share one line so the brand block stays as
              compact as the session-panel header it visually parallels. */}
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Typography.Title level={5} style={{ margin: 0, whiteSpace: "nowrap" }}>
              Luban AIOps
            </Typography.Title>
            <Tag style={{ margin: 0 }}>{PLATFORM_VERSION}</Tag>
          </div>
        </div>
      )}
      <nav
        className="sidebar-scroll"
        aria-label="Primary navigation"
        ref={menuShellRef}
        onFocusCapture={() => {
          menuHadFocus.current = true;
        }}
        onBlurCapture={(event) => {
          if (
            !event.currentTarget.contains(event.relatedTarget as Node | null)
          ) {
            menuHadFocus.current = false;
          }
        }}
      >
        <Menu
          key={active}
          mode="inline"
          theme={mode}
          selectedKeys={[active]}
          items={items}
          onClick={({ key }) => onNavigate(key as ViewId)}
          style={{ flex: "1 0 auto", borderInlineEnd: "none" }}
        />
        <div
          className={
            collapsed
              ? "sidebar-footer sidebar-footer-collapsed"
              : "sidebar-footer"
          }
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Avatar size="small">
              {username ? userInitials(username) : "?"}
            </Avatar>
            {!collapsed && (
              <div style={{ minWidth: 0, flex: 1 }}>
                <Typography.Text ellipsis style={{ display: "block" }}>
                  {username || "Not signed in"}
                </Typography.Text>
                <Typography.Text
                  type="secondary"
                  ellipsis
                  style={{ display: "block", fontSize: 12 }}
                >
                  {roles.length > 0 ? roles.join(", ") : "no role"}
                </Typography.Text>
              </div>
            )}
            {/* Theme toggle: the icon previews the target mode (sun → light,
                moon → dark). Sits left of the auth button so both stay pinned
                to the footer's end. */}
            <Button
              type="text"
              size="small"
              icon={mode === "light" ? <MoonOutlined /> : <SunOutlined />}
              aria-label={
                mode === "light" ? "Switch to dark theme" : "Switch to light theme"
              }
              onClick={toggleTheme}
            />
            {session ? (
              <Button
                type="text"
                size="small"
                icon={<LogoutOutlined />}
                aria-label="Sign out"
                onClick={() => void logout()}
              />
            ) : (
              <Button
                type="text"
                size="small"
                icon={<LoginOutlined />}
                aria-label="Sign in"
                onClick={() => void login()}
              />
            )}
          </div>
          {authError && !collapsed ? (
            <Alert type="error" showIcon title={authError} />
          ) : null}
        </div>
      </nav>
    </div>
  );
}

export default function App() {
  const [active, setActive] = useState<ViewId>("chat");
  const [drawerOpen, setDrawerOpen] = useState(false);
  // Desktop sidebar fold state; below the lg breakpoint the Sider
  // auto-collapses (onBreakpoint) and the drawer takes over.
  const [siderCollapsed, setSiderCollapsed] = useState(false);
  // Breakpoint-reported state, kept apart from siderCollapsed so a manual
  // desktop fold survives and so resize events can reconcile a stale
  // matchMedia (Safari fullscreen) without fighting manual folds.
  const [bpBroken, setBpBroken] = useState(false);
  useEffect(() => {
    const reconcile = () => setBpBroken(window.innerWidth < 992);
    window.addEventListener("resize", reconcile);
    return () => window.removeEventListener("resize", reconcile);
  }, []);
  useEffect(() => {
    setSiderCollapsed(bpBroken);
  }, [bpBroken]);
  const narrow = useNarrowViewport();
  const { booting, username, roles } = useAuth();
  // Theme mode (aliased to keep it distinct from the operation/development
  // "mode" the workspaces and ChatView use below).
  const { mode: themeMode } = useThemeMode();
  // SPEC-056 R-2 / plan §7: App owns TWO mode-scoped workspace instances.
  // The operation instance backs Chat and is reused by Incidents/Documents/
  // Settings (all deal in operation sessions); the development instance backs
  // Studio. Each namespaces its own active-session key, so the two entries
  // never fight over the pointer. The development instance's polling is gated
  // on a Studio role, so a non-authoring role never polls a list it could
  // never populate (it also could never open a development session — the
  // gateway dual-gates that on session:skill_graduate, R-6).
  const operationWorkspace = useSessionWorkspace(Boolean(username), "operation");
  const developmentWorkspace = useSessionWorkspace(
    Boolean(username) && hasAnyRole(roles, STUDIO_ROLES),
    "development",
  );
  // SPEC-031 R-5: one inbox poll per signed-in decider; the sidebar badge
  // and the Approvals view share this state. SPEC-034 R-2: a decision
  // applied from the inbox refreshes the session panel immediately — which
  // since SPEC-056 means *both* panels. The decider roles are a subset of
  // the Studio roles and tier_1 permits self-approval (tier_2 forbids it),
  // so a decider can resolve a card on a development session of their own;
  // refreshing only the operation instance would leave the Studio panel's
  // "awaiting approval" tag stale until the next 30s poll.
  const approvals = useApprovalsInbox(
    Boolean(username) && hasAnyRole(roles, APPROVAL_DECIDER_ROLES),
    () => {
      void operationWorkspace.refresh();
      // Safe for a non-Studio or signed-out state: refresh() clears its list
      // and returns before fetching when the instance was never enabled.
      void developmentWorkspace.refresh();
    },
  );

  // SPEC-090 R-5: the policy-center approval inbox is a distinct resource
  // with no session deep-link, so its decisions never drive the session
  // panels — it owns a single independent poll for the nav badge and view.
  const policyApprovals = usePolicyApprovalsInbox(
    Boolean(username) && hasAnyRole(roles, APPROVAL_DECIDER_ROLES),
  );
  const pendingPolicyApprovals = policyApprovals.pending.filter(
    (record) => record.status === "pending",
  ).length;

  const navigate = useCallback((view: ViewId) => {
    setActive(view);
    setDrawerOpen(false);
  }, []);
  const authorizationNotice = useAuthorizationReturn({
    booting, username, studioAllowed: hasAnyRole(roles, STUDIO_ROLES),
    selectOperation: operationWorkspace.setActiveSessionId,
    selectDevelopment: developmentWorkspace.setActiveSessionId,
    navigate,
  });

  const openIncidentSession = (incident: {
    incident_id: string;
    session_id?: string | null;
  }) => {
    operationWorkspace.pinIncidentSession(
      incident.incident_id,
      incident.session_id ?? undefined,
    );
    navigate("chat");
  };

  if (booting) {
    return (
      <div
        style={{
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <Spin size="large" description="Starting portal…" />
      </div>
    );
  }

  return (
    <Layout className="app-shell">
      <Layout.Sider
        theme={themeMode}
        width={230}
        breakpoint="lg"
        // Folded keeps a 64px icon rail (antd renders the inline menu
        // icon-only with tooltips) so navigation stays reachable and every
        // view aligns uniformly to the right of the rail.
        collapsedWidth={64}
        trigger={null}
        collapsible
        collapsed={siderCollapsed}
        onBreakpoint={setBpBroken}
        style={{ borderInlineEnd: "1px solid var(--border)" }}
      >
        <SidebarContent
          active={active}
          onNavigate={navigate}
          collapsed={siderCollapsed}
          pendingApprovals={approvals.pendingCount}
          pendingPolicyApprovals={pendingPolicyApprovals}
        />
      </Layout.Sider>
      <Layout>
        {authorizationNotice && <Alert type="info" showIcon title={authorizationNotice} closable />}
        <Layout.Content
          className={
            active === "chat" || active === "studio"
              ? "view-container view-container-flush"
              : "view-container"
          }
        >
          {active === "chat" ? (
            <ChatView workspace={operationWorkspace} mode="operation" />
          ) : active === "studio" ? (
            <ChatView workspace={developmentWorkspace} mode="development" />
          ) : active === "incidents" ? (
            <IncidentsView
              onOpenIncidentSession={openIncidentSession}
              workspace={operationWorkspace}
            />
          ) : active === "approvals" ? (
            <ApprovalsView inbox={approvals} />
          ) : active === "policy-approvals" ? (
            <PolicyApprovalsView inbox={policyApprovals} />
          ) : active === "documents" ? (
            <DocumentsView workspace={operationWorkspace} />
          ) : active === "audit" ? (
            <AuditView />
          ) : active === "permissions" ? (
            <PermissionsView />
          ) : active === "tools" ? (
            <ToolsView />
          ) : active === "skills" ? (
            <SkillsView />
          ) : (
            <SettingsView workspace={operationWorkspace} />
          )}
        </Layout.Content>
      </Layout>
      {/* Off-canvas sidebar for narrow viewports: the folded 64px icon
          rail stays visible at every width for one-tap navigation, and
          the drawer adds the full labeled menu on demand. */}
      <Drawer
        placement="left"
        size={260}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        styles={{ body: { padding: 0 } }}
      >
        <SidebarContent active={active} onNavigate={navigate} collapsed={false} pendingApprovals={approvals.pendingCount} pendingPolicyApprovals={pendingPolicyApprovals} />
      </Drawer>
      <Button
        className="mobile-menu-button"
        type="text"
        icon={<MenuOutlined />}
        aria-label={
          narrow
            ? "Open navigation"
            : siderCollapsed
              ? "Show navigation"
              : "Hide navigation"
        }
        onClick={() =>
          narrow ? setDrawerOpen(true) : setSiderCollapsed(!siderCollapsed)
        }
      />
    </Layout>
  );
}
