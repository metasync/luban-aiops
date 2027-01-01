#!/bin/sh

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
RECONCILE_OIDC_PORTAL_CLIENT=${RECONCILE_OIDC_PORTAL_CLIENT:-true}
NAMESPACE=${NAMESPACE:-dev-luban-aiops}

"$SCRIPT_DIR/../deploy-overlay.sh" "$SCRIPT_DIR"

# Provision token-delegation secrets (SPEC-008) unless skipped.
# Set SKIP_DELEGATION_SECRETS=true when secrets are injected externally (e.g. CI).
"$SCRIPT_DIR/../sync-delegation-secrets.sh" "$NAMESPACE"

# Provision durable-audit-trail ingest secrets (SPEC-013) unless skipped.
# Set SKIP_AUDIT_SECRETS=true when secrets are injected externally (e.g. CI).
"$SCRIPT_DIR/../sync-audit-secrets.sh" "$NAMESPACE"

# Provision the execution-request signing key (SPEC-037) unless skipped.
# Set SKIP_EXECUTION_SIGNING_SECRET=true when secrets are injected
# externally (e.g. CI). Without a key the platform fails closed on
# approved mutating executions (audited signing_unavailable rejection).
"$SCRIPT_DIR/../sync-execution-signing-secret.sh" "$NAMESPACE"

# Provision the execution handoff token (SPEC-038) unless skipped.
# Set SKIP_EXECUTION_HANDOFF_SECRET=true when secrets are injected
# externally (e.g. CI). Without a token mutating resumes fail closed
# (audited worker_unavailable rejection).
"$SCRIPT_DIR/../sync-execution-handoff-secret.sh" "$NAMESPACE"

# Provision skills query credentials (SPEC-014) unless skipped.
# Set SKIP_SKILLS_SECRETS=true when secrets are injected externally (e.g. CI).
"$SCRIPT_DIR/../sync-skills-secrets.sh" "$NAMESPACE"

# Provision incident intake/query credentials (SPEC-015) unless skipped.
# Set SKIP_INCIDENT_SECRETS=true when secrets are injected externally (e.g. CI).
"$SCRIPT_DIR/../sync-incident-secrets.sh" "$NAMESPACE"

# Provision the browser credential sets (SPEC-049 R-5) unless skipped.
# Set SKIP_BROWSER_CREDENTIALS=true when secrets are injected externally
# (e.g. CI). Without the secret web.fill_credential fails closed at call
# time; read-class browser checks still work.
"$SCRIPT_DIR/../sync-browser-credentials.sh" "$NAMESPACE"

# kubectl rejects a rollout restart triggered within a second of the previous
# one on the same deployment; the browser/ansible/servicenow sync scripts each
# restart tool-gateway back-to-back, so space them out (observed deploy failure
# 2027-01-01 on a fast host).
sleep 2

# Provision the Ansible MCP credentials (SPEC-069 R-6) unless skipped.
# Set SKIP_ANSIBLE_CREDENTIALS=true when secrets are injected externally
# (e.g. CI). One generator / two sinks: the gateway's credential set and the
# mock server's bearer gate. Without it both fail closed (CREDENTIAL_SET_NOT_FOUND
# on the connector, 401 at the mock) rather than running open.
"$SCRIPT_DIR/../sync-ansible-credentials.sh" "$NAMESPACE"

sleep 2  # same sub-second restart guard as above (ansible -> servicenow)

# Provision the ServiceNow credentials (SPEC-067 R-6) unless skipped.
# Set SKIP_SERVICENOW_CREDENTIALS=true when secrets are injected externally
# (e.g. CI). One generator / two sinks: the gateway's oauth2_client_credentials
# set and the mock Table-API responder's client_id/client_secret/access_token.
# Without it both fail closed (CREDENTIAL_SET_NOT_FOUND on the connector, 401 at
# the mock) rather than running open.
"$SCRIPT_DIR/../sync-servicenow-credentials.sh" "$NAMESPACE"

# Provision the sessions database for the agent-platform session store
# (SPEC-016). Idempotent; no secrets involved.
"$SCRIPT_DIR/../sync-sessions-db.sh" "$NAMESPACE"

# Provision the policy-center machine token + durable approval queue
# (SPEC-089 R-5) unless skipped. Set SKIP_POLICY_CENTER_SECRETS=true when
# secrets are injected externally (e.g. CI). Without the token/DSN an enabled
# policy-center fails startup validation (fail-closed); the base overlay
# keeps POLICY_CENTER_ENABLED=false, so an unprovisioned service stays inert.
"$SCRIPT_DIR/../sync-policy-center-secrets.sh" "$NAMESPACE"

# Provision OTel ingest credentials for the OpenObserve backend (SPEC-005
# completion) unless skipped. Requires OO_ROOT_USER_EMAIL/OO_ROOT_USER_PASSWORD
# exported; otherwise it skips and push fails open. SKIP_OTEL_SECRETS=true for CI.
"$SCRIPT_DIR/../sync-otel-secrets.sh" "$NAMESPACE"

if [ "$RECONCILE_OIDC_PORTAL_CLIENT" = "true" ]; then
  # Self-contained realm (groups + test users) before the portal client, so
  # the client's `groups` scope resolves in the new realm.
  "$SCRIPT_DIR/../reconcile-luban-realm.sh"
  "$SCRIPT_DIR/reconcile-portal-oidc-client.sh"
else
  echo "Skipping browser portal Keycloak client reconciliation."
fi
