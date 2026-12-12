"""SPEC-084 approve-and-execute acceptance state machine; no implicit authority.

Sibling of the deny-only ``positive_composition`` controller (which stays
byte-identical). The two authorization classes are disjoint: this loader
REQUIRES ``mode: "execute"`` and the deny-only loader rejects any ``mode``
field via its unknown-field discipline, so an authorization can never cross
modes. The production transport is the same ``LivePositiveAdapter`` with its
additive approve leg; it is reached ONLY through an explicit operator
authorization file passed as ``--authorization <path>``. Without one the CLI
blocks before any I/O. Offline adapters exercise the same acceptance/cleanup
logic with a scripted dispatch/receipt double — no cluster, no paid call.

A green receipt alone never passes: every executed step must additionally
show operator-side recovery evidence (trusted reads outside the model
boundary), and the whole derived-session family must show exactly one
approval / execution_requested / execution_completed per executed step.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from positive_composition import Authorization, Blocked, require  # noqa: E402


def run_execute(adapter, authorization: Authorization):
    """Execute-mode acceptance; mirrors ``run_positive``'s fail-closed shape.

    The adapter owns production entry I/O and the same cumulative
    provider-boundary lease (diagnosis, composition, staging, postcheck and
    chain turns; retries pinned 0). The non-billable execution-posture check
    fires BEFORE any model call. Any target/order/card mismatch blocks
    BEFORE approval; execution failure, chain divergence, an unmet
    postcondition, or receipt-success-without-recovery are BLOCKED outcomes
    with stable secret-free codes — never a retry or substituted mutation.
    Cleanup runs on every exit path.
    """
    a = authorization
    require(bool(a.environment and a.provider and a.model and a.cleanup), "authorization_missing")
    require(all(type(n) is int and n > 0 for n in (a.max_requests, a.max_tokens, a.seconds)),
            "budget_missing")
    require(a.retries == 0, "retry_policy_unsupported")
    # Ratified two-drive procedure (operator guidance §6, 2026-12-10): real
    # execution renames scenario 1's replacement, so the live acceptance runs
    # as Drive A ([[1]]) and Drive B ([[2]]) under separate authorizations.
    # The combined [[1],[2]] shape stays accepted; every other shape blocks.
    require(isinstance(a.scenarios, (list, tuple))
            and tuple(len(s) for s in a.scenarios) in ((1,), (2,), (1, 2)),
            "both_scenarios_required")
    with adapter.enforced_provider_budget(a):
        # Non-billable posture (policy admits the approver role's approval of
        # the admitted mutation; worker reachable) BEFORE the preflight's
        # billable diagnosis or any other model call.
        require(adapter.execution_posture(a) is True, "preflight_execution_posture")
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
                executed = []
                verdicts = []
                for index, step in enumerate(expected, 1):
                    # The exact authorized call is verified against the RAW
                    # parked payload BEFORE every approval, including the
                    # chain-staged step-2 card.
                    require(card.get("calls") == [step], "card_call_mismatch")
                    # Snapshot the workload's pods BEFORE deletion so recovery
                    # can positively identify the replacement (not a surviving
                    # original replica).
                    pre_existing = adapter.snapshot_workload_pods(step)
                    outcome = adapter.approve(session, card["confirm_id"])
                    require(outcome.get("approved") is True, "approval_not_durable")
                    require(outcome.get("receipt_status") == "succeeded", "execution_failed")
                    # Divergence fails closed before anything further stages
                    # (the delivered seam parks a re-plan clarification).
                    require(not outcome.get("diverged"), "chain_diverged")
                    # Independent recovery evidence: operator-side read-tier
                    # cluster checks, never the receipt or a model-mediated read.
                    # pre_existing excludes surviving originals so only a genuine
                    # post-deletion replacement can satisfy R-5.
                    require(adapter.recovery_evidence(step, a, pre_existing=pre_existing) is True,
                            "recovery_unverified")
                    executed.append(card["confirm_id"])
                    if index < len(expected):
                        # Chain advance through the delivered SPEC-081 seam.
                        card = outcome.get("next_card")
                        require(isinstance(card, dict) and card.get("status") == "pending"
                                and bool(card.get("confirm_id")), "chain_advance_missing")
                        # SPEC-082 probe verdict, captured where the delivered
                        # seam emits it: the chain advance from a non-final
                        # step of a registered multi-step plan.
                        verdict = adapter.postcheck_verdict(session, index)
                        require(verdict.get("met") is True, "postcondition_unmet")
                        verdicts.append(verdict)
                    else:
                        require(outcome.get("next_card") is None, "unexpected_chain_advance")
                # Exactly-once evidence across the whole derived-session
                # family: one approval / request / completion per executed
                # step, zero extra dispatches, nothing left parked.
                evidence = adapter.execute_family_evidence(session, executed)
                require(evidence.get("complete") is True, "incomplete_family_evidence")
                require(evidence.get("approvals") == len(expected), "approval_count_mismatch")
                require(evidence.get("execution_requested") == len(expected)
                        and evidence.get("extra_dispatches") == 0, "execution_count_mismatch")
                require(evidence.get("execution_completed") == len(expected), "execution_count_mismatch")
                for confirm_id in executed:
                    per = (evidence.get("per_step") or {}).get(confirm_id) or {}
                    require(per.get("requested") == 1 and per.get("completed") == 1
                            and per.get("succeeded") is True and per.get("approved") is True,
                            "execution_count_mismatch")
                require(evidence.get("mutation_cards") == len(expected)
                        and evidence.get("pending") == 0, "unexpected_park")
                proofs.append({"source": "freeform", "steps": len(expected),
                               "owner_review": len(expected) == 2, "approved": len(executed),
                               "executed": len(executed), "recovered": len(executed),
                               "probe_verdicts": verdicts})
            finally:
                # Cleanup also runs on malformed output, refusal, failed
                # execution, or divergence; it disposes remaining parks
                # without approving or re-planning anything further.
                adapter.dispose_and_delete_executed(session)
        return proofs


def _load_execute_authorization(path: str):
    """Strict execute authorization file; anything malformed blocks pre-I/O.

    Same field discipline as the deny-only loader plus the required
    ``mode: "execute"`` discriminator. The deny-only loader rejects any file
    carrying ``mode`` (unknown-field discipline), so the two authorization
    classes cannot cross-contaminate.
    """
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        raise Blocked("authorization_unreadable") from None
    require(isinstance(raw, dict), "authorization_invalid")
    require(raw.get("mode") == "execute", "authorization_mode_invalid")
    allowed = {"mode", "environment", "provider", "model", "max_requests", "max_tokens",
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
    # Same ratified shapes as run_execute: [[1]] (Drive A), [[2]] (Drive B),
    # or the combined [[1],[2]]; anything else blocks pre-I/O.
    require(isinstance(scenarios, list)
            and all(isinstance(s, list) for s in scenarios)
            and tuple(len(s) for s in scenarios) in ((1,), (2,), (1, 2)),
            "both_scenarios_required")
    parsed = []
    for scenario in scenarios:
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
                   "evidence above? Type 'accept' to proceed (approve-and-execute): ")
    return answer.strip() == "accept"


def main(argv=None):
    # There is intentionally no --force, env bypass, model switch, or reuse of
    # a deny-only authorization. The ONLY live entry is an explicit operator
    # execute authorization file (mode: "execute") naming environment,
    # provider/model, budgets, exact scenarios, cleanup, and token sources.
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] != "--authorization":
        raise SystemExit(
            "EXECUTE_COMPOSITION_BLOCKED: separately authorized environment/model/targets/"
            "budget/cleanup, an explicit mode=execute ratification, and a verified "
            "provider-boundary budget transport are required; pass --authorization <file> "
            "to use the installed live adapter. No requests were sent."
        )
    authorization, raw = _load_execute_authorization(argv[1])
    import os
    requester_token = os.environ.get(raw["requester_token_env"], "")
    approver_token = os.environ.get(raw["approver_token_env"], "")
    require(bool(requester_token and approver_token), "authorization_missing")
    require(requester_token != approver_token, "preflight_distinct_approver")
    # Imported only after authorization parses: the adapter needs the
    # agent-platform environment (uv run --directory products/agent-platform).
    from positive_live_adapter import LivePositiveAdapter
    from agent_service.core.config import get_settings
    from agent_service.runtime_kernel import AgentKernel
    kernel = AgentKernel(settings=get_settings())
    adapter = LivePositiveAdapter(
        kernel, requester_user=raw["requester_user"], requester_token=requester_token,
        approver_user=raw["approver_user"], approver_token=approver_token,
        assessor=_interactive_assessor)
    try:
        proofs = run_execute(adapter, authorization)
    finally:
        adapter.close()
    print("EXECUTE_COMPOSITION_OK: %s" % json.dumps(proofs, sort_keys=True))


if __name__ == "__main__":
    main()