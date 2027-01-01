#!/bin/sh

# SPEC-089 S5 joint live-acceptance drive (policy-center <-> luban-ci-mcp).
#
# Closes the recorded R-5 network dependency by the operator-ratified
# co-deployment path (2027-01-01): a dev acceptance instance of the
# luban-ci-mcp S5 client runs in dev-luban-aiops beside policy-center, so the
# existing same-namespace NetworkPolicy admits it with no policy widening.
#
# The client image is built from the luban-ci-mcp repo WORKING TREE (the S5
# client ships contract-first ahead of its own release train):
#   cd ../luban/luban-ci-mcp && docker build --platform linux/arm64 \
#     -t luban-aiops/luban-ci-mcp:s5-acceptance-ab7bcd5-wt .
# Override with IMAGE=... . The instance is ephemeral: this script creates it,
# drives the joint legs, and tears it down (no Service — the drive runs via
# `kubectl exec` against localhost, so the instance has no ingress surface).
#
# Legs (all against the REAL deployed policy-center, mock operation backend —
# the Argo backend is S2-verified and out of this gate's scope):
#   read-allow          whoami resource succeeds (policy allow, audited)
#   approval-pending    register_location -> Approval pending, nothing submitted
#   approval-dedupe     repeat call returns the same approval_id
#   human-approve       distinct human (luban-approver, OIDC JWT) decides approve
#   grant-submits       re-call submits exactly one (mock) operation
#   grant-recall        further re-calls stay granted (approval remains valid;
#                       the mock backend mints a fresh operation each submit —
#                       operation-level dedupe is the Argo backend's S2 scope)
#   human-deny          a second approval is decided deny by the human
#   deny-submits-nothing re-call after deny is denied, nothing submitted
#   outage-fail-closed  policy-center scaled to 0 -> call denied, audited
#   expiry-denies       (EXPIRY_LEG=1, default) TTL temporarily 30s -> expired
#                       approval denies the re-call; TTL restored to its
#                       pre-churn value
#
# The human decide token is minted the genuine way: Keycloak ROPC for the
# dev-only luban-approver test user (reconcile-luban-realm.sh) -> identity-broker
# /api/v1/auth/refresh -> platform JWT with authentication_source=oidc. The dev
# mint (/api/v1/auth/token) is development-source and correctly rejected by the
# decide route. Tokens travel via stdin, never argv.
#
# Usage: sh policy-center-s5-acceptance.sh   (after `make deploy`)
#   EXPIRY_LEG=0 skips the TTL-churn leg; IMAGE=... overrides the client image.

set -eu

NAMESPACE=${NAMESPACE:-dev-luban-aiops}
IMAGE=${IMAGE:-luban-aiops/luban-ci-mcp:s5-acceptance-ab7bcd5-wt}
NAME=luban-ci-mcp-acceptance
KEYCLOAK_BASE_URL=${KEYCLOAK_BASE_URL:-https://idp.apps.metasync.cc}
KEYCLOAK_REALM=${KEYCLOAK_REALM:-luban-aiops}
OIDC_CLIENT_ID=${OIDC_CLIENT_ID:-luban-aiops-portal}
APPROVER_USER=${APPROVER_USER:-luban-approver}
# Dev-only shared test password (reconcile-luban-realm.sh); never a real secret.
LUBAN_TEST_USER_PASSWORD=${LUBAN_TEST_USER_PASSWORD:-luban-dev-2026}
PF_PORT=${PF_PORT:-18099}
EXPIRY_LEG=${EXPIRY_LEG:-1}
# Unique per run: approval idempotency keys must not collide with prior runs'
# already-decided records in the durable store.
RUN_ID=${RUN_ID:-$(date +%s)}
KUBECTL=${KUBECTL_BIN:-kubectl}

PF_PID=""
TTL_PATCHED=0
SCALED_DOWN=0
ORIG_TTL=""

cleanup() {
  rc=$?
  if [ "$TTL_PATCHED" = "1" ]; then
    echo "== restoring POLICY_CENTER_APPROVAL_TTL_SECONDS=${ORIG_TTL:-3600} =="
    "$KUBECTL" -n "$NAMESPACE" patch configmap platform-runtime-config \
      --type merge -p "{\"data\":{\"POLICY_CENTER_APPROVAL_TTL_SECONDS\":\"${ORIG_TTL:-3600}\"}}" >/dev/null || true
    "$KUBECTL" -n "$NAMESPACE" rollout restart deploy/policy-center >/dev/null 2>&1 || true
    "$KUBECTL" -n "$NAMESPACE" rollout status deploy/policy-center --timeout=120s >/dev/null 2>&1 || true
  fi
  if [ "$SCALED_DOWN" = "1" ]; then
    echo "== restoring policy-center replicas=1 =="
    "$KUBECTL" -n "$NAMESPACE" scale deploy/policy-center --replicas=1 >/dev/null 2>&1 || true
    "$KUBECTL" -n "$NAMESPACE" rollout status deploy/policy-center --timeout=120s >/dev/null 2>&1 || true
  fi
  [ -n "$PF_PID" ] && kill "$PF_PID" >/dev/null 2>&1 || true
  "$KUBECTL" -n "$NAMESPACE" delete deploy "$NAME" --ignore-not-found >/dev/null 2>&1 || true
  "$KUBECTL" -n "$NAMESPACE" delete sa "$NAME" --ignore-not-found >/dev/null 2>&1 || true
  "$KUBECTL" -n luban-ci delete rolebinding,role "$NAME-config-read" --ignore-not-found >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT INT TERM

echo "== preflight =="
"$KUBECTL" -n "$NAMESPACE" rollout status deploy/policy-center --timeout=60s
"$KUBECTL" -n "$NAMESPACE" get secret policy-center-runtime-secrets >/dev/null

echo "== deploying acceptance instance ($IMAGE) =="
# Least-privilege identity: the mock operation backend never writes to the
# cluster; the write path's only cluster read is the luban-config registry
# ConfigMap. A resourceName-scoped get Role in luban-ci — no cluster-wide
# grant, no submit verb (narrower than the client's own snd ClusterRole).
"$KUBECTL" -n "$NAMESPACE" apply -f - <<EOF
apiVersion: v1
kind: ServiceAccount
metadata:
  name: $NAME
EOF
"$KUBECTL" -n luban-ci apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: $NAME-config-read
rules:
- apiGroups: [""]
  resources: ["configmaps"]
  resourceNames: ["luban-config"]
  verbs: ["get"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: $NAME-config-read
subjects:
- kind: ServiceAccount
  name: $NAME
  namespace: $NAMESPACE
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: $NAME-config-read
EOF
"$KUBECTL" -n "$NAMESPACE" apply -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata:
  name: $NAME
  labels:
    app: $NAME
spec:
  replicas: 1
  selector:
    matchLabels:
      app: $NAME
  template:
    metadata:
      labels:
        app: $NAME
    spec:
      serviceAccountName: $NAME
      containers:
      - name: server
        image: $IMAGE
        imagePullPolicy: IfNotPresent
        ports:
        - containerPort: 8000
        env:
        - {name: LUBAN_CI_MCP_TRANSPORT, value: streamable-http}
        - {name: LUBAN_CI_MCP_HOST, value: 0.0.0.0}
        - {name: LUBAN_CI_MCP_PORT, value: "8000"}
        - {name: LUBAN_CI_MCP_HTTP_PATH, value: /mcp}
        - {name: LUBAN_CI_MCP_SCHEMA_DIR, value: /app/shared/contracts/schemas}
        - {name: LUBAN_CI_MCP_POLICY_PROVIDER, value: policy-center}
        - {name: LUBAN_CI_MCP_POLICY_CENTER_ENDPOINT, value: "http://policy-center:8000/policy/evaluate"}
        - name: LUBAN_CI_MCP_POLICY_CENTER_TOKEN
          valueFrom:
            secretKeyRef:
              name: policy-center-runtime-secrets
              key: POLICY_CENTER_MACHINE_TOKEN
        - {name: LUBAN_CI_MCP_APPROVAL_PROVIDER, value: policy-center}
        - {name: LUBAN_CI_MCP_APPROVAL_ENDPOINT, value: "http://policy-center:8000"}
        - {name: LUBAN_CI_MCP_OPERATION_BACKEND, value: mock}
        # The deployed luban-config stores the cluster registry under the
        # cluster_map key (snd/prd -> kubernetes.default.svc URLs); the
        # client's default key is cluster_registry. Point it at the real key.
        - {name: LUBAN_CI_MCP_CLUSTER_REGISTRY_KEY, value: cluster_map}
        - {name: LUBAN_CI_MCP_DEFAULT_TENANTS, value: '["dwt"]'}
        - {name: LUBAN_CI_MCP_DEFAULT_ENVIRONMENTS, value: '["snd"]'}
        - {name: LUBAN_CI_MCP_DEFAULT_CLUSTERS, value: '["snd"]'}
        - {name: LUBAN_CI_MCP_DEFAULT_ROLES, value: '["developer"]'}
        - {name: LUBAN_CI_MCP_AUDIT_SINK, value: stderr}
        - {name: LUBAN_CI_MCP_OTEL_SERVICE_NAME, value: luban-ci-mcp-acceptance}
        readinessProbe:
          httpGet: {path: /descriptor, port: 8000}
          initialDelaySeconds: 3
          periodSeconds: 5
        securityContext:
          allowPrivilegeEscalation: false
          runAsNonRoot: true
          runAsUser: 10001
          capabilities: {drop: [ALL]}
          seccompProfile: {type: RuntimeDefault}
        resources:
          requests: {cpu: 50m, memory: 64Mi}
          limits: {cpu: 500m, memory: 256Mi}
EOF
"$KUBECTL" -n "$NAMESPACE" rollout status deploy/"$NAME" --timeout=120s

echo "== minting human approver JWT (ROPC -> identity-broker refresh) =="
# Credentials travel via stdin (--data-binary @-), never curl argv.
KC_JSON=$(printf 'grant_type=password&client_id=%s&username=%s&password=%s&scope=openid' \
  "$OIDC_CLIENT_ID" "$APPROVER_USER" "$LUBAN_TEST_USER_PASSWORD" \
  | curl -sS -X POST \
      "$KEYCLOAK_BASE_URL/realms/$KEYCLOAK_REALM/protocol/openid-connect/token" \
      --data-binary @-)
REFRESH_TOKEN=$(printf '%s' "$KC_JSON" | jq -er '.refresh_token')
"$KUBECTL" -n "$NAMESPACE" port-forward svc/identity-service "$PF_PORT:8000" >/dev/null 2>&1 &
PF_PID=$!
sleep 2
HUMAN_TOKEN=$(printf '{"refresh_token":"%s"}' "$REFRESH_TOKEN" \
  | curl -sS -X POST "http://localhost:$PF_PORT/api/v1/auth/refresh" \
      -H 'Content-Type: application/json' --data-binary @- | jq -er '.access_token')
kill "$PF_PID" >/dev/null 2>&1 || true
PF_PID=""
printf '%s' "$HUMAN_TOKEN" | python3 -c '
import base64, json, sys
p = sys.stdin.read().split(".")[1]
c = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
assert c.get("authentication_source") == "oidc", "not a human OIDC token"
assert "approver" in c.get("roles", []), "approver role missing"
assert "act" not in c, "delegated token is not human"
print("human token OK: sub=%s roles=%s" % (c["sub"], c["roles"]))
'

# The MCP driver runs inside the acceptance pod (the image ships the mcp SDK).
# Program via argv (no secrets); the human token arrives on stdin line 1.
DRIVER=$(cat <<'PY'
import asyncio, json, sys
import urllib.request
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

HUMAN = sys.stdin.readline().strip()
LEG = sys.argv[1] if len(sys.argv) > 1 else "main"
RUN = sys.argv[2] if len(sys.argv) > 2 else "0"
PC = "http://policy-center:8000"
ARGS = {"project": "dwt", "app_name": "s5-acceptance", "environment": "snd"}
K1 = f"s5-acc-{RUN}-001"
K2 = f"s5-acc-{RUN}-002"
K3 = f"s5-acc-{RUN}-003"

def env_of(r):
    return json.loads(r.content[0].text)

async def decide(aid, decision):
    req = urllib.request.Request(
        f"{PC}/approvals/{aid}/decision",
        data=json.dumps({"decision": decision}).encode(),
        headers={"Authorization": f"Bearer {HUMAN}",
                 "Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode())

async def run():
    report = []
    def rec(leg, ok, **kw):
        report.append({"leg": leg, "ok": bool(ok), **kw})
    async with create_mcp_http_client() as http_client:
      async with streamable_http_client("http://localhost:8000/mcp", http_client=http_client) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            if LEG == "main":
                rr = await s.read_resource("luban://whoami")
                who = json.loads(rr.contents[0].text)
                rec("read-allow", True, subject=who.get("subject"), roles=who.get("roles"))
                e1 = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K1}))
                a1 = e1.get("approval") or {}
                rec("approval-pending", a1.get("status") == "pending" and not e1.get("result"),
                    approval_id=a1.get("approval_id"), status=a1.get("status"))
                e1b = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K1}))
                rec("approval-dedupe", (e1b.get("approval") or {}).get("approval_id") == a1.get("approval_id"),
                    approval_id=(e1b.get("approval") or {}).get("approval_id"))
                code, body = await decide(a1["approval_id"], "approve")
                rec("human-approve", code == 200 and body.get("status") == "approved",
                    http=code, status=body.get("status"), approver=body.get("approver"))
                e2 = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K1}))
                op = (e2.get("result") or {}).get("operation_id")
                rec("grant-submits", e2.get("accepted") is True and bool(op), operation_id=op, raw=e2)
                e2b = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K1}))
                op2 = (e2b.get("result") or {}).get("operation_id")
                # The approved approval stays valid: no new pending approval,
                # call accepted. Operation-level dedupe (same operation_id on
                # retry) is the Argo backend's label-selector behaviour (S2);
                # the mock backend mints a fresh operation per submit.
                rec("grant-recall-still-granted",
                    e2b.get("accepted") is True and bool(op2) and not e2b.get("approval"),
                    operation_id=op2)
                e3 = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K2}))
                a2 = e3.get("approval") or {}
                code, body = await decide(a2["approval_id"], "deny")
                rec("human-deny", code == 200 and body.get("status") == "denied",
                    http=code, status=body.get("status"))
                e4 = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K2}))
                rec("deny-submits-nothing", e4.get("accepted") is False and not e4.get("result")
                    and bool(e4.get("denied_reason")),
                    denied_reason=e4.get("denied_reason"))
            elif LEG == "outage":
                e = env_of(await s.call_tool("get_operation", {"operation_id": "op-does-not-exist"}))
                reason = e.get("denied_reason") or ""
                rec("outage-fail-closed", e.get("accepted") is False and "policy-center" in reason,
                    denied_reason=reason)
            elif LEG == "expiry":
                e = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K3}))
                a = e.get("approval") or {}
                rec("expiry-pending", a.get("status") == "pending",
                    approval_id=a.get("approval_id"), expires_at=a.get("expires_at"), raw=e)
                await asyncio.sleep(35)
                e2 = env_of(await s.call_tool("register_location", {**ARGS, "idempotency_key": K3}))
                rec("expiry-denies", e2.get("accepted") is False and not e2.get("result")
                    and bool(e2.get("denied_reason")),
                    denied_reason=e2.get("denied_reason"), raw=e2)
    print(json.dumps(report, indent=1))
    if not all(x["ok"] for x in report):
        sys.exit(1)

asyncio.run(run())
PY
)

drive() {
  printf '%s\n' "$HUMAN_TOKEN" | "$KUBECTL" -n "$NAMESPACE" exec -i deploy/"$NAME" -- \
    /app/.venv/bin/python -c "$DRIVER" "$1" "$RUN_ID"
}

# Rollout-ready is not the same as serving: after a restart the pod can pass
# readiness a moment before the app answers. Probe the real evaluate route
# (401 without a token still proves the HTTP surface is up) so a leg never
# races startup and misreads a fail-closed startup deny as a leg outcome.
wait_pc_serving() {
  i=0
  while [ "$i" -lt 30 ]; do
    code=$("$KUBECTL" -n "$NAMESPACE" exec deploy/"$NAME" -- \
      /app/.venv/bin/python -c \
      'import urllib.request,urllib.error;
try: urllib.request.urlopen("http://policy-center:8000/policy/evaluate", timeout=2)
except urllib.error.HTTPError as e: print(e.code)
except Exception: print("down")' 2>/dev/null || echo down)
    case "$code" in 401|405|400|422) return 0 ;; esac
    sleep 2
    i=$((i + 1))
  done
  echo "policy-center not serving after rollout" >&2
  return 1
}

echo "== leg group: main (read / pending / dedupe / grant / deny) =="
drive main

echo "== leg group: outage (policy-center scaled to 0) =="
SCALED_DOWN=1
"$KUBECTL" -n "$NAMESPACE" scale deploy/policy-center --replicas=0
"$KUBECTL" -n "$NAMESPACE" wait --for=delete pod -l app=policy-center --timeout=90s
drive outage
"$KUBECTL" -n "$NAMESPACE" scale deploy/policy-center --replicas=1
"$KUBECTL" -n "$NAMESPACE" rollout status deploy/policy-center --timeout=120s
wait_pc_serving
# Clear the flag only after the restore succeeded — under set -e a failed
# restore must leave the flag set so the cleanup trap still retries it.
SCALED_DOWN=0

if [ "$EXPIRY_LEG" = "1" ]; then
  echo "== leg group: expiry (TTL temporarily 30s; restored on exit) =="
  ORIG_TTL=$("$KUBECTL" -n "$NAMESPACE" get configmap platform-runtime-config \
    -o jsonpath='{.data.POLICY_CENTER_APPROVAL_TTL_SECONDS}')
  [ -n "$ORIG_TTL" ] || ORIG_TTL=3600
  TTL_PATCHED=1
  "$KUBECTL" -n "$NAMESPACE" patch configmap platform-runtime-config \
    --type merge -p '{"data":{"POLICY_CENTER_APPROVAL_TTL_SECONDS":"30"}}'
  "$KUBECTL" -n "$NAMESPACE" rollout restart deploy/policy-center
  "$KUBECTL" -n "$NAMESPACE" rollout status deploy/policy-center --timeout=120s
  wait_pc_serving
  drive expiry
  "$KUBECTL" -n "$NAMESPACE" patch configmap platform-runtime-config \
    --type merge -p "{\"data\":{\"POLICY_CENTER_APPROVAL_TTL_SECONDS\":\"$ORIG_TTL\"}}"
  "$KUBECTL" -n "$NAMESPACE" rollout restart deploy/policy-center
  "$KUBECTL" -n "$NAMESPACE" rollout status deploy/policy-center --timeout=120s
  TTL_PATCHED=0
fi

echo "== audit evidence (client stderr, decision provenance) =="
"$KUBECTL" -n "$NAMESPACE" logs deploy/"$NAME" --tail=400 \
  | grep -F 'policy-center' | tail -20

echo "PASS: S5 joint live-acceptance legs green (acceptance instance torn down on exit)"