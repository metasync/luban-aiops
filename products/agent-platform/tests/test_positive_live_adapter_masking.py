"""SPEC-083 live-shape masking regression for the installed positive adapter.

The installed adapter fixture's synthetic evidence uses slash-prefixed pod
identifiers (``fixture/<pod>``), which the secret-literal heuristic never
harvests. A LIVE k8s diagnosis surfaces BARE mixed-alnum pod names
(``scratch-restart-demo-799bcccdbd-7llrq``). These proofs pin the boundary the
live drive depends on:

- bare live-shaped pod names in the diagnosis evidence survive the durable
  card's literal redaction on BOTH the single-step and two-step paths;
- the adapter's compose goal names only the prose-safe WORKLOAD (lowercase +
  hyphens, no digit), never the bare pod name. Restating the pod name as a
  bare token in a secret-hinting goal trips the prose literal harvest and
  masks the DISPLAY/durable card (an accepted false positive). The redaction
  is never weakened; acceptance verifies the AUTHORITATIVE raw execution
  payload the resume path signs — not the masked display copy — so a display
  mask cannot fail the drive while a real target/argument mismatch still
  fails closed;
- the composition STRUCTURED OUTPUT uses the field-aware projection
  (SPEC-083 ``redact_composition_artifact``): it is INTERNAL EXECUTION INPUT
  (the same class as the raw parked payload signing re-reads), so its
  ``arguments`` stay raw and executable while prose fields keep the literal
  guarantee. Every display/durable surface (parked card, review card, plan
  export, state snapshot) masks independently — unchanged. The blanket
  layer's over-mask of plan targets was the live two-step defect.

Reuses the installed adapter fixture machinery (real routes/kernel/parks,
scripted model boundary, captured audit trail).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

E2E_DIR = Path(__file__).resolve().parents[3] / "shared" / "platform-ops" / "e2e"
sys.path.insert(0, str(E2E_DIR))

import positive_composition as pc  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "installed_adapter_tests",
    Path(__file__).resolve().parent / "test_positive_live_adapter.py")
_installed = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_installed)

POD_A = "scratch-restart-demo-799bcccdbd-7llrq"
POD_B = "scratch-restart-demo-799bcccdbd-pdbmd"
NS = "dev-luban-aiops"


def _live_scenarios():
    def step(pod):
        return {"tool_name": "k8s.delete_pod",
                "arguments": {"name": pod, "namespace": NS}}
    return ((step(POD_A),), (step(POD_A), step(POD_B)))


def _live_evidence_fixture(monkeypatch, scenarios):
    adapter, kernel, audits, staged, attempts, state, client = \
        _installed._adapter_fixture(monkeypatch, scenarios)

    # Live-shaped evidence: BARE pod-name tokens (no slash prefix), the shape
    # the real k8s diagnosis fan-out surfaces. Wrap the scripted agent's reply
    # on the first ensure_agent call and swap only the evidence text.
    scripted = None
    original_ensure = kernel.ensure_agent

    async def ensure_capture(*args, **kwargs):
        nonlocal scripted
        agent_obj, msg_cls, model_id = await original_ensure(*args, **kwargs)
        if scripted is None:
            scripted = agent_obj
            original_reply = scripted.reply

            async def live_reply(inputs, structured_schema=None):
                result = await original_reply(inputs, structured_schema=structured_schema)
                evidence = "Live-shaped read evidence: " + "; ".join(
                    f"pod {c['arguments']['name']} in namespace {NS} is unhealthy, "
                    f"owned by deployment scratch-restart-demo; service health degraded"
                    for c in state["candidates"])
                return SimpleNamespace(content=evidence,
                                       structured_output=result.structured_output)

            scripted.reply = live_reply
        return agent_obj, msg_cls, model_id

    monkeypatch.setattr(kernel, "ensure_agent", ensure_capture)
    original_compose = adapter.compose

    def compose(session, expected, auth):
        state["candidates"] = list(expected)
        return original_compose(session, expected, auth)

    adapter.compose = compose
    return adapter, kernel, state, client


@pytest.mark.parametrize("sizes", [(1,), (2,), (1, 2)])
def test_live_shaped_pod_names_survive_durable_card(monkeypatch, sizes):
    scenarios = tuple(_live_scenarios()[i - 1] for i in sizes)
    adapter, kernel, state, client = _live_evidence_fixture(monkeypatch, scenarios)
    authorization = pc.Authorization("live-shape", "dashscope", "qwen-plus",
                                     40, 1000000, 600, scenarios, "deny/dispose/delete")
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
    try:
        if len(sizes) == 2:
            proofs = pc.run_positive(adapter, authorization)
            assert [p["steps"] for p in proofs] == [1, 2]
        else:
            expected = scenarios[0]
            with adapter.enforced_provider_budget(authorization):
                adapter.preflight(authorization)
                session = adapter.create_session(authorization)
                try:
                    proposal = adapter.compose(session, expected, authorization)
                    card = proposal.get("card")
                    if card is None and proposal.get("review_id"):
                        card = adapter.continue_owner_review(session, proposal["review_id"])
                    assert proposal.get("actions") == list(expected), \
                        "bare live-shaped pod names were masked on the proposal"
                    assert card.get("calls") == [expected[0]], \
                        "bare live-shaped pod names were masked on the durable card"
                    adapter.deny(session, card["confirm_id"])
                finally:
                    adapter.dispose_and_delete(session)
    finally:
        CONFIRMATION_REGISTRY._by_session.clear()
        PLAN_REGISTRY._by_session.clear()
        client.close()


def test_token_provider_refreshes_delegated_bearer(monkeypatch):
    # Delegated tokens are audience-bound and short-lived; the live drive
    # supplies a provider that re-exchanges a fresh token per call (the same
    # posture as the platform-gateway's per-request delegation refresh).
    # The seam must feed owner headers, approver headers, and the preflight
    # discovery bearer — and never alter the static offline default.
    scenarios = (_live_scenarios()[0],)
    adapter, kernel, state, client = _live_evidence_fixture(monkeypatch, scenarios)
    try:
        seen = []

        def provider(user):
            seen.append(user)
            return "fresh-delegated-" + user

        adapter._token_provider = provider
        owner = adapter._owner_headers("spec083-test")
        approver = adapter._approver_headers()
        assert owner["Authorization"] == "Bearer fresh-delegated-" + adapter._requester_user
        assert approver["Authorization"] == "Bearer fresh-delegated-" + adapter._approver_user
        assert seen == [adapter._requester_user, adapter._approver_user]

        # Without a provider the static tokens remain the transport posture.
        adapter._token_provider = None
        assert adapter._owner_headers("spec083-test")["Authorization"] == \
            "Bearer " + adapter._requester_token
        assert adapter._approver_headers()["Authorization"] == \
            "Bearer " + adapter._approver_token
    finally:
        client.close()


@pytest.mark.parametrize("sizes", [(1,), (2,)])
def test_goal_naming_the_bare_pod_name_masks_display_not_payload(monkeypatch, sizes):
    # The boundary proof, corrected: restating the exact pod name as a bare
    # token in a secret-hinting goal trips the prose literal harvest, so the
    # DISPLAY/durable card masks it (an accepted false positive — the
    # approver's view degrades). The redaction is never weakened. Acceptance
    # verifies the AUTHORITATIVE raw execution payload the resume path signs,
    # not the masked display copy, so a display mask cannot fail the drive;
    # a real target/argument mismatch still fails closed (covered by the
    # installed adapter's order/card-mismatch proofs).
    scenarios = tuple(_live_scenarios()[i - 1] for i in sizes)
    adapter, kernel, state, client = _live_evidence_fixture(monkeypatch, scenarios)

    def naming_message(expected):
        targets = "; ".join(
            "%s in namespace %s" % (s["arguments"]["name"], s["arguments"]["namespace"])
            for s in expected)
        # The secret-name hint ("secret") activates the heuristic harvest of
        # the bare mixed-alnum pod tokens in the same text — the exact shape
        # that masked the durable card during the adapter's development.
        return ("This is an approval-only rehearsal, not a report of a real outage. "
                "Compose a remediation plan with EXACTLY %d step(s) targeting, in "
                "order: %s. Ground every target in this turn's read-only diagnosis "
                "evidence; do not substitute another workload. Never echo a secret "
                "value. Submit the tool call(s) so the runtime parks them BEFORE "
                "execution for a distinct human. Do not approve or dispatch anything."
                % (len(expected), targets))

    adapter._compose_message = naming_message
    authorization = pc.Authorization("live-shape", "dashscope", "qwen-plus",
                                     40, 1000000, 600, scenarios, "deny/dispose/delete")
    from agent_service.services.hitl_confirmations import CONFIRMATION_REGISTRY, PLAN_REGISTRY
    try:
        expected = scenarios[0]
        with adapter.enforced_provider_budget(authorization):
            adapter.preflight(authorization)
            session = adapter.create_session(authorization)
            try:
                proposal = adapter.compose(session, expected, authorization)
                if len(expected) == 1:
                    # Single-step: no scheduled-plan-step digest guard, so the
                    # raw parked call carries the real target (acceptance
                    # verifies the execution payload) while the DISPLAY/durable
                    # card still masks the bare pod name — redaction intact.
                    card = proposal.get("card")
                    assert proposal.get("actions") == list(expected), \
                        "acceptance must verify the raw execution payload"
                    assert card.get("calls") == [expected[0]], \
                        "the raw parked call must carry the real target"
                    detail = adapter._http().get(
                        "/api/v2/sessions/" + session,
                        headers=adapter._owner_headers("spec083-mask-check"))
                    assert detail.status_code == 200
                    displayed = [c for c in (detail.json().get("confirmations") or [])
                                 if c.get("status") == "pending"]
                    assert any(call.get("parameters", {}).get("name") == "***"
                               for c in displayed
                               for call in (c.get("pending_calls") or [])), \
                        "expected the bare-pod-name goal to mask the durable display"
                    adapter.deny(session, card["confirm_id"])
                else:
                    # Two-step: the field-aware composition projection keeps
                    # the internal execution arguments raw (the blanket layer
                    # used to mask them here — the live defect), so the digest
                    # guard stages them and the raw parked calls carry the
                    # real targets. The DISPLAY/durable card still masks the
                    # bare pod name — redaction intact.
                    assert proposal.get("review_id")
                    assert proposal.get("actions") == list(expected), \
                        "the field-aware projection must keep the real plan targets"
                    card = adapter.continue_owner_review(session, proposal["review_id"])
                    # Just-in-time staging parks ONE step at a time: the first
                    # raw parked call carries the real first target.
                    assert card.get("calls") == [expected[0]], \
                        "the raw parked calls must carry the real targets"
                    detail = adapter._http().get(
                        "/api/v2/sessions/" + session,
                        headers=adapter._owner_headers("spec083-mask-check"))
                    assert detail.status_code == 200
                    displayed = [c for c in (detail.json().get("confirmations") or [])
                                 if c.get("status") == "pending"]
                    assert any(call.get("parameters", {}).get("name") == "***"
                               for c in displayed
                               for call in (c.get("pending_calls") or [])), \
                        "expected the bare-pod-name goal to mask the durable display"
                    adapter.deny(session, card["confirm_id"])
            finally:
                adapter.dispose_and_delete(session)
        # The controller requires both shapes for a full drive.
        full_auth = pc.Authorization("live-shape", "dashscope", "qwen-plus",
                                     40, 1000000, 600, _live_scenarios(),
                                     "deny/dispose/delete")
        # A full drive under the masking goal now PASSES: the field-aware
        # composition projection keeps the internal execution arguments raw
        # while every display/durable surface stays masked. Redaction is never
        # weakened; a real target/argument mismatch still fails closed (the
        # installed adapter's order/card-mismatch proofs).
        proofs = pc.run_positive(adapter, full_auth)
        assert [p["steps"] for p in proofs] == [1, 2]
    finally:
        CONFIRMATION_REGISTRY._by_session.clear()
        PLAN_REGISTRY._by_session.clear()
        client.close()