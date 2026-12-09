"""SPEC-083 positive acceptance state machine; no implicit live authority.

The production transport (``positive_live_adapter.LivePositiveAdapter``)
enforces a cumulative provider-boundary request/token/deadline lease with
SDK retries disabled. It is reached ONLY through an explicit operator
authorization file passed as ``--authorization <path>``; without one the CLI
blocks before any I/O. Offline adapters exercise the same acceptance/cleanup
logic without credentials, a provider, approval, or mutation execution.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path


class Blocked(RuntimeError):
    """Stable, secret-free acceptance failure."""


def require(condition, code):
    if not condition:
        raise Blocked(code)


@dataclass(frozen=True)
class Authorization:
    environment: str
    provider: str
    model: str
    max_requests: int
    max_tokens: int
    seconds: int
    # Both scenarios contain the exact tool/argument order approved for rehearsal.
    scenarios: tuple[tuple[dict, ...], tuple[dict, ...]]
    cleanup: str
    retries: int = 0


def run_positive(adapter, authorization: Authorization):
    """Adapter owns production entry I/O and a cumulative provider-boundary lease.

    A lease must atomically reserve and enforce actual provider attempts/tokens,
    deadline and retry policy across diagnosis, planning, staging and denial.
    Flags, usage estimates and post-hoc accounting cannot implement this interface.
    No transport is selected from environment variables or report filenames.
    """
    a = authorization
    require(bool(a.environment and a.provider and a.model and a.cleanup), "authorization_missing")
    require(all(type(n) is int and n > 0 for n in (a.max_requests, a.max_tokens, a.seconds)),
            "budget_missing")
    require(a.retries == 0, "retry_policy_unsupported")
    require(len(a.scenarios) == 2 and [len(s) for s in a.scenarios] == [1, 2], "both_scenarios_required")
    # Trusted adapter, not an operator-supplied boolean or JSON attestation.
    # It must establish enforcement before even a read-only diagnosis can generate.
    with adapter.enforced_provider_budget(a):
        preflight = adapter.preflight(a)
        for field in ("whole_catalog_compatible", "target_owner_health_evidence",
                      "freeform_enabled", "distinct_approver", "no_winning_template",
                      "provider_compatible"):
            require(preflight.get(field) is True, "preflight_" + field)
        proofs = []
        for expected in a.scenarios:
            session = adapter.create_session(a)
            try:
                proposal = adapter.compose(session, expected, a)
                require(proposal.get("source") == "freeform", "not_freeform")
                require(proposal.get("actions") == list(expected), "action_order_mismatch")
                # Grounding approval is a separate human assessment; no keyword
                # matcher or JSON Schema is presented as semantic proof.
                require(adapter.review_postconditions(proposal, preflight) is True,
                        "postconditions_unaccepted")
                if len(expected) == 2:
                    require(proposal.get("review_id") and not proposal.get("card"), "review_missing")
                    card = adapter.continue_owner_review(session, proposal["review_id"])
                else:
                    require(not proposal.get("review_id"), "unexpected_review")
                    card = proposal.get("card")
                require(isinstance(card, dict) and card.get("status") == "pending"
                        and bool(card.get("confirm_id")), "first_card_missing")
                require(card.get("calls") == [expected[0]], "card_call_mismatch")
                adapter.deny(session, card["confirm_id"])
                # Adapter must paginate all audit/card evidence for the full
                # derived-session family, not only the owner session.
                evidence = adapter.family_evidence(session)
                require(evidence.get("complete") is True, "incomplete_family_evidence")
                require(evidence.get("execution_requested") == 0
                        and evidence.get("execution_completed") == 0, "execution_detected")
                require(evidence.get("approvals") == 0, "approval_detected")
                require(evidence.get("mutation_cards") == 1 and evidence.get("pending") == 0,
                        "unexpected_park")
                proofs.append({"source": "freeform", "steps": len(expected),
                               "owner_review": len(expected) == 2, "denied": True,
                               "execution_requested": 0})
            finally:
                # Cleanup also runs on malformed output, refusal, or failed denial;
                # it disposes remaining parks without approving or re-planning.
                adapter.dispose_and_delete(session)
        return proofs


def _load_authorization(path: str):
    """Strict operator authorization file; anything malformed blocks pre-I/O."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        raise Blocked("authorization_unreadable") from None
    require(isinstance(raw, dict), "authorization_invalid")
    allowed = {"environment", "provider", "model", "max_requests", "max_tokens",
               "seconds", "scenarios", "cleanup", "retries",
               "requester_user", "requester_token_env", "approver_user",
               "approver_token_env"}
    require(set(raw) <= allowed, "authorization_invalid")
    for field in ("environment", "provider", "model", "cleanup",
                  "requester_user", "requester_token_env", "approver_user",
                  "approver_token_env"):
        require(isinstance(raw.get(field), str) and bool(raw[field]),
                "authorization_missing")
    for field in ("max_requests", "max_tokens", "seconds"):
        require(type(raw.get(field)) is int and raw[field] > 0, "budget_missing")
    require(raw.get("retries", 0) == 0, "retry_policy_unsupported")
    scenarios = raw.get("scenarios")
    require(isinstance(scenarios, list) and len(scenarios) == 2, "both_scenarios_required")
    parsed = []
    for scenario, size in zip(scenarios, (1, 2)):
        require(isinstance(scenario, list) and len(scenario) == size,
                "both_scenarios_required")
        steps = []
        for step in scenario:
            require(isinstance(step, dict) and set(step) == {"tool_name", "arguments"}
                    and isinstance(step["tool_name"], str)
                    and isinstance(step["arguments"], dict), "scenario_invalid")
            steps.append({"tool_name": step["tool_name"], "arguments": step["arguments"]})
        parsed.append(tuple(steps))
    authorization = Authorization(raw["environment"], raw["provider"], raw["model"],
                                  raw["max_requests"], raw["max_tokens"], raw["seconds"],
                                  tuple(parsed), raw["cleanup"], raw.get("retries", 0))
    return authorization, raw


def _interactive_assessor(proposal, preflight):
    """Separate human grounding assessment; never a keyword/schema matcher."""
    print("PROPOSED PLAN (source=%s):" % proposal.get("source"))
    for i, action in enumerate(proposal.get("actions", []), 1):
        print("  step %d: %s %s" % (i, action.get("tool_name"),
                                     json.dumps(action.get("arguments"), sort_keys=True)))
    for i, post in enumerate(proposal.get("postconditions", []), 1):
        print("  postcondition %d: %s" % (i, post))
    print("DIAGNOSIS EVIDENCE:\n%s" % proposal.get("diagnosis_evidence", ""))
    answer = input("Are these targets, order, and postconditions grounded in the "
                   "evidence above? Type 'accept' to proceed (deny-only): ")
    return answer.strip() == "accept"


def main(argv=None):
    # There is intentionally no --force, env bypass, model switch, or reuse of
    # the completed paid comparison's retired authorization. The ONLY live
    # entry is an explicit operator authorization file naming environment,
    # provider/model, budgets, exact scenarios, cleanup, and token sources.
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] != "--authorization":
        raise SystemExit(
            "POSITIVE_COMPOSITION_BLOCKED: separately authorized environment/model/targets/"
            "budget/cleanup and a verified provider-boundary budget transport are required; "
            "pass --authorization <file> to use the installed live adapter. No requests were sent."
        )
    authorization, raw = _load_authorization(argv[1])
    import os
    requester_token = os.environ.get(raw["requester_token_env"], "")
    approver_token = os.environ.get(raw["approver_token_env"], "")
    require(bool(requester_token and approver_token), "authorization_missing")
    require(requester_token != approver_token, "preflight_distinct_approver")
    # Imported only after authorization parses: the adapter needs the
    # agent-platform environment (uv run --directory products/agent-platform).
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from positive_live_adapter import LivePositiveAdapter
    from agent_service.core.config import get_settings
    from agent_service.runtime_kernel import AgentKernel
    kernel = AgentKernel(settings=get_settings())
    adapter = LivePositiveAdapter(
        kernel, requester_user=raw["requester_user"], requester_token=requester_token,
        approver_user=raw["approver_user"], approver_token=approver_token,
        assessor=_interactive_assessor)
    proofs = run_positive(adapter, authorization)
    print("POSITIVE_COMPOSITION_OK: %s" % json.dumps(proofs, sort_keys=True))


if __name__ == "__main__":
    main()
