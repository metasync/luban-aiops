"""SPEC-083 provider-boundary cumulative budget transport.

A single lease enforces the operator-authorized request/token/deadline budget
across EVERY provider attempt of an acceptance run (diagnosis fan-out,
composition elicitation, staging, review continuation, denial narrative).
Enforcement sits at the chat-model boundary — the last platform-owned seam
before the SDK issues a provider request — not in flags, estimates, or
post-hoc usage accounting:

* ``ProviderBudgetLease.reserve`` atomically refuses a call once the request
  cap, the reserved-token cap, or the absolute deadline would be exceeded.
  Reservation uses a conservative UPPER BOUND (estimated input + configured
  max output), so a call can never start that could overshoot the budget.
* ``reconcile`` replaces the reservation with the provider-reported actual
  usage. Missing usage, usage above the reservation, or cumulative actual
  above the cap POISONS the lease: every later call fails closed. An
  unaccounted response is never treated as free.
* ``BudgetedChatModel`` additionally pins the wrapped model's SDK
  ``max_retries`` to 0, so one wrapped call is exactly one provider attempt.
  Agent-level output retries are a separate setting the adapter must verify
  (``AGENTSCOPE_MODEL_MAX_RETRIES=0``); the wrapper cannot see those.

Pure standard library; the wrapper duck-types the agentscope chat-model
surface (``__call__`` / ``generate_structured_output`` / ``usage``) so this
module imports nothing from the SDK or the service.
"""
from __future__ import annotations

import inspect
import json
import threading
import time
from typing import Any

# Fallback output ceiling when the model exposes no max_tokens parameter.
_DEFAULT_MAX_OUTPUT = 4096
# Conservative input estimate: one token per two characters plus per-message
# framing overhead. Underestimation is caught fail-closed at reconciliation.
_INPUT_OVERHEAD_PER_MESSAGE = 16


class BudgetExceeded(RuntimeError):
    """Stable, secret-free budget refusal. ``code`` is machine-readable."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def estimate_input_tokens(messages: Any, tools: Any = None) -> int:
    """Conservative upper-bound input estimate for reservation only."""
    total = 0
    for message in messages or []:
        content = getattr(message, "content", message)
        total += len(str(content)) // 2 + _INPUT_OVERHEAD_PER_MESSAGE
    if tools:
        total += len(json.dumps(tools, default=str)) // 2
    return total


def _usage_total(usage: Any) -> int | None:
    if usage is None:
        return None
    try:
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    except (TypeError, ValueError):
        return None
    if input_tokens < 0 or output_tokens < 0:
        return None
    return input_tokens + output_tokens


class ProviderBudgetLease:
    """One cumulative request/token/deadline lease for a whole acceptance run."""

    def __init__(self, max_requests: int, max_tokens: int, seconds: float,
                 clock=time.monotonic) -> None:
        if type(max_requests) is not int or max_requests <= 0:
            raise BudgetExceeded("budget_missing")
        if type(max_tokens) is not int or max_tokens <= 0:
            raise BudgetExceeded("budget_missing")
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise BudgetExceeded("budget_missing")
        self.max_requests = max_requests
        self.max_tokens = max_tokens
        self._clock = clock
        self.deadline = clock() + seconds
        self.requests = 0
        self.reserved_tokens = 0
        self.actual_tokens = 0
        self.poisoned: str | None = None
        self._closed = False
        self._lock = threading.Lock()

    def check_deadline(self) -> None:
        if self._clock() >= self.deadline:
            raise BudgetExceeded("deadline_exceeded")

    def reserve(self, estimated_tokens: int) -> int:
        """Atomically reserve one request plus an upper-bound token amount.

        Returns the reservation to pass back to ``reconcile``. Raises
        ``BudgetExceeded`` BEFORE any provider I/O when the lease is closed,
        poisoned, past deadline, or the caps would be exceeded.
        """
        if type(estimated_tokens) is not int or estimated_tokens < 0:
            raise BudgetExceeded("budget_missing")
        with self._lock:
            if self._closed:
                raise BudgetExceeded("lease_closed")
            if self.poisoned is not None:
                raise BudgetExceeded(self.poisoned)
            if self._clock() >= self.deadline:
                raise BudgetExceeded("deadline_exceeded")
            if self.requests + 1 > self.max_requests:
                raise BudgetExceeded("request_budget_exceeded")
            if self.reserved_tokens + estimated_tokens > self.max_tokens:
                raise BudgetExceeded("token_budget_exceeded")
            self.requests += 1
            self.reserved_tokens += estimated_tokens
            return estimated_tokens

    def reconcile(self, reserved: int, usage: Any) -> None:
        """Account the provider-reported actual usage for a reserved call.

        ``usage=None`` (or malformed) poisons the lease: an unaccounted
        response can never authorize another call. Actual above the
        reservation means the estimate was not an upper bound — also
        fail-closed. A failed call reconciles with a zero-usage sentinel via
        ``release`` instead.
        """
        actual = _usage_total(usage)
        with self._lock:
            self.reserved_tokens -= reserved
            if actual is None:
                self.poisoned = self.poisoned or "usage_unaccounted"
                return
            if actual > reserved:
                self.poisoned = self.poisoned or "usage_above_reservation"
            self.actual_tokens += actual
            if self.actual_tokens > self.max_tokens:
                self.poisoned = self.poisoned or "token_budget_exceeded"

    def release(self, reserved: int) -> None:
        """Return a reservation for a call that failed before any response."""
        with self._lock:
            self.reserved_tokens -= reserved

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def __enter__(self) -> "ProviderBudgetLease":
        return self

    def __exit__(self, *exc: Any) -> bool:
        self.close()
        return False


class BudgetedChatModel:
    """Wrap one chat model so every provider attempt rides the shared lease.

    Covers the blocking and streaming ``__call__`` paths and
    ``generate_structured_output`` (the router classifier seam). All other
    attributes delegate to the wrapped model unchanged. Streaming responses
    reconcile when the stream terminates (exhaustion, error, or ``aclose``);
    a stream closed before its usage chunk arrives poisons the lease.
    """

    def __init__(self, inner: Any, lease: ProviderBudgetLease) -> None:
        if not hasattr(inner, "max_retries"):
            raise BudgetExceeded("retry_policy_unsupported")
        # One wrapped call must be exactly one provider attempt: the SDK's
        # transport retry loop (default 3) is disabled at the boundary.
        inner.max_retries = 0
        self._inner = inner
        self._lease = lease

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _max_output(self) -> int:
        value = getattr(getattr(self._inner, "parameters", None), "max_tokens", None)
        return value if type(value) is int and value > 0 else _DEFAULT_MAX_OUTPUT

    async def __call__(self, messages: Any, tools: Any = None,
                       tool_choice: Any = None, **kwargs: Any) -> Any:
        reserved = self._lease.reserve(
            estimate_input_tokens(messages, tools) + self._max_output())
        try:
            result = await self._inner(messages, tools=tools,
                                       tool_choice=tool_choice, **kwargs)
        except BaseException:
            self._lease.release(reserved)
            raise
        if inspect.isasyncgen(result):
            return self._metered_stream(result, reserved)
        self._lease.reconcile(reserved, getattr(result, "usage", None))
        return result

    async def _metered_stream(self, stream: Any, reserved: int) -> Any:
        usage = None
        try:
            async for chunk in stream:
                self._lease.check_deadline()
                chunk_usage = getattr(chunk, "usage", None)
                if chunk_usage is not None:
                    usage = chunk_usage
                yield chunk
        finally:
            # Runs on exhaustion, error, and aclose alike. No usage chunk seen
            # means the attempt is unaccounted — poison rather than guess.
            self._lease.reconcile(reserved, usage)

    async def generate_structured_output(self, *args: Any, **kwargs: Any) -> Any:
        messages = args[0] if args else kwargs.get("messages")
        reserved = self._lease.reserve(
            estimate_input_tokens(messages) + self._max_output())
        try:
            result = await self._inner.generate_structured_output(*args, **kwargs)
        except BaseException:
            self._lease.release(reserved)
            raise
        self._lease.reconcile(reserved, getattr(result, "usage", None))
        return result
