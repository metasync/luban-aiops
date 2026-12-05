// useChatStream tests (SPEC-023 R-2): turn accumulation, HITL park/resume,
// card locking semantics, and session-switch abort. fetch is stubbed with
// canned SSE bodies; nothing here touches a real gateway.
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useChatStream } from "../useChatStream";

const encoder = new TextEncoder();

function sse(...payloads: Record<string, unknown>[]): string {
  return payloads
    .map((payload) => `data: ${JSON.stringify(payload)}\n\n`)
    .join("");
}

function streamBody(text: string): AsyncGenerator<Uint8Array> {
  return (async function* () {
    yield encoder.encode(text);
  })();
}

interface FakeResponse {
  ok: boolean;
  status: number;
  body: AsyncGenerator<Uint8Array> | null;
  // SPEC-031 R-4: error bodies ride a parsed JSON payload; openStream
  // calls this best-effort on non-OK responses.
  json?: () => Promise<unknown>;
}

function queueFetch(...responses: FakeResponse[]) {
  const calls: { url: string; init?: RequestInit }[] = [];
  let index = 0;
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const response = responses[index] ?? responses[responses.length - 1];
    index += 1;
    return Promise.resolve(response);
  });
  return calls;
}

const okStream = (text: string): FakeResponse => ({
  ok: true,
  status: 200,
  body: streamBody(text),
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("useChatStream", () => {
  it("retains live plan context without sending plan approval authority", async () => {
    const calls = queueFetch(okStream(sse({ type: "confirmation_request", confirm_id: "cf-plan",
      session_id: "s-plan", pending_calls: [], plan_id: "plan-1", step_index: 2, step_count: 3,
      plan_summary: "Repair checkout" })), okStream(sse({ type: "message_end" })));
    const { result } = renderHook(() => useChatStream());
    await act(async () => { await result.current.send("repair"); });
    expect(result.current.turns[0].confirmations[0].planContext).toEqual({
      planId: "plan-1", stepIndex: 2, stepCount: 3, summary: "Repair checkout",
    });
    await act(async () => { await result.current.decide("cf-plan", "deny"); });
    expect(JSON.parse(String(calls[1].init?.body))).toEqual({
      session_id: "s-plan", confirm_id: "cf-plan", decision: "deny",
    });
  });

  it("keeps authorization metadata inert without approval, navigation, or follow-up requests", async () => {
    const location = { href: "https://portal.test/" };
    vi.stubGlobal("location", location);
    const calls = queueFetch(okStream(sse(
      { type: "message_start", session_id: "s-1" },
      { type: "authorization_required", auth_challenge_id: "11111111-1111-4111-8111-111111111111",
        target: "Automation", expires_at: "2030-01-01T00:00:00Z",
        provider_url: "https://provider.test/", confirm_id: "cf-injected", approval_kind: "flow" },
      { type: "message_end", session_id: "s-1" },
    )));
    const { result } = renderHook(() => useChatStream());
    await act(async () => { await result.current.send("Check Automation"); });
    expect(calls).toHaveLength(1);
    expect(location.href).toBe("https://portal.test/");
    expect(result.current.streaming).toBe(false);
    const turn = result.current.turns[0];
    expect(turn.completed).toBe(true);
    expect(turn.confirmationPending).toBe(false);
    expect(turn.confirmations).toEqual([]);
    expect(turn.authorizations).toEqual([{ kind: "authorization_required",
      authChallengeId: "11111111-1111-4111-8111-111111111111", target: "Automation", expiresAt: "2030-01-01T00:00:00Z" }]);
    expect(JSON.stringify(turn)).not.toContain("cf-injected");
    expect(JSON.stringify(turn)).not.toContain("https://provider.test/");
  });

  it("retains delivery metadata and relays email acknowledgment on resume", async () => {
    const delivery = { type: "secret_delivery", delivery_id: "11111111-1111-4111-8111-111111111111",
      channel: "portal_copy", expires_at: "2030-01-01T00:00:00Z" };
    const calls = queueFetch(okStream(sse(delivery, delivery, {
      type: "confirmation_request", confirm_id: "cf-email", session_id: "s-email", pending_calls: [],
    })), okStream(sse({ type: "confirmation_result", confirm_id: "cf-email", status: "approved" })));
    const { result } = renderHook(() => useChatStream());
    await act(async () => { await result.current.send("Generate and email a password"); });
    expect(result.current.turns[0].secretDeliveries).toHaveLength(1);
    expect(result.current.turns[0].secretDeliveries?.[0].deliveryId).toBe(delivery.delivery_id);
    await act(async () => { await result.current.decide("cf-email", "approve", true); });
    expect(JSON.parse(String(calls[1].init?.body))).toEqual({ session_id: "s-email",
      confirm_id: "cf-email", decision: "approve", recipient_warning_acknowledged: true });
  });

  it("accumulates deltas, learns the session id, and marks completion", async () => {
    queueFetch(
      okStream(
        sse(
          { type: "message_start", session_id: "s-1" },
          { type: "message_delta", delta: "Hello ", session_id: "s-1" },
          { type: "message_delta", delta: "world", session_id: "s-1" },
          { type: "message_end", session_id: "s-1" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("hi there", { userId: "amy" });
    });

    expect(result.current.sessionId).toBe("s-1");
    expect(result.current.streaming).toBe(false);
    const turn = result.current.turns[0];
    expect(turn?.userMessage).toBe("hi there");
    expect(turn?.replyText).toBe("Hello world");
    expect(turn?.completed).toBe(true);
  });

  it("completes a turn when the stream closes without a terminal frame", async () => {
    // Live dev-k8s capture (SPEC-023 walkthrough): the kernel may emit
    // empty message_delta frames and close the stream right after the
    // last delta, with no message_end. The turn must still complete so
    // the bubble stops loading (legacy parity).
    queueFetch(
      okStream(
        sse(
          { type: "message_delta", session_id: "s-1" },
          { type: "message_delta", delta: "p", session_id: "s-1" },
          { type: "message_delta", delta: "ong", session_id: "s-1" },
          { type: "message_delta", session_id: "s-1" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("ping", { userId: "amy" });
    });

    expect(result.current.streaming).toBe(false);
    const turn = result.current.turns[0];
    expect(turn?.replyText).toBe("pong");
    expect(turn?.completed).toBe(true);
    expect(turn?.confirmationPending).toBe(false);
  });

  it("parks on confirmation_request and resumes via POST confirm", async () => {
    const calls = queueFetch(
      okStream(
        sse(
          { type: "message_delta", delta: "Checking… ", session_id: "s-1" },
          {
            type: "confirmation_request",
            confirm_id: "cf-1",
            message: "Restart the pod?",
            session_id: "s-1",
            pending_calls: [
              {
                tool_name: "k8s.restart_pod",
                call_id: "c-2",
                risk_level: "write",
              },
            ],
          },
        ),
      ),
      okStream(
        sse(
          { type: "confirmation_result", confirm_id: "cf-1", status: "approved" },
          { type: "tool_call", call_id: "c-2", tool_name: "k8s.restart_pod" },
          {
            type: "tool_result",
            call_id: "c-2",
            tool_name: "k8s.restart_pod",
            status: "success",
            session_id: "s-1",
          },
          { type: "message_delta", delta: "Done.", session_id: "s-1" },
          { type: "message_end", session_id: "s-1" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });

    const turn = result.current.turns[0];
    expect(turn?.confirmationPending).toBe(true);
    expect(turn?.completed).toBe(false);
    expect(turn?.confirmations[0]).toMatchObject({
      confirmId: "cf-1",
      status: "pending",
      mutating: true,
      sessionId: "s-1",
    });

    await act(async () => {
      await result.current.decide("cf-1", "approve");
    });

    // The confirm call POSTs the parked session/confirm ids.
    const confirmCall = calls[1];
    expect(confirmCall?.url).toContain("/api/v1/chat/confirm");
    expect(JSON.parse(String(confirmCall?.init?.body))).toEqual({
      session_id: "s-1",
      confirm_id: "cf-1",
      decision: "approve",
    });

    const after = result.current.turns[0];
    expect(after?.confirmations[0]).toMatchObject({
      status: "approved",
      note: "Approved — the parked reply resumed.",
    });
    // Resumed frames attach to the same turn (parked-turn restoration).
    // SPEC-035 R-2: the resumed text opens a new paragraph after the
    // tool frames so a segment-start heading still renders as markdown.
    expect(after?.replyText).toBe("Checking… \n\nDone.");
    expect(after?.toolCalls).toHaveLength(1);
    expect(after?.toolResults).toHaveLength(1);
    expect(after?.completed).toBe(true);
  });

  it("carries the browser-flow headline onto the parked card (SPEC-051 R-6)", async () => {
    // The live card-push path: useChatStream threads frame.flowSummary
    // (decoded from the wire flow_summary) onto the ConfirmationCard so the
    // card headlines the workflow intent, not a bare web.click.
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-flow",
          session_id: "s-1",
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
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("reset alice's password", { userId: "amy" });
    });

    expect(result.current.turns[0]?.confirmationPending).toBe(true);
    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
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

  // SPEC-035 R-2: text segments separated by tool frames accumulate with
  // exactly one paragraph break at each boundary, so block markdown at a
  // segment start (a `## Heading`) still renders as a heading live.
  it("opens a new paragraph after tool frames in a running turn", async () => {
    queueFetch(
      okStream(
        sse(
          { type: "message_start", session_id: "s-1" },
          {
            type: "message_delta",
            delta: "Checking the controller.",
            session_id: "s-1",
          },
          {
            type: "tool_call",
            call_id: "c-1",
            tool_name: "k8s.list_pods",
            session_id: "s-1",
          },
          {
            type: "tool_result",
            call_id: "c-1",
            tool_name: "k8s.list_pods",
            status: "success",
            session_id: "s-1",
          },
          {
            type: "message_delta",
            delta: "## Pod Restart Summary",
            session_id: "s-1",
          },
          {
            type: "message_delta",
            delta: "\n\nAll pods restarted.",
            session_id: "s-1",
          },
          { type: "message_end", session_id: "s-1" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart the pod", { userId: "amy" });
    });

    const turn = result.current.turns[0];
    expect(turn?.replyText).toBe(
      "Checking the controller.\n\n## Pod Restart Summary\n\nAll pods restarted.",
    );
    expect(turn?.toolCalls).toHaveLength(1);
    expect(turn?.toolResults).toHaveLength(1);
  });

  it("never prefixes a break when tool frames precede any text", async () => {
    // The segment break only separates two non-empty segments; a turn
    // that opens with tool evidence must not start with blank lines.
    queueFetch(
      okStream(
        sse(
          { type: "message_start", session_id: "s-1" },
          {
            type: "tool_call",
            call_id: "c-1",
            tool_name: "k8s.list_pods",
            session_id: "s-1",
          },
          {
            type: "tool_result",
            call_id: "c-1",
            tool_name: "k8s.list_pods",
            status: "success",
            session_id: "s-1",
          },
          { type: "message_delta", delta: "Found three pods.", session_id: "s-1" },
          { type: "message_end", session_id: "s-1" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("list pods", { userId: "amy" });
    });

    expect(result.current.turns[0]?.replyText).toBe("Found three pods.");
  });

  it("locks the card as expired on HTTP 410", async () => {
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-1",
          session_id: "s-1",
          pending_calls: [],
        }),
      ),
      { ok: false, status: 410, body: null },
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });
    await act(async () => {
      await result.current.decide("cf-1", "deny");
    });

    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
      status: "expired",
      note: "This confirmation expired before a decision was applied.",
    });
    // The TURN must settle, not just the card. ChatView derives its activity
    // indicator from !completed && !confirmationPending && !error, so locking
    // the card while leaving the turn unfinished spun the assistant bubble
    // forever — an expired card rendered exactly like a hung agent.
    expect(result.current.turns[0]?.completed).toBe(true);
    expect(result.current.turns[0]?.confirmationPending).toBe(false);
  });

  // SPEC-031 R-4: two approvers click at once — the loser's confirm call
  // returns the structured already_resolved 409 and the card must flip
  // to the winner's outcome with attribution instead of staying pending.
  it("flips the card to the winner's outcome on a 409 already_resolved", async () => {
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-1",
          session_id: "s-1",
          pending_calls: [],
        }),
      ),
      {
        ok: false,
        status: 409,
        body: null,
        json: () =>
          Promise.resolve({
            detail: {
              reason: "already_resolved",
              status: "denied",
              decider_user_id: "luban-approver",
              decision: "deny",
              decided_at: "2026-08-25T10:05:00Z",
            },
          }),
      },
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });
    await act(async () => {
      await result.current.decide("cf-1", "approve");
    });

    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
      status: "denied",
      note: "Already resolved by luban-approver at 2026-08-25T10:05:00Z.",
      deciderUserId: "luban-approver",
      decidedAt: "2026-08-25T10:05:00Z",
    });
    // The winner's outcome is final for this operator, so the turn settles
    // too — otherwise the loser's bubble spins on a decided card.
    expect(result.current.turns[0]?.completed).toBe(true);
    expect(result.current.turns[0]?.confirmationPending).toBe(false);
  });

  it("keeps the card retryable on an unstructured 409", async () => {
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-1",
          session_id: "s-1",
          pending_calls: [],
        }),
      ),
      {
        ok: false,
        status: 409,
        body: null,
        json: () => Promise.resolve({ detail: "conflict" }),
      },
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });
    await act(async () => {
      await result.current.decide("cf-1", "approve");
    });

    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
      status: "pending",
      note: "Confirm request failed (409).",
    });
    // Retryable means still parked: the turn must NOT settle, or the bubble
    // spins on a card the operator can still answer and the session panel
    // drops its "awaiting approval" tag.
    expect(result.current.turns[0]?.confirmationPending).toBe(true);
    expect(result.current.turns[0]?.completed).toBe(false);
  });

  it("locks the card as error when the resumed stream ends without confirmation_result", async () => {
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-1",
          session_id: "s-1",
          pending_calls: [],
        }),
      ),
      okStream(
        sse({ type: "message_delta", delta: "partial", session_id: "s-1" }),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });
    await act(async () => {
      await result.current.decide("cf-1", "approve");
    });

    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
      status: "error",
      note: "The confirmation stream ended unexpectedly.",
    });
  });

  it("locks the card from a mid-stream error frame", async () => {
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-1",
          session_id: "s-1",
          pending_calls: [],
        }),
      ),
      okStream(
        sse({
          type: "error",
          error: { code: "confirmation_owner_mismatch", message: "wrong owner" },
        }),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });
    await act(async () => {
      await result.current.decide("cf-1", "approve");
    });

    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
      status: "error",
      note: "wrong owner",
    });
  });

  it("keeps the card pending and retryable on a non-terminal confirm failure", async () => {
    queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-1",
          session_id: "s-1",
          pending_calls: [],
        }),
      ),
      { ok: false, status: 502, body: null },
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", { userId: "amy" });
    });
    await act(async () => {
      await result.current.decide("cf-1", "approve");
    });

    expect(result.current.turns[0]?.confirmations[0]).toMatchObject({
      status: "pending",
      note: "Confirm request failed (502).",
    });
  });

  // SPEC-080 R-7: a read-only AskUser parks the turn exactly like a
  // confirmation, but the OWNER answers in-line (POST
  // .../clarification/answer) and the response IS the resumed same-turn
  // stream, opening with the answered clarification_result. No approver and
  // no approve/deny verb ride the request.
  describe("clarification park/resume (SPEC-080 R-7)", () => {
    const clQuestion = {
      question: "Which environment?",
      header: "Environment",
      multi_select: false,
      options: [
        { label: "staging", description: "non-production" },
        { label: "production", description: "customer-facing" },
      ],
    };
    // A fresh response per call: an async-generator body can only be consumed
    // once, so tests must not share a single FakeResponse instance.
    const parkResponse = () =>
      okStream(
        sse(
          { type: "message_delta", delta: "Checking ", session_id: "s-1" },
          {
            type: "clarification_request",
            clarification_id: "cl-1",
            session_id: "s-1",
            questions: [clQuestion],
          },
        ),
      );
    const stagingAnswer = [
      { question: "Which environment?", selected: ["staging"] },
    ];

    it("parks on clarification_request and resumes via POST answer", async () => {
      const calls = queueFetch(
        parkResponse(),
        okStream(
          sse(
            {
              type: "clarification_result",
              clarification_id: "cl-1",
              status: "answered",
              answers: stagingAnswer,
            },
            {
              type: "tool_call",
              call_id: "c-9",
              tool_name: "k8s.deploy",
              session_id: "s-1",
            },
            {
              type: "tool_result",
              call_id: "c-9",
              tool_name: "k8s.deploy",
              status: "success",
              session_id: "s-1",
            },
            {
              type: "message_delta",
              delta: "Deployed to staging.",
              session_id: "s-1",
            },
            { type: "message_end", session_id: "s-1" },
          ),
        ),
      );

      const { result } = renderHook(() => useChatStream());
      await act(async () => {
        await result.current.send("deploy it", { userId: "amy" });
      });

      const turn = result.current.turns[0];
      expect(turn?.clarificationPending).toBe(true);
      expect(turn?.completed).toBe(false);
      // A clarification never touches the confirmation surface.
      expect(turn?.confirmations).toEqual([]);
      expect(turn?.clarifications[0]).toMatchObject({
        clarificationId: "cl-1",
        status: "pending",
        sessionId: "s-1",
      });
      expect(turn?.clarifications[0].questions[0]).toEqual({
        question: "Which environment?",
        header: "Environment",
        multiSelect: false,
        options: [
          { label: "staging", description: "non-production" },
          { label: "production", description: "customer-facing" },
        ],
      });

      await act(async () => {
        await result.current.answer("cl-1", stagingAnswer);
      });

      // The answer POSTs to the session-scoped clarification endpoint carrying
      // ONLY the owner's selections — no decision verb, no approver id.
      const answerCall = calls[1];
      expect(answerCall?.url).toContain(
        "/api/v1/sessions/s-1/clarification/answer",
      );
      expect(answerCall?.init?.method).toBe("POST");
      expect(JSON.parse(String(answerCall?.init?.body))).toEqual({
        clarification_id: "cl-1",
        answers: stagingAnswer,
      });

      const after = result.current.turns[0];
      expect(after?.clarifications[0]).toMatchObject({
        status: "answered",
        note: "Answered — the parked reply resumed.",
        answers: stagingAnswer,
      });
      // The resumed frames attach to the SAME parked turn.
      expect(after?.replyText).toBe("Checking \n\nDeployed to staging.");
      expect(after?.toolCalls).toHaveLength(1);
      expect(after?.toolResults).toHaveLength(1);
      expect(after?.completed).toBe(true);
      expect(after?.clarificationPending).toBe(false);
    });

    it("locks the clarification as expired on HTTP 410", async () => {
      queueFetch(parkResponse(), { ok: false, status: 410, body: null });
      const { result } = renderHook(() => useChatStream());
      await act(async () => {
        await result.current.send("deploy it", { userId: "amy" });
      });
      await act(async () => {
        await result.current.answer("cl-1", stagingAnswer);
      });
      expect(result.current.turns[0]?.clarifications[0]).toMatchObject({
        status: "expired",
        note: "This clarification expired before an answer was applied.",
      });
      expect(result.current.turns[0]?.completed).toBe(true);
      expect(result.current.turns[0]?.clarificationPending).toBe(false);
    });

    it("flips the clarification to the winner's outcome on a 409 already_resolved", async () => {
      queueFetch(parkResponse(), {
        ok: false,
        status: 409,
        body: null,
        json: () =>
          Promise.resolve({
            detail: {
              reason: "already_resolved",
              status: "answered",
              decider_user_id: "luban-operator",
              decided_at: "2026-08-25T10:05:00Z",
            },
          }),
      });
      const { result } = renderHook(() => useChatStream());
      await act(async () => {
        await result.current.send("deploy it", { userId: "amy" });
      });
      await act(async () => {
        await result.current.answer("cl-1", [
          { question: "Which environment?", selected: ["production"] },
        ]);
      });
      expect(result.current.turns[0]?.clarifications[0]).toMatchObject({
        status: "answered",
        note: "Already resolved by luban-operator at 2026-08-25T10:05:00Z.",
      });
      expect(result.current.turns[0]?.completed).toBe(true);
      expect(result.current.turns[0]?.clarificationPending).toBe(false);
    });

    it("locks the clarification as error when the resumed stream ends without clarification_result", async () => {
      queueFetch(
        parkResponse(),
        okStream(
          sse({ type: "message_delta", delta: "partial", session_id: "s-1" }),
        ),
      );
      const { result } = renderHook(() => useChatStream());
      await act(async () => {
        await result.current.send("deploy it", { userId: "amy" });
      });
      await act(async () => {
        await result.current.answer("cl-1", stagingAnswer);
      });
      expect(result.current.turns[0]?.clarifications[0]).toMatchObject({
        status: "error",
        note: "The clarification stream ended unexpectedly.",
      });
      expect(result.current.turns[0]?.completed).toBe(true);
    });

    it("ignores an answer for a clarification that is no longer pending", async () => {
      // Locked-card guard: once answered, a second answer() is a no-op (opens
      // no third stream), mirroring decide()'s guard against a doomed retry.
      const calls = queueFetch(
        parkResponse(),
        okStream(
          sse(
            {
              type: "clarification_result",
              clarification_id: "cl-1",
              status: "answered",
              answers: stagingAnswer,
            },
            { type: "message_end", session_id: "s-1" },
          ),
        ),
      );
      const { result } = renderHook(() => useChatStream());
      await act(async () => {
        await result.current.send("deploy it", { userId: "amy" });
      });
      await act(async () => {
        await result.current.answer("cl-1", stagingAnswer);
      });
      expect(calls).toHaveLength(2);
      await act(async () => {
        await result.current.answer("cl-1", [
          { question: "Which environment?", selected: ["production"] },
        ]);
      });
      expect(calls).toHaveLength(2);
    });
  });

  it("clears turns and repoints the session on setSession (switch abort)", async () => {
    queueFetch(
      okStream(
        sse(
          { type: "message_delta", delta: "first", session_id: "s-1" },
          { type: "message_end", session_id: "s-1" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("hi", { userId: "amy" });
    });
    expect(result.current.turns).toHaveLength(1);

    act(() => {
      result.current.setSession("s-2");
    });
    expect(result.current.turns).toHaveLength(0);
    expect(result.current.sessionId).toBe("s-2");
    expect(result.current.streaming).toBe(false);
  });

  it("maps a 401 stream open to the sign-in message", async () => {
    queueFetch({ ok: false, status: 401, body: null });

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("hi", { userId: "amy" });
    });

    expect(result.current.turns[0]?.error).toBe(
      "Not authenticated. Please sign in from the sidebar first.",
    );
  });

  // SPEC-023 R-4 invariant II: a voice-composed turn can park a
  // confirmation, but the decision surface stays pure — POST confirm
  // carries only {session_id, confirm_id, decision}, never a modality.
  it("keeps input_modality off the confirmation decision surface", async () => {
    const calls = queueFetch(
      okStream(
        sse({
          type: "confirmation_request",
          confirm_id: "cf-v",
          session_id: "s-v",
          pending_calls: [
            { tool_name: "k8s.restart_pod", call_id: "c-v", risk_level: "write" },
          ],
        }),
      ),
      okStream(
        sse(
          { type: "confirmation_result", confirm_id: "cf-v", status: "approved" },
          { type: "message_end", session_id: "s-v" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("restart it", {
        userId: "amy",
        inputModality: "voice",
      });
    });
    expect(calls[0]?.url).toContain("input_modality=voice");

    await act(async () => {
      await result.current.decide("cf-v", "approve");
    });

    const confirmCall = calls[1];
    expect(confirmCall?.url).toContain("/api/v1/chat/confirm");
    expect(JSON.parse(String(confirmCall?.init?.body))).toEqual({
      session_id: "s-v",
      confirm_id: "cf-v",
      decision: "approve",
    });
  });

  // SPEC-024 R-4: the composer's model selection rides the stream open
  // as a query parameter; the runtime validates it fail-closed.
  it("propagates the selected model onto the stream request", async () => {
    const calls = queueFetch(
      okStream(
        sse(
          { type: "message_start", session_id: "s-m" },
          { type: "message_end", session_id: "s-m" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("hi", { userId: "amy", model: "deepseek-chat" });
    });
    expect(calls[0]?.url).toContain("model=deepseek-chat");
    expect(result.current.turns[0]?.completed).toBe(true);
  });

  it("omits the model parameter when no selection is made", async () => {
    const calls = queueFetch(
      okStream(sse({ type: "message_end", session_id: "s-m" })),
    );

    const { result } = renderHook(() => useChatStream());
    await act(async () => {
      await result.current.send("hi", { userId: "amy" });
    });
    expect(calls[0]?.url).not.toContain("model=");
  });

  // Live-walkthrough defect: a stale workspace pointer (deleted session)
  // rode along on the stream request and the gateway answered with an
  // empty stream, rendering "(no response received)". With the gateway
  // now answering 404 eagerly, send must self-heal: drop the pointer and
  // retry once with server-side auto-creation.
  it("retries without the session id after a 404 stale-session open", async () => {
    const calls = queueFetch(
      { ok: false, status: 404, body: null },
      okStream(
        sse(
          { type: "message_start", session_id: "s-new" },
          { type: "message_delta", delta: "recovered", session_id: "s-new" },
          { type: "message_end", session_id: "s-new" },
        ),
      ),
    );

    const { result } = renderHook(() => useChatStream());
    act(() => {
      result.current.setSession("s-deleted", []);
    });
    await act(async () => {
      await result.current.send("list pods running", { userId: "amy" });
    });

    expect(calls[0]?.url).toContain("session_id=s-deleted");
    expect(calls[1]?.url).not.toContain("session_id=");
    expect(result.current.sessionId).toBe("s-new");
    const turn = result.current.turns[0];
    expect(turn?.replyText).toBe("recovered");
    expect(turn?.completed).toBe(true);
    expect(turn?.error).toBeUndefined();
  });

  it("surfaces the error when the retry after a 404 also fails", async () => {
    queueFetch(
      { ok: false, status: 404, body: null },
      { ok: false, status: 502, body: null },
    );

    const { result } = renderHook(() => useChatStream());
    act(() => {
      result.current.setSession("s-deleted", []);
    });
    await act(async () => {
      await result.current.send("hi", { userId: "amy" });
    });

    expect(result.current.sessionId).toBeNull();
    const turn = result.current.turns[0];
    expect(turn?.error).toContain("502");
    expect(turn?.completed).toBe(false);
  });
});
