// Confirmation card tests (SPEC-030 R-5): the tier badge distinguishes
// tier_1 "operator confirmation" from tier_2 "approver required", and
// users without a designated decider role see a read-only card (no
// approve/deny buttons) while the gateway bridge stays authoritative.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PendingCall } from "../../stream/models";
import type { ConfirmationCard } from "../../stream/useChatStream";
import { ConfirmationCardView } from "../ChatView";

const { mockUseAuth } = vi.hoisted(() => ({ mockUseAuth: vi.fn() }));
vi.mock("../../auth/AuthContext", () => ({ useAuth: mockUseAuth }));

function cardOf(pendingCalls: PendingCall[]): ConfirmationCard {
  return {
    confirmId: "cf-1",
    message: "Approve the restart?",
    pendingCalls,
    mutating: pendingCalls.some(
      (call) => Boolean(call.riskLevel) && call.riskLevel !== "read",
    ),
    status: "pending",
    sessionId: "s-1",
  };
}

const tier2Card = cardOf([
  { callId: "c-1", toolName: "k8s.restart_pod", riskLevel: "write", action: "tools:mutate" },
]);
const tier1Card = cardOf([
  { callId: "c-1", toolName: "k8s.get_pod_logs", riskLevel: "read", action: "tools:invoke" },
]);

function renderCard(card: ConfirmationCard, canDecide = true) {
  return render(
    <ConfirmationCardView
      card={card}
      canDecide={canDecide}
      busy={false}
      onDecide={() => {}}
    />,
  );
}

beforeEach(() => {
  mockUseAuth.mockReset();
});

// Vitest globals are off, so testing-library's auto-cleanup never
// registers; unmount explicitly to keep renders isolated.
afterEach(() => {
  cleanup();
});

describe("ConfirmationCardView plan context (SPEC-081)", () => {
  it("renders escaped context above the body without changing approval gates", () => {
    mockUseAuth.mockReturnValue({ roles: ["operator"] });
    const view = renderCard({ ...tier2Card, planContext: {
      planId: "plan-1", stepIndex: 2, stepCount: 3, summary: "<script>repair</script>",
    } });
    expect(screen.getByText("Step 2 of 3 — <script>repair</script>")).toBeTruthy();
    expect(view.container.querySelector("script")).toBeNull();
    expect(screen.queryByText("Approve")).toBeNull();
  });

  it("adds no DOM for field-less cards", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const view = renderCard(tier2Card);
    const original = view.container.innerHTML;
    view.rerender(<ConfirmationCardView card={{ ...tier2Card, planContext: undefined }}
      canDecide busy={false} onDecide={() => {}} />);
    expect(view.container.innerHTML).toBe(original);
    expect(view.container.querySelector(".confirm-plan-context")).toBeNull();
  });
});

describe("ConfirmationCardView email warning (SPEC-062)", () => {
  it("requires an unchecked acknowledgment for approval, not denial", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const card = cardOf([{ toolName: "secrets.deliver", action: "tools:mutate", riskLevel: "write",
      changeRequest: { summary: "Email a secret", warning: "Recipient outside approved list",
        requiresAcknowledgment: true, fields: [{ label: "password", value: "***", masked: true }] } }]);
    const onDecide = vi.fn();
    const view = render(<ConfirmationCardView card={card} canDecide busy={false} onDecide={onDecide} />);
    const approve = screen.getByRole("button", { name: /Approve/ }) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
    expect(screen.getByRole("checkbox")).toHaveProperty("checked", false);
    fireEvent.click(screen.getByRole("button", { name: /Deny/ }));
    expect(onDecide).toHaveBeenCalledWith("cf-1", "deny");
    fireEvent.click(screen.getByRole("checkbox"));
    expect(approve.disabled).toBe(false);
    fireEvent.click(approve);
    expect(onDecide).toHaveBeenCalledWith("cf-1", "approve", true);
    view.rerender(<ConfirmationCardView card={{ ...card, confirmId: "cf-2" }} canDecide busy={false} onDecide={onDecide} />);
    expect(screen.getByRole("checkbox")).toHaveProperty("checked", false);
    expect(screen.getByRole("button", { name: /Approve/ })).toHaveProperty("disabled", true);
  });
});

describe("ConfirmationCardView approval tiers (SPEC-030 R-5)", () => {
  it("shows the approver-required badge for a tools:mutate batch", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(tier2Card);
    expect(screen.getByText("approver required")).toBeTruthy();
    expect(screen.queryByText("operator confirmation")).toBeNull();
  });

  it("shows the operator-confirmation badge when no call is tools:mutate", () => {
    mockUseAuth.mockReturnValue({ roles: ["operator"] });
    renderCard(tier1Card);
    expect(screen.getByText("operator confirmation")).toBeTruthy();
    expect(screen.queryByText("approver required")).toBeNull();
  });

  it("renders tier_2 read-only for a non-decider chat:confirm holder", () => {
    mockUseAuth.mockReturnValue({ roles: ["operator"] });
    renderCard(tier2Card);
    expect(screen.queryByText("Approve")).toBeNull();
    expect(screen.queryByText("Deny")).toBeNull();
    expect(
      screen.getByText(/needs a designated approver/),
    ).toBeTruthy();
  });

  it("keeps tier_2 actionable for a designated approver", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(tier2Card);
    expect(screen.getByText("Approve")).toBeTruthy();
    expect(screen.getByText("Deny")).toBeTruthy();
  });

  it("keeps tier_1 actionable for an operator", () => {
    mockUseAuth.mockReturnValue({ roles: ["operator"] });
    renderCard(tier1Card);
    expect(screen.getByText("Approve")).toBeTruthy();
    expect(screen.getByText("Deny")).toBeTruthy();
  });

  it("stays read-only without a chat:confirm role regardless of tier", () => {
    mockUseAuth.mockReturnValue({ roles: ["read-only-observer"] });
    renderCard(tier1Card, false);
    expect(screen.queryByText("Approve")).toBeNull();
    expect(screen.queryByText("Deny")).toBeNull();
    expect(
      screen.getByText("Your current role cannot approve or deny this request."),
    ).toBeTruthy();
  });
});

describe("ConfirmationCardView execution receipts (SPEC-037 R-6)", () => {
  function decidedCard(
    executions: ConfirmationCard["executions"],
  ): ConfirmationCard {
    return {
      ...cardOf([
        {
          callId: "c-1",
          toolName: "k8s.restart_pod",
          riskLevel: "write",
          action: "tools:mutate",
        },
      ]),
      status: "approved",
      note: "Approved by luban-approver at 2026-08-27T10:05:00Z.",
      deciderUserId: "luban-approver",
      decidedAt: "2026-08-27T10:05:00Z",
      executions,
    };
  }

  it("renders the receipt badge and digest-match state on decided cards", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(
      decidedCard([
        {
          executionId: "exec-1",
          callId: "c-1",
          toolName: "k8s.restart_pod",
          status: "succeeded",
          digestMatch: true,
        },
      ]),
    );
    expect(screen.getByText("succeeded")).toBeTruthy();
    expect(
      screen.getByText("arguments matched the signed request"),
    ).toBeTruthy();
  });

  it("shows failed and timeout receipts with their digest state", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(
      decidedCard([
        {
          executionId: "exec-1",
          callId: "c-1",
          toolName: "k8s.restart_pod",
          status: "failed",
          digestMatch: true,
        },
        {
          executionId: "exec-2",
          callId: "c-2",
          toolName: "k8s.scale_deployment",
          status: "timeout",
          digestMatch: true,
        },
      ]),
    );
    expect(screen.getByText("failed")).toBeTruthy();
    expect(screen.getByText("timeout")).toBeTruthy();
  });

  it("surfaces a rejection with its reason", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(
      decidedCard([
        {
          executionId: "exec-1",
          callId: "c-1",
          toolName: "k8s.restart_pod",
          status: "rejected",
          digestMatch: false,
          rejectReason: "args_digest_mismatch",
        },
      ]),
    );
    expect(screen.getByText("rejected")).toBeTruthy();
    expect(
      screen.getByText("rejected: args_digest_mismatch"),
    ).toBeTruthy();
  });

  it("renders legacy decided cards without receipts exactly as today", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(decidedCard(undefined));
    expect(container.querySelector(".confirm-executions")).toBeNull();
    expect(screen.queryByText("succeeded")).toBeNull();
    expect(screen.queryByText("rejected")).toBeNull();
    // The decided attribution stays the card's only footnote.
    expect(
      screen.getByText(/Approved by luban-approver/),
    ).toBeTruthy();
  });
});

describe("ConfirmationCardView technical-detail expander (#2c)", () => {
  // A browser write action: the parsed element label (displayHint) is the
  // one human-readable line, and the raw arguments are audit detail that
  // should fold behind an expander instead of dominating the card.
  const browserCard = cardOf([
    {
      callId: "c-1",
      toolName: "web.click",
      riskLevel: "write",
      action: "tools:mutate",
      displayHint: "Reset password button",
      parameters: { ref: "e42", origin: "https://admin.example.com" },
    },
  ]);

  it("keeps the tool name and risk tier on the card face", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(browserCard);
    expect(screen.getByText("web.click")).toBeTruthy();
    expect(screen.getByText("write")).toBeTruthy();
  });

  it("renders the element label as prose, not a raw code block", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(browserCard);
    const hint = screen.getByText("Reset password button");
    expect(hint.classList.contains("confirm-call-hint")).toBe(true);
    // A <pre> reads as technical; the hint is now a plain prose line.
    expect(hint.tagName).not.toBe("PRE");
  });

  it("folds the raw arguments behind a 'Technical details' expander", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(browserCard);
    const summary = screen.getByText("Technical details");
    expect(summary.tagName).toBe("SUMMARY");
    const details = summary.closest("details");
    expect(details).toBeTruthy();
    // The full parameters survive inside the expander — never dropped, so
    // the audit detail stays one click away.
    const pre = details!.querySelector("pre.evidence-pre");
    expect(pre).toBeTruthy();
    expect(pre!.textContent).toContain("e42");
    expect(pre!.textContent).toContain("https://admin.example.com");
    // No raw <pre> sits directly on the card face anymore: both the hint
    // (prose) and the arguments (expander) moved off the always-visible
    // code-block presentation.
    expect(
      container.querySelectorAll(".confirm-call > pre.evidence-pre").length,
    ).toBe(0);
  });
});

describe("ConfirmationCardView flow-intent lead line (SPEC-053 R-3)", () => {
  // A bound browser write flow whose skill declares a ``flow_intent``: the
  // card leads with the plain, author-written decision line (what approving
  // this flow actually does) above the muted DOM-level per-call detail.
  function flowCard(
    flowSummary: ConfirmationCard["flowSummary"],
  ): ConfirmationCard {
    return {
      ...cardOf([
        {
          callId: "c-1",
          toolName: "web.click",
          riskLevel: "write",
          action: "tools:mutate",
          displayHint: "Reset password button",
        },
      ]),
      flowSummary,
    };
  }

  it("renders the skill-authored intent as the lead decision line", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      flowCard({
        title: "Reset User Password",
        description: "Click the submit button on the reset form",
        flowIntent: "Submit the password reset for the user.",
        riskClass: "write",
      }),
    );
    const intent = container.querySelector(".confirm-flow-intent");
    expect(intent).toBeTruthy();
    expect(intent!.textContent).toBe("Submit the password reset for the user.");
    // The intent sits between the bold title and the muted description.
    expect(screen.getByText("Reset User Password")).toBeTruthy();
    expect(
      screen.getByText("Click the submit button on the reset form"),
    ).toBeTruthy();
  });

  it("renders the flow frame when only flow_intent is present (widened guard)", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      flowCard({ flowIntent: "Submit the password reset for the user." }),
    );
    // SPEC-053 R-3: the guard admits a flow that carries an intent but no
    // title/origin, so the decision line is never dropped.
    expect(container.querySelector(".confirm-flow")).toBeTruthy();
    expect(container.querySelector(".confirm-flow-intent")!.textContent).toBe(
      "Submit the password reset for the user.",
    );
  });

  it("omits the intent node when the skill declares none (renders as pre-SPEC-053)", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      flowCard({
        title: "Reset User Password",
        origin: "http://admin.local",
        riskClass: "write",
      }),
    );
    // The flow frame still headlines the card, but there is no intent line —
    // the change is strictly additive for skills without a flow_intent.
    expect(container.querySelector(".confirm-flow")).toBeTruthy();
    expect(container.querySelector(".confirm-flow-intent")).toBeNull();
  });

  it("escapes markup in the intent so it can never inject HTML", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      flowCard({
        flowIntent: "<img src=x onerror=alert(1)> Submit the reset",
      }),
    );
    const intent = container.querySelector(".confirm-flow-intent");
    expect(intent).toBeTruthy();
    // JSX text interpolation escapes the author string: it shows verbatim...
    expect(intent!.textContent).toBe(
      "<img src=x onerror=alert(1)> Submit the reset",
    );
    // ...and no <img> element is ever constructed from it (display-only, never
    // dangerouslySetInnerHTML).
    expect(intent!.querySelector("img")).toBeNull();
  });
});

describe("ConfirmationCardView change-request projection (SPEC-054 R-1/R-3)", () => {
  // An individually-approved mutating call: the card leads with the projected
  // effect sentence + its decision-relevant fields instead of a bare tool name.
  function actionCard(call: PendingCall): ConfirmationCard {
    return {
      ...cardOf([call]),
      approvalKind: "action",
      message: 'Delete pod "api-1" in namespace "prod"?',
    };
  }

  it("renders the summary as the lead line and the fields as a table", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      actionCard({
        callId: "c-1",
        toolName: "k8s.delete_pod",
        riskLevel: "write",
        action: "tools:mutate",
        parameters: { name: "api-1", namespace: "prod" },
        changeRequest: {
          summary: 'Delete pod "api-1" in namespace "prod"',
          fields: [
            { label: "name", value: "api-1", masked: false },
            { label: "namespace", value: "prod", masked: false },
          ],
        },
      }),
    );
    const summary = container.querySelector(".confirm-call-summary");
    expect(summary).toBeTruthy();
    expect(summary!.textContent).toBe('Delete pod "api-1" in namespace "prod"');
    expect(container.querySelector("table.confirm-change-fields")).toBeTruthy();
    expect(screen.getByText("namespace")).toBeTruthy();
    // The change-request layout replaces the bare tool-name header, but the
    // Technical details expander stays one click away.
    expect(screen.queryByText("k8s.delete_pod")).toBeNull();
    expect(screen.getByText("Technical details")).toBeTruthy();
  });

  it("renders a masked field's value as *** and flags it masked", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      actionCard({
        callId: "c-1",
        toolName: "web.type",
        riskLevel: "write",
        action: "tools:mutate",
        changeRequest: {
          summary: 'Type into "password field"',
          fields: [{ label: "text", value: "***", masked: true }],
        },
      }),
    );
    const value = container.querySelector(".confirm-change-value");
    expect(value).toBeTruthy();
    expect(value!.textContent).toContain("***");
    expect(screen.getByText("masked")).toBeTruthy();
  });

  it("renders a summary-only projection with no fields table", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      actionCard({
        callId: "c-1",
        toolName: "k8s.delete_pod",
        riskLevel: "write",
        changeRequest: { summary: 'Delete pod "api-1"' },
      }),
    );
    expect(container.querySelector(".confirm-call-summary")!.textContent).toBe(
      'Delete pod "api-1"',
    );
    expect(container.querySelector("table.confirm-change-fields")).toBeNull();
  });

  it("escapes markup in the summary so it can never inject HTML", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      actionCard({
        callId: "c-1",
        toolName: "web.click",
        riskLevel: "write",
        changeRequest: { summary: "<img src=x onerror=alert(1)> Click submit" },
      }),
    );
    const summary = container.querySelector(".confirm-call-summary");
    expect(summary).toBeTruthy();
    expect(summary!.textContent).toBe(
      "<img src=x onerror=alert(1)> Click submit",
    );
    expect(summary!.querySelector("img")).toBeNull();
  });

  it("falls back to the tool-level header when a call carries no projection", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(
      actionCard({
        callId: "c-1",
        toolName: "k8s.restart_pod",
        riskLevel: "write",
        action: "tools:mutate",
      }),
    );
    // No projection => no empty change-request node, and today's tool header.
    expect(container.querySelector(".confirm-call-summary")).toBeNull();
    expect(container.querySelector("table.confirm-change-fields")).toBeNull();
    expect(screen.getByText("k8s.restart_pod")).toBeTruthy();
    expect(screen.getByText("write")).toBeTruthy();
  });

  it("renders the flow headline for a flow card and no change-request layout", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard({
      ...cardOf([
        {
          callId: "c-1",
          toolName: "web.click",
          riskLevel: "write",
          action: "tools:mutate",
          displayHint: "Reset password button",
        },
      ]),
      approvalKind: "flow",
      flowSummary: {
        title: "Reset User Password",
        flowIntent: "Submit the password reset for the user.",
        riskClass: "write",
      },
    });
    // A flow card headlines with the workflow intent (SPEC-051/053) and keeps
    // its tool-level per-call detail — it carries no change-request projection.
    expect(container.querySelector(".confirm-flow")).toBeTruthy();
    expect(container.querySelector(".confirm-call-summary")).toBeNull();
    expect(screen.getByText("web.click")).toBeTruthy();
  });
});

describe("ConfirmationCardView R-7 redacted technical details (SPEC-055)", () => {
  // R-7 render leg. The portal does no client-side masking — it renders the
  // wire shape the kernel already redacted (the no-plaintext guarantee is proven
  // kernel-side by the Python R-7b stream/persist test, which parks the literal
  // secret). This pins that an action card's "Technical details" expander
  // presents the redacted parameters (keys preserved, values ***) beside the
  // masked change_request, so the operator's decision surface and its audit
  // expander agree on the masked value.
  const secretActionCard: ConfirmationCard = {
    ...cardOf([
      {
        callId: "c-1",
        toolName: "k8s.rotate_secret",
        riskLevel: "write",
        action: "tools:mutate",
        parameters: { name: "***", password: "***" },
        changeRequest: {
          summary: "Confirm k8s.rotate_secret",
          fields: [
            { label: "name", value: "***", masked: true },
            { label: "password", value: "***", masked: true },
          ],
        },
      },
    ]),
    approvalKind: "action",
    message: "Tool execution requires your confirmation.",
  };

  it("presents masked (***) parameter values in the expander, keys preserved", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    renderCard(secretActionCard);
    const details = screen.getByText("Technical details").closest("details");
    expect(details).toBeTruthy();
    const pre = details!.querySelector("pre.evidence-pre");
    expect(pre).toBeTruthy();
    // Keys survive; every secret-bearing value is the mask token.
    expect(pre!.textContent).toContain("name");
    expect(pre!.textContent).toContain("password");
    expect(pre!.textContent).toContain("***");
  });

  it("renders both change_request fields masked with their flags", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(secretActionCard);
    const values = container.querySelectorAll(".confirm-change-value");
    expect(values.length).toBe(2);
    values.forEach((value) => expect(value.textContent).toContain("***"));
    expect(screen.getAllByText("masked").length).toBe(2);
  });
});

describe("ConfirmationCardView graduated-flow replay (SPEC-055 R-5)", () => {
  // The portal half of R-5's "indistinguishable once ingested" claim: a flow
  // graduated from an operator session replays through the SAME card shape as
  // a hand-declared one, so an operator replaying it sees "one decision about
  // this workflow" — never "N decisions about N DOM actions".
  //
  // The strings below are not invented for the test. ``title``/``description``
  // are what agent-platform's ``build_executable_flow_draft`` derives when the
  // operator supplies no title at graduation, mapped by ``decoder.toFlowSummary``.
  const graduatedFlowSummary = {
    skillId: "team-a/web/inventoryhealth",
    origin: "https://inventory.internal:8443",
    title: "https://inventory.internal:8443 executable flow",
    description:
      "Replays 2 approved mutating step(s) captured from an operator session " +
      "against https://inventory.internal:8443/login: web.type, web.click.",
    // Deliberately absent-as-empty: the graduation renderer's YAML frontmatter
    // emits title/description/tags/web_target/risk_class/kind/steps and NO
    // flow_intent, so ``FlowContext.flow_intent`` stays "". Synthesizing a
    // decision line here would be the composition R-4 forbids — a sentence the
    // captured trace never said. A human may add one at merge time.
    flowIntent: "",
    riskClass: "write",
  };

  // One gate parks ONE card whose batch may hold several writes; every later
  // write in the replay is auto-signed under that approval and never parks.
  function graduatedReplayCard(): ConfirmationCard {
    return {
      ...cardOf([
        {
          callId: "c-1",
          toolName: "web.type",
          riskLevel: "write",
          action: "tools:mutate",
          displayHint: "Quantity field",
        },
        {
          callId: "c-2",
          toolName: "web.click",
          riskLevel: "write",
          action: "tools:mutate",
          displayHint: "Save changes button",
        },
      ]),
      approvalKind: "flow",
      flowSummary: graduatedFlowSummary,
    };
  }

  it("headlines the replay with the derived scope and no invented intent line", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(graduatedReplayCard());
    // The flow frame admits on title/origin — a graduated card carries no
    // flowIntent, so this is the guard that keeps the headline from vanishing
    // and the card from degrading to bare per-call rendering.
    expect(container.querySelector(".confirm-flow")).toBeTruthy();
    expect(screen.getByText(graduatedFlowSummary.title)).toBeTruthy();
    // The step count and the tool names are the operator's replay scope.
    expect(screen.getByText(graduatedFlowSummary.description)).toBeTruthy();
    expect(screen.getByText("write flow")).toBeTruthy();
    // No decision line the trace never said.
    expect(container.querySelector(".confirm-flow-intent")).toBeNull();
  });

  it("offers one decision for the whole replay, not one per mutating step", () => {
    mockUseAuth.mockReturnValue({ roles: ["approver"] });
    const { container } = renderCard(graduatedReplayCard());
    // What the RENDERER contributes to the one-gate claim, and all it can
    // contribute: `ConfirmationCardView` never reads `card.approvalKind`, so
    // it cannot distinguish a flow card from an action one. The wire guarantee
    // that a flow-kind card's calls carry no `change_request` projection is
    // kernel-side (`hitl_confirmations` emits it only for
    // `approval_kind == "action"`) and is pinned where the shape is parsed —
    // `decoder.test.ts` asserts a "flow" frame decodes with
    // `changeRequest: undefined`. Asserting the projection nodes are absent
    // here would only restate that this fixture sets no `changeRequest`.
    //
    // The per-call detail still renders as audit context — both steps named...
    expect(container.querySelectorAll(".confirm-call").length).toBe(2);
    expect(screen.getByText("web.type")).toBeTruthy();
    expect(screen.getByText("web.click")).toBeTruthy();
    // ...but the batch yields exactly ONE decision surface, not one per
    // mutating step. This is the discriminating half: a renderer that put
    // Approve/Deny beside each call would fail it.
    expect(screen.getAllByText("Approve").length).toBe(1);
    expect(screen.getAllByText("Deny").length).toBe(1);
  });
});
