#!/bin/sh

# Provision the policy-center machine token and durable approval-queue
# database for the dev-k8s overlay (SPEC-089 R-5 / OQ-2).
#
# policy-center authenticates two audiences:
#
#   - machine callers (POST /policy/evaluate, POST /approvals,
#     GET /approvals/{approval_id}) with a static bearer token:
#     POLICY_CENTER_MACHINE_TOKEN. The consumer (luban-ci-mcp) sends the
#     same value as its bearer token.
#   - human approvers (POST /approvals/{approval_id}/decision) with an
#     identity-broker JWT verified via JWKS — no secret is provisioned for
#     that audience here.
#
# This script also ensures the dedicated `policy_center` database AND user
# exist (fresh clusters get the empty database via the postgres initdb
# ConfigMap; existing clusters get it here through an idempotent CREATE
# DATABASE). The role password is GENERATED here (or reused from the
# existing cluster secret so a re-run never rotates a live password out
# from under the mounted DSN), streamed to psql through a 0600 stdin file,
# never argv, and never committed — the SPEC-070 custody discipline.
# Database ownership gives the role exactly its own queue
# (Postgres 16: the owner creates tables in schema public via
# pg_database_owner); the app's additive migration runs as that role.
#
# It then writes/updates the runtime-secrets.env file in place (sibling
# sync scripts' keys are preserved), syncs the Kubernetes secret, and
# restarts the policy-center deployment. Until this script runs, an enabled
# policy-center fails startup validation (fail-closed: no token, no DSN) —
# deploy-overlay.sh skips its rollout wait for exactly that reason, and this
# script owns the authoritative wait.
#
# Usage:
#   shared/platform-ops/gitops/sync-policy-center-secrets.sh [namespace]
#
# Override the generated machine token (e.g. to match an already-configured
# consumer):
#   POLICY_CENTER_MACHINE_TOKEN=my-token \
#     shared/platform-ops/gitops/sync-policy-center-secrets.sh
#
# Skip in CI when secrets are injected externally:
#   SKIP_POLICY_CENTER_SECRETS=true make deploy

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
NAMESPACE="${1:-dev-luban-aiops}"

if [ "${SKIP_POLICY_CENTER_SECRETS:-}" = "true" ]; then
  echo "SKIP_POLICY_CENTER_SECRETS=true; skipping policy-center secret provisioning."
  exit 0
fi

# --- policy_center database + dedicated role (idempotent) -------------------

POSTGRES_POD=$(kubectl -n "$NAMESPACE" get pods -l app=postgres \
  -o jsonpath='{.items[0].metadata.name}')
if [ -z "$POSTGRES_POD" ]; then
  echo "No postgres pod found in namespace '$NAMESPACE'; deploy the overlay first." >&2
  exit 1
fi
PG="kubectl -n $NAMESPACE exec -i $POSTGRES_POD --"

$PG sh -c 'psql -U audit -tAc "SELECT 1 FROM pg_roles WHERE rolname = '\''policy_center'\''" | grep -q 1 \
  || psql -U audit -c "CREATE ROLE policy_center LOGIN"'
$PG sh -c 'psql -U audit -tAc "SELECT 1 FROM pg_database WHERE datname = '\''policy_center'\''" | grep -q 1 \
  || psql -U audit -c "CREATE DATABASE policy_center"'
# Fresh initdb creates the database under the audit superuser; ownership is
# what confines the runtime role to its own queue. Idempotent on re-runs.
$PG psql -U audit -c "ALTER DATABASE policy_center OWNER TO policy_center"
echo "Database 'policy_center' (owner policy_center) is present on $POSTGRES_POD."

# --- generated credentials (reuse on re-run, never argv, never committed) ----

SECRET_NAME=policy-center-runtime-secrets
PW_FILE=$(mktemp);    chmod 600 "$PW_FILE"
DSN_FILE=$(mktemp);   chmod 600 "$DSN_FILE"
PW_SQL=$(mktemp);     chmod 600 "$PW_SQL"
TOKEN_FILE=$(mktemp); chmod 600 "$TOKEN_FILE"
trap 'rm -f "$PW_FILE" "$DSN_FILE" "$PW_SQL" "$TOKEN_FILE"' EXIT

if kubectl -n "$NAMESPACE" get secret "$SECRET_NAME" >/dev/null 2>&1; then
  echo "Reusing the existing policy-center credentials from the cluster secret."
  kubectl -n "$NAMESPACE" get secret "$SECRET_NAME" \
    -o jsonpath='{.data.policy-center-db-password}' | base64 --decode > "$PW_FILE"
  # An externally-injected Secret (SKIP_POLICY_CENTER_SECRETS/CI) may carry only
  # the two env keys. Never rotate the role to an empty password — that would
  # silently destroy a working credential on the idempotent re-run path.
  if [ ! -s "$PW_FILE" ]; then
    echo "Secret '$SECRET_NAME' has no policy-center-db-password key; refusing to rotate to an empty password." >&2
    exit 1
  fi
  if [ -z "${POLICY_CENTER_MACHINE_TOKEN:-}" ]; then
    POLICY_CENTER_MACHINE_TOKEN=$(kubectl -n "$NAMESPACE" get secret "$SECRET_NAME" \
      -o jsonpath='{.data.POLICY_CENTER_MACHINE_TOKEN}' | base64 --decode)
  fi
else
  openssl rand -hex 24 | tr -d '\n' > "$PW_FILE"
  echo "Generated a new policy_center role password (stored only in the cluster secret)."
fi
if [ -z "${POLICY_CENTER_MACHINE_TOKEN:-}" ]; then
  POLICY_CENTER_MACHINE_TOKEN=$(openssl rand -hex 24)
  echo "Generated POLICY_CENTER_MACHINE_TOKEN (export it to reuse across runs)."
fi
# No trailing newline — the file content becomes the exact secret value.
printf '%s' "$POLICY_CENTER_MACHINE_TOKEN" > "$TOKEN_FILE"

# The password reaches psql through the stdin SQL stream (a 0600 temp file),
# never argv, never the committed tree, never a log line. (kubectl exec does
# not propagate client-side environment into the pod, so the custody script's
# \getenv prefix cannot be reused here.) openssl rand -hex output is
# quote-safe, so no escaping is needed.
printf "ALTER ROLE policy_center LOGIN PASSWORD '%s';\n" "$(cat "$PW_FILE")" > "$PW_SQL"
$PG psql -U audit -d policy_center -v ON_ERROR_STOP=1 -f - < "$PW_SQL"

# In-cluster DSN (host `postgres`), written only to a 0600 file.
printf 'postgresql://policy_center:%s@postgres:5432/policy_center' \
  "$(cat "$PW_FILE")" > "$DSN_FILE"

# --- runtime-secrets.env (in-place update, preserves existing keys) ----------

upsert_env_line() {
  upsert_file="$1"
  upsert_key="$2"
  upsert_line="$3"
  touch "$upsert_file"
  if grep -q "^${upsert_key}=" "$upsert_file"; then
    sed -i.bak "s|^${upsert_key}=.*|${upsert_line}|" "$upsert_file"
    rm -f "${upsert_file}.bak"
  else
    printf '%s\n' "$upsert_line" >> "$upsert_file"
  fi
}

BASE_DIR="$SCRIPT_DIR/dev-k8s/base"
SECRET_FILE="$BASE_DIR/policy-center/runtime-secrets.env"
upsert_env_line "$SECRET_FILE" POLICY_CENTER_MACHINE_TOKEN \
  "POLICY_CENTER_MACHINE_TOKEN=${POLICY_CENTER_MACHINE_TOKEN}"
upsert_env_line "$SECRET_FILE" POLICY_CENTER_DB_URL \
  "POLICY_CENTER_DB_URL=$(cat "$DSN_FILE")"

# The raw password key is the idempotent re-run path's read-back source (the
# custody pattern: --from-file=KEY=file entries only — kubectl forbids mixing
# --from-env-file with --from-file); envFrom surfaces it as an inert extra env
# var.
kubectl -n "$NAMESPACE" create secret generic "$SECRET_NAME" \
  --from-file=POLICY_CENTER_MACHINE_TOKEN="$TOKEN_FILE" \
  --from-file=POLICY_CENTER_DB_URL="$DSN_FILE" \
  --from-file=policy-center-db-password="$PW_FILE" \
  --dry-run=client -o yaml | kubectl apply -f -
echo "Synced secret '$SECRET_NAME' in namespace '$NAMESPACE'."

# --- restart the service ------------------------------------------------------

kubectl -n "$NAMESPACE" rollout restart deployment/policy-center

echo ""
echo "policy-center secrets provisioned. Waiting for rollout..."
kubectl -n "$NAMESPACE" rollout status deployment/policy-center --timeout=120s

echo ""
echo "policy-center is configured: machine token + durable approval queue."
echo "Point the consumer (luban-ci-mcp) at http://policy-center:8000 with the"
echo "POLICY_CENTER_MACHINE_TOKEN value as its bearer token. The token is in"
echo "the cluster secret '$SECRET_NAME' (never logged here)."