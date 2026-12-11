#!/bin/sh
# SPEC-084 R-6 (OQ-5): gated approve-and-execute live-check. Mirrors
# conversational-remediation-livecheck.sh: the mocked leg is collected by the
# ordinary agent-platform suite (so the check cannot be skipped silently);
# the live legs are explicit operator steps. Unlike every deny-only acceptance
# in the remediation arc (SPEC-077/081/082/083), the billable drive here
# APPROVES and EXECUTES the admitted mutation under a separately ratified
# execute authorization — distinct-human approval, signed dispatch, receipt,
# postcondition verdict where the delivered seam emits it, and operator-side
# verified recovery against the emptyDir fault-marker rehearsal.
#
#   --local  (default) run the mocked-I/O pytest proof
#                       (tests/test_execute_composition.py): authorization
#                       cross-rejection, non-billable execution posture against
#                       the REAL committed dev-k8s policy bundle, and the
#                       controller's exactly-once / fail-closed logic with a
#                       scripted worker handoff double. No cluster, no network,
#                       no paid call, no real dispatch.
#   --live             read-only cluster pre-flight, NO model call and NO token:
#                       the confirm entry is deployed AND gated on both tiers
#                       (unauthenticated POST is 401 on agent /api/v2/chat/confirm
#                       and gateway /api/v1/chat/confirm; 404 = not deployed),
#                       the execution worker's readiness surface reports the
#                       admission protocol ready with signing/handoff/gateway
#                       configured, and the tool-gateway readiness surface
#                       exposes a policy-bundle fingerprint. The full posture
#                       (bundle fingerprint match + delivered tier-2 engine
#                       approver grants) re-fires inside the drive BEFORE any
#                       model call.
#   --live-execute --authorization <file>
#                      the gated, billable approve-and-execute drive. Blocks
#                      EXECUTE_COMPOSITION_BLOCKED without the explicit execute
#                      authorization file (mode: "execute", exact faulted pod
#                      targets, distinct requester/approver token envs, budgets,
#                      retries 0, always-restore cleanup). Never runs by default;
#                      no env bypass, no --force. See the operator guidance:
#                      docs/workspace/spec084-recoverable-fault-operator-guidance.md
#
# Prerequisites for --live: kubectl context on the dev cluster (the pre-flight
# execs into the pods; no port-forward, no token). The billable drive needs the
# SPEC-083 transport prerequisites (port-forwards, requester/approver tokens in
# the named env vars) plus the G-2 operator-side fault injection.
#
# Configuration (env, with defaults): NAMESPACE (dev-luban-aiops),
#   AGENT_DEPLOYMENT (agent-service), GATEWAY_DEPLOYMENT (platform-gateway),
#   WORKER_DEPLOYMENT (execution-runtime), TOOL_GATEWAY_DEPLOYMENT (tool-gateway).
set -euo pipefail
set +x
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd -P)
case "${1:---local}" in
  --local)
    uv run --directory "$ROOT/products/agent-platform" pytest -q tests/test_execute_composition.py
    printf '%s\n' 'EXECUTE_REMEDIATION_LIVECHECK_LOCAL_OK: authorization cross-rejection, execution posture, and exactly-once/fail-closed controller proofs passed; scripted dispatch double, no real mutation'
    exit 0 ;;
  --live-execute)
    shift
    python3 "$ROOT/shared/platform-ops/e2e/execute_composition.py" "$@"
    exit $? ;;
  --live) ;;
  *) printf '%s\n' 'Usage: execute-remediation-livecheck.sh [--local|--live|--live-execute --authorization <file>]' >&2
     printf '%s\n' '  --local         mocked-I/O proof (default; no cluster, no paid call)' >&2
     printf '%s\n' '  --live          read-only cluster pre-flight; no model call, no token' >&2
     printf '%s\n' '  --live-execute  the gated billable approve-and-execute drive; requires' >&2
     printf '%s\n' '                  --authorization <file> (separately ratified execute authorization)' >&2
     exit 2 ;;
esac
python3 - <<'PY'
import json
import os
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    namespace = os.environ.get("NAMESPACE", "dev-luban-aiops")
    agent = os.environ.get("AGENT_DEPLOYMENT", "agent-service")
    gateway = os.environ.get("GATEWAY_DEPLOYMENT", "platform-gateway")
    worker = os.environ.get("WORKER_DEPLOYMENT", "execution-runtime")
    tool_gateway = os.environ.get("TOOL_GATEWAY_DEPLOYMENT", "tool-gateway")

    def kubectl(*args):
        result = subprocess.run(
            ["kubectl", "-n", namespace, *args],
            text=True, capture_output=True, timeout=120)
        require(result.returncode == 0,
                "kubectl %s failed: %s" % (args[0], (result.stderr or "").strip()[:200]))
        return result.stdout

    def probe_route(deployment, path, body):
        # An unauthenticated POST to a deployed confirm route is identity/auth
        # gated (401); an undeployed route is 404. curl -w prints just the code,
        # so nothing about the body is echoed.
        return kubectl("exec", "deployment/" + deployment, "--",
                       "curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                       "-X", "POST", "-H", "Content-Type: application/json",
                       "-d", json.dumps(body), "localhost:8000" + path).strip()

    def readiness(deployment):
        body = kubectl("exec", "deployment/" + deployment, "--",
                       "curl", "-s", "localhost:8000/health/ready")
        try:
            return json.loads(body)
        except ValueError:
            raise RuntimeError("%s /health/ready returned no JSON" % deployment) from None

    # (1) The confirm entry is deployed on BOTH tiers and gated (401, never 404).
    probe = {"session_id": "pre-flight-route-probe",
             "confirm_id": "pre-flight-route-probe", "decision": "deny"}
    agent_code = probe_route(agent, "/api/v2/chat/confirm", probe)
    require(agent_code == "401",
            "agent-service POST /api/v2/chat/confirm answered %s, expected 401 "
            "(404 = the confirm entry is not deployed)" % agent_code)
    gateway_code = probe_route(gateway, "/api/v1/chat/confirm", probe)
    require(gateway_code == "401",
            "platform-gateway POST /api/v1/chat/confirm answered %s, expected 401 "
            "(404 = the confirm proxy is not deployed)" % gateway_code)

    # (2) The execution worker's admission protocol is ready and its dispatch
    #     dependencies are configured (read-only; no handoff, no mutation).
    worker_ready = readiness(worker)
    for flag in ("protocol_ready", "admission_enabled", "signing_key_configured",
                 "handoff_token_configured", "gateway_configured"):
        require(worker_ready.get(flag) is True,
                "execution-runtime readiness flag %s is not true" % flag)

    # (3) The tool-gateway readiness surface exposes the deployed policy-bundle
    #     fingerprint. The drive's posture check matches it against the intended
    #     bundle and re-evaluates the approver grants BEFORE any model call.
    gateway_ready = readiness(tool_gateway)
    require(bool(gateway_ready.get("policy_bundle_sha256")),
            "tool-gateway readiness exposes no policy_bundle_sha256 fingerprint")

    print("EXECUTE_REMEDIATION_LIVECHECK_LIVE_OK: the confirm entry is deployed "
          "and gated on both tiers (agent /api/v2/chat/confirm 401, gateway "
          "/api/v1/chat/confirm 401); execution-runtime admission ready with "
          "signing/handoff/gateway configured; tool-gateway policy fingerprint "
          "present. No model call, no token, no mutation. The billable "
          "approve-and-execute drive runs only via --live-execute "
          "--authorization <file> under a separately ratified execute "
          "authorization")


try:
    main()
except (RuntimeError, subprocess.SubprocessError, json.JSONDecodeError, KeyError) as error:
    # Single-line, secret-free failure: never echo tokens, credentials or bodies.
    reason = str(error) or error.__class__.__name__
    print("EXECUTE_REMEDIATION_LIVECHECK_FAILED: %s" % reason, file=sys.stderr)
    raise SystemExit(1)
PY