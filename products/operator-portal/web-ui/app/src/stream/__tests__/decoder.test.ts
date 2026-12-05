// Fixture tests for the SSE decoder (SPEC-023 R-2). The fixtures cover the
// full stream schema v6 vocabulary the legacy app.js dispatched on.
import { describe, expect, it } from "vitest";
import { SseLineDecoder, decodeEventBlock } from "../decoder";

function sseBlock(payload: Record<string, unknown>): string {
  return `data: ${JSON.stringify(payload)}`;
}

describe("decodeEventBlock", () => {
  it("validates and bounds optional plan context (SPEC-081)", () => {
    const payload = { type: "confirmation_request", confirm_id: "cf-plan", pending_calls: [],
      plan_id: "plan-1", step_index: 2, step_count: 3, plan_summary: "repair\n  checkout" };
    const decode = (value: Record<string, unknown>) => {
      const frame = decodeEventBlock(sseBlock(value))?.frame;
      return frame?.kind === "confirmation_request" ? frame.planContext : undefined;
    };
    expect(decode(payload)).toEqual({ planId: "plan-1", stepIndex: 2, stepCount: 3, summary: "repair checkout" });
    expect(decode({ ...payload, plan_summary: "x".repeat(500) })?.summary).toHaveLength(240);
    for (const override of [{ plan_id: null }, { step_index: 0 }, { step_index: 1.5 },
      { step_count: 1 }, { step_count: 6 }, { step_index: "2" }, { plan_summary: null }]) {
      expect(decode({ ...payload, ...override })).toBeUndefined();
    }
    expect(decode({ type: "confirmation_request", confirm_id: "old", pending_calls: [] })).toBeUndefined();
  });

  it("decodes authorization metadata without navigation or approval fields", () => {
    const payload = { type: "authorization_required",
      auth_challenge_id: "11111111-1111-4111-8111-111111111111",
      target: "Automation", expires_at: "2030-01-01T00:00:00Z",
      provider_url: "https://example.test", code: "must-not-survive",
      state: "must-not-survive", approval_kind: "flow", confirm_id: "cf-1" };
    expect(decodeEventBlock(sseBlock(payload))?.frame).toEqual({
      kind: "authorization_required", authChallengeId: payload.auth_challenge_id,
      target: payload.target, expiresAt: payload.expires_at,
    });
    for (const override of [{ auth_challenge_id: "invalid" },
      { auth_challenge_id: "11111111-1111-1111-8111-111111111111" },
      { auth_challenge_id: payload.auth_challenge_id + "\n" },
      { target: " " }, { target: 1 }, { expires_at: "invalid" },
      { expires_at: "2030-01-01T00:00:00" }]) {
      expect(decodeEventBlock(sseBlock({ ...payload, ...override }))?.frame).toBeNull();
    }
    const { expires_at: _, ...withoutExpiry } = payload;
    expect(decodeEventBlock(sseBlock(withoutExpiry))?.frame).toEqual({
      kind: "authorization_required", authChallengeId: payload.auth_challenge_id,
      target: payload.target,
    });
  });

  it("accepts only delivery metadata, never a value", () => {
    const payload = { type: "secret_delivery", delivery_id: "11111111-1111-4111-8111-111111111111",
      channel: "portal_copy", expires_at: "2030-01-01T00:00:00Z", value: "must-not-survive" };
    const frame = decodeEventBlock(sseBlock(payload))?.frame;
    expect(frame).toEqual({ kind: "secret_delivery", deliveryId: payload.delivery_id,
      channel: "portal_copy", expiresAt: payload.expires_at });
    expect(JSON.stringify(frame)).not.toContain(payload.value);
    for (const override of [{ delivery_id: "invalid" }, { channel: "email" },
      { expires_at: "not-a-date" }, { expires_at: "2030-01-01T00:00:00" }]) {
      expect(decodeEventBlock(sseBlock({ ...payload, ...override }))?.frame).toBeNull();
    }
  });

  it("preserves the explicit email warning acknowledgment", () => {
    const frame = decodeEventBlock(sseBlock({ type: "confirmation_request", confirm_id: "cf-1",
      pending_calls: [{ tool_name: "secrets.deliver", change_request: {
        summary: "Send via email", warning: "Outside approved list", requires_acknowledgment: true,
      } }],
    }))?.frame;
    expect(frame?.kind === "confirmation_request" && frame.pendingCalls[0].changeRequest).toEqual({
      summary: "Send via email", warning: "Outside approved list", requiresAcknowledgment: true,
    });
  });

  it("maps message_delta frames with a truthy delta to delta frames", () => {
    const decoded = decodeEventBlock(
      sseBlock({ type: "message_delta", delta: "hello", session_id: "s-1" }),
    );
    expect(decoded).toEqual({
      sessionId: "s-1",
      frame: { kind: "delta", text: "hello" },
    });
  });

  it("accepts text_block_start and text_block_delta delta carriers", () => {
    for (const type of ["text_block_start", "text_block_delta"]) {
      const decoded = decodeEventBlock(sseBlock({ type, delta: "x" }));
      expect(decoded?.frame).toEqual({ kind: "delta", text: "x" });
    }
  });

  it("ignores delta-bearing frames outside the type whitelist", () => {
    const decoded = decodeEventBlock(
      sseBlock({ type: "message_start", delta: "nope" }),
    );
    expect(decoded?.frame).toBeNull();
  });

  it("ignores whitelisted types with an empty or missing delta", () => {
    expect(
      decodeEventBlock(sseBlock({ type: "message_delta" }))?.frame,
    ).toBeNull();
    expect(
      decodeEventBlock(sseBlock({ type: "message_delta", delta: "" }))?.frame,
    ).toBeNull();
  });

  it("maps message_end and reply_end to the terminal frame", () => {
    expect(
      decodeEventBlock(sseBlock({ type: "message_end" }))?.frame,
    ).toEqual({ kind: "terminal" });
    expect(
      decodeEventBlock(sseBlock({ type: "reply_end" }))?.frame,
    ).toEqual({ kind: "terminal" });
  });

  it("reads the event kind case-insensitively from type or event", () => {
    const viaType = decodeEventBlock(sseBlock({ type: "Message_END" }));
    expect(viaType?.frame).toEqual({ kind: "terminal" });
    const viaEvent = decodeEventBlock(sseBlock({ event: "Reply_End" }));
    expect(viaEvent?.frame).toEqual({ kind: "terminal" });
  });

  it("maps tool_call frames", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "tool_call",
        call_id: "call-1",
        tool_name: "k8s.get_pods",
        parameters: { namespace: "prod" },
        session_id: "s-1",
      }),
    );
    expect(decoded?.frame).toEqual({
      kind: "tool_call",
      callId: "call-1",
      toolName: "k8s.get_pods",
      parameters: { namespace: "prod" },
    });
  });

  it("maps tool_result frames including evidence, data, and error", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "tool_result",
        call_id: "call-1",
        tool_name: "k8s.get_pod_logs",
        status: "error",
        evidence: {
          executed_at: "2026-08-22T00:00:00Z",
          duration_ms: 412,
          risk_level: "read",
          source_system: "tool-gateway",
        },
        data: { logs: "line-1\nline-2" },
        error: { code: "TOOL_TIMEOUT", message: "deadline exceeded" },
      }),
    );
    expect(decoded?.frame).toEqual({
      kind: "tool_result",
      callId: "call-1",
      toolName: "k8s.get_pod_logs",
      status: "error",
      evidence: {
        executedAt: "2026-08-22T00:00:00Z",
        durationMs: 412,
        riskLevel: "read",
        sourceSystem: "tool-gateway",
      },
      data: { logs: "line-1\nline-2" },
      dataSummary: undefined,
      error: { code: "TOOL_TIMEOUT", message: "deadline exceeded" },
    });
  });

  it("keeps data=null distinct from absent data (expander parity)", () => {
    const withNull = decodeEventBlock(
      sseBlock({ type: "tool_result", status: "success", data: null }),
    );
    const withSummary = decodeEventBlock(
      sseBlock({
        type: "tool_result",
        status: "success",
        data_summary: "3 pods",
      }),
    );
    expect(withNull?.frame).toMatchObject({ kind: "tool_result", data: null });
    expect(withSummary?.frame).toMatchObject({
      kind: "tool_result",
      data: undefined,
      dataSummary: "3 pods",
    });
  });

  it("marks a confirmation_request mutating when any call is non-read", () => {
    const mutating = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-1",
        message: "Approve the restart?",
        pending_calls: [
          { tool_name: "k8s.get_pods", call_id: "c-1", risk_level: "read" },
          {
            tool_name: "k8s.restart_pod",
            call_id: "c-2",
            parameters: { pod: "api-1" },
            risk_level: "write",
          },
        ],
      }),
    );
    expect(mutating?.frame).toMatchObject({
      kind: "confirmation_request",
      confirmId: "cf-1",
      mutating: true,
      pendingCalls: [
        { toolName: "k8s.get_pods", riskLevel: "read" },
        { toolName: "k8s.restart_pod", riskLevel: "write" },
      ],
    });

    const readOnly = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-2",
        pending_calls: [{ tool_name: "k8s.get_pods", risk_level: "read" }],
      }),
    );
    expect(readOnly?.frame).toMatchObject({
      kind: "confirmation_request",
      mutating: false,
    });
  });

  it("keeps known parked-call policy actions and drops unknown ones (SPEC-030 R-5)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-3",
        pending_calls: [
          { tool_name: "k8s.get_pods", risk_level: "read", action: "tools:invoke" },
          {
            tool_name: "k8s.restart_pod",
            risk_level: "write",
            action: "tools:mutate",
          },
          { tool_name: "future.tool", risk_level: "write", action: "future:action" },
          { tool_name: "legacy.tool", risk_level: "read" },
        ],
      }),
    );
    expect(decoded?.frame).toMatchObject({
      kind: "confirmation_request",
      pendingCalls: [
        { toolName: "k8s.get_pods", action: "tools:invoke" },
        { toolName: "k8s.restart_pod", action: "tools:mutate" },
        { toolName: "future.tool", action: undefined },
        { toolName: "legacy.tool", action: undefined },
      ],
    });
  });

  it("maps the browser-flow headline on a confirmation_request frame (SPEC-051 R-6)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-flow",
        message: "Approve this browser flow?",
        pending_calls: [
          { tool_name: "web.click", call_id: "c-1", risk_level: "write" },
        ],
        flow_summary: {
          skill_id: "samples/password-reset",
          origin: "http://admin.local",
          title: "Reset User Password",
          description: "Reset a user's password in the admin portal",
          flow_intent: "Submit the password reset for the user.",
          risk_class: "write",
        },
      }),
    );
    expect(decoded?.frame).toMatchObject({
      kind: "confirmation_request",
      confirmId: "cf-flow",
      flowSummary: {
        skillId: "samples/password-reset",
        origin: "http://admin.local",
        title: "Reset User Password",
        description: "Reset a user's password in the admin portal",
        flowIntent: "Submit the password reset for the user.",
        riskClass: "write",
      },
    });
  });

  it("leaves flowSummary undefined when the frame carries no flow_summary (SPEC-051 R-6)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-plain",
        pending_calls: [
          { tool_name: "k8s.restart_pod", call_id: "c-1", risk_level: "write" },
        ],
      }),
    );
    const frame = decoded?.frame;
    expect(frame?.kind).toBe("confirmation_request");
    // A non-browser card falls back to plain tool-action rendering.
    if (frame?.kind === "confirmation_request") {
      expect(frame.flowSummary).toBeUndefined();
    }
  });

  it("maps approval_kind and the per-call change_request (SPEC-054 R-1/R-3)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-action",
        message: 'Delete pod "api-1" in namespace "prod"?',
        approval_kind: "action",
        pending_calls: [
          {
            tool_name: "k8s.delete_pod",
            call_id: "c-1",
            risk_level: "write",
            parameters: { name: "api-1", namespace: "prod" },
            change_request: {
              summary: 'Delete pod "api-1" in namespace "prod"',
              fields: [
                { label: "name", value: "api-1", masked: false },
                { label: "token", value: "***", masked: true },
              ],
            },
          },
        ],
      }),
    );
    expect(decoded?.frame).toMatchObject({
      kind: "confirmation_request",
      confirmId: "cf-action",
      approvalKind: "action",
      message: 'Delete pod "api-1" in namespace "prod"?',
      pendingCalls: [
        {
          toolName: "k8s.delete_pod",
          changeRequest: {
            summary: 'Delete pod "api-1" in namespace "prod"',
            fields: [
              { label: "name", value: "api-1", masked: false },
              { label: "token", value: "***", masked: true },
            ],
          },
        },
      ],
    });
  });

  it("keeps a flow card's approval_kind with no per-call change_request (SPEC-054 R-1)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-flow2",
        approval_kind: "flow",
        pending_calls: [
          { tool_name: "web.click", call_id: "c-1", risk_level: "write" },
        ],
        flow_summary: { title: "Reset User Password", risk_class: "write" },
      }),
    );
    expect(decoded?.frame).toMatchObject({
      kind: "confirmation_request",
      approvalKind: "flow",
      pendingCalls: [{ toolName: "web.click", changeRequest: undefined }],
    });
  });

  it("keeps a summary-only projection and drops label-less fields (SPEC-054 R-3)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-summary",
        approval_kind: "action",
        pending_calls: [
          {
            tool_name: "k8s.delete_pod",
            call_id: "c-1",
            change_request: {
              summary: 'Delete pod "api-1"',
              fields: [{ value: "orphan" }, { label: "name", value: "api-1" }],
            },
          },
        ],
      }),
    );
    expect(decoded?.frame).toMatchObject({
      kind: "confirmation_request",
      pendingCalls: [
        {
          changeRequest: {
            summary: 'Delete pod "api-1"',
            fields: [{ label: "name", value: "api-1", masked: false }],
          },
        },
      ],
    });
  });

  it("drops an unknown approval_kind and a malformed change_request (SPEC-054 R-1/R-3)", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "confirmation_request",
        confirm_id: "cf-odd",
        approval_kind: "banana",
        pending_calls: [
          { tool_name: "web.click", call_id: "c-1", change_request: { nope: true } },
          { tool_name: "web.type", call_id: "c-2", change_request: "not-an-object" },
        ],
      }),
    );
    const frame = decoded?.frame;
    expect(frame?.kind).toBe("confirmation_request");
    if (frame?.kind === "confirmation_request") {
      expect(frame.approvalKind).toBeUndefined();
      expect(frame.pendingCalls[0]?.changeRequest).toBeUndefined();
      expect(frame.pendingCalls[1]?.changeRequest).toBeUndefined();
    }
  });

  it("maps confirmation_result frames", () => {
    const decoded = decodeEventBlock(
      sseBlock({ type: "confirmation_result", confirm_id: "cf-1", status: "approved" }),
    );
    expect(decoded?.frame).toEqual({
      kind: "confirmation_result",
      confirmId: "cf-1",
      status: "approved",
    });
  });

  // SPEC-080 R-3/R-6: the v14 clarification frames. The decoder projects the
  // wire questions to the card view-model, mirrors the agentscope bound the
  // kernel already enforced (>=2 options), and NEVER reads ``preview`` — a
  // named fast-follow that does not ride v14.
  it("maps clarification_request questions to the card view-model", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "clarification_request",
        clarification_id: "cl-1",
        questions: [
          {
            question: "Which environment?",
            header: "Environment",
            context: "pick one",
            multi_select: true,
            options: [
              { label: "staging", description: "non-production" },
              { label: "production", description: "customer-facing" },
            ],
          },
        ],
      }),
    );
    expect(decoded?.frame).toEqual({
      kind: "clarification_request",
      clarificationId: "cl-1",
      questions: [
        {
          question: "Which environment?",
          header: "Environment",
          context: "pick one",
          multiSelect: true,
          options: [
            { label: "staging", description: "non-production" },
            { label: "production", description: "customer-facing" },
          ],
        },
      ],
    });
  });

  it("defaults multiSelect, omits an empty context, and never reads preview", () => {
    const frame = decodeEventBlock(
      sseBlock({
        type: "clarification_request",
        clarification_id: "cl-1",
        questions: [
          {
            question: "Which environment?",
            header: "Environment",
            context: "",
            preview: "question-preview-must-not-survive",
            options: [
              {
                label: "staging",
                description: "non-production",
                preview: "option-preview-must-not-survive",
              },
              { label: "production", description: "customer-facing" },
            ],
          },
        ],
      }),
    )?.frame;
    expect(frame).toEqual({
      kind: "clarification_request",
      clarificationId: "cl-1",
      questions: [
        {
          question: "Which environment?",
          header: "Environment",
          multiSelect: false,
          options: [
            { label: "staging", description: "non-production" },
            { label: "production", description: "customer-facing" },
          ],
        },
      ],
    });
    const json = JSON.stringify(frame);
    expect(json).not.toContain("question-preview-must-not-survive");
    expect(json).not.toContain("option-preview-must-not-survive");
  });

  it("drops a clarification question with fewer than two options", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "clarification_request",
        clarification_id: "cl-1",
        questions: [
          {
            question: "Solo?",
            header: "Solo",
            options: [{ label: "a", description: "only one" }],
          },
          {
            question: "Pair?",
            header: "Pair",
            options: [
              { label: "a", description: "first" },
              { label: "b", description: "second" },
            ],
          },
        ],
      }),
    );
    expect(decoded?.frame).toEqual({
      kind: "clarification_request",
      clarificationId: "cl-1",
      questions: [
        {
          question: "Pair?",
          header: "Pair",
          multiSelect: false,
          options: [
            { label: "a", description: "first" },
            { label: "b", description: "second" },
          ],
        },
      ],
    });
  });

  it("defaults clarification_request id to empty and questions to [] when absent", () => {
    expect(
      decodeEventBlock(sseBlock({ type: "clarification_request" }))?.frame,
    ).toEqual({
      kind: "clarification_request",
      clarificationId: "",
      questions: [],
    });
  });

  it("maps clarification_result answers and status", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "clarification_result",
        clarification_id: "cl-1",
        status: "answered",
        answers: [
          {
            question: "Which environment?",
            selected: ["staging", "qa"],
            other: "and prod",
          },
          { question: "How verbose?", selected: [] },
        ],
      }),
    );
    expect(decoded?.frame).toEqual({
      kind: "clarification_result",
      clarificationId: "cl-1",
      status: "answered",
      answers: [
        {
          question: "Which environment?",
          selected: ["staging", "qa"],
          other: "and prod",
        },
        { question: "How verbose?", selected: [] },
      ],
    });
  });

  it("defaults clarification_result status, filters non-string selections, omits absent answers", () => {
    const decoded = decodeEventBlock(
      sseBlock({
        type: "clarification_result",
        clarification_id: "cl-1",
        answers: [
          { question: "Which environment?", selected: ["staging", 42, null] },
        ],
      }),
    );
    expect(decoded?.frame).toEqual({
      kind: "clarification_result",
      clarificationId: "cl-1",
      status: "answered",
      answers: [{ question: "Which environment?", selected: ["staging"] }],
    });
    // No answers array at all => the frame omits it (an expiry/interrupt).
    expect(
      decodeEventBlock(
        sseBlock({
          type: "clarification_result",
          clarification_id: "cl-1",
          status: "expired",
        }),
      )?.frame,
    ).toEqual({
      kind: "clarification_result",
      clarificationId: "cl-1",
      status: "expired",
    });
  });

  it("maps error frames preferring error.message, then message", () => {
    const nested = decodeEventBlock(
      sseBlock({
        type: "error",
        error: { code: "confirmation_owner_mismatch", message: "wrong owner" },
      }),
    );
    expect(nested?.frame).toEqual({ kind: "error", message: "wrong owner" });

    const flat = decodeEventBlock(
      sseBlock({ type: "error", message: "upstream failed" }),
    );
    expect(flat?.frame).toEqual({ kind: "error", message: "upstream failed" });

    const bare = decodeEventBlock(sseBlock({ type: "error" }));
    expect(bare?.frame).toEqual({
      kind: "error",
      message: "The stream reported an error.",
    });
  });

  it("skips non-data blocks and malformed JSON instead of throwing", () => {
    expect(decodeEventBlock(": keep-alive")).toBeNull();
    expect(decodeEventBlock("event: ping")).toBeNull();
    expect(decodeEventBlock("data: {not json")).toBeNull();
    expect(decodeEventBlock("data: [1,2,3]")).toBeNull();
  });
});

describe("SseLineDecoder", () => {
  it("emits events only once their separator arrives", () => {
    const decoder = new SseLineDecoder();
    const first = decoder.push(
      sseBlock({ type: "message_delta", delta: "he", session_id: "s-1" }),
    );
    expect(first).toEqual([]);

    const second = decoder.push(
      `\n\n${sseBlock({ type: "message_delta", delta: "llo" })}\n\n`,
    );
    expect(second.map((event) => event.frame)).toEqual([
      { kind: "delta", text: "he" },
      { kind: "delta", text: "llo" },
    ]);
    expect(second[0]?.sessionId).toBe("s-1");
  });

  it("surfaces session_id even for unmodeled frames", () => {
    const decoder = new SseLineDecoder();
    const events = decoder.push(
      `${sseBlock({ type: "message_start", session_id: "s-9" })}\n\n`,
    );
    expect(events).toHaveLength(1);
    expect(events[0]?.sessionId).toBe("s-9");
    expect(events[0]?.frame).toBeNull();
  });

  it("drops a trailing partial block (legacy parity)", () => {
    const decoder = new SseLineDecoder();
    decoder.push(sseBlock({ type: "message_delta", delta: "partial" }));
    expect(decoder.push("")).toEqual([]);
  });
});
