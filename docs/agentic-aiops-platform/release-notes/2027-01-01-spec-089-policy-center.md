# SPEC-089 — Policy Center: Central Decision & Approval Hub for First-Party MCP Servers

**Release:** v0.71.0 (minor) — delivered 2027-01-01
**Spec:** [SPEC-089](../../specs/SPEC-089-policy-center-service/spec.md)
(approved 2026-12-30, OQ-1..OQ-5 ratified at operator decision; amendments
A-1..A-3 recorded during implementation)

## What shipped

The AIOps-side counterpart to `luban-ci-mcp` stage S5 (M2 policy delegation +
M3 approval path): a **standalone tenth product**, `policy-center` — the
central PDP + approval hub for **first-party MCP servers** (the operator-named
suite roadmap; luban-ci-mcp is the first consumer, not the only one).
Default-off (`POLICY_CENTER_ENABLED=false`); vendor/third-party MCP-ingestion
governance stays in the gateways permanently.

### The decision API (R-1)

`POST /policy/evaluate` serves the existing `policy-decision` v2 contract
unchanged — the client swaps a local evaluation call for a network call with
no contract change. The engine is a deliberate lift of platform-gateway's
full-vocabulary engine (never tool-gateway's variant), drift-pinned by
`LiftGuardTests` and the **three-engine** scenario harness
(`make validate-policy-scenarios`: 169 api / 42 tools / 25 policy_center).
Machine bearer auth is constant-time and rejects **before** evaluation;
deny-by-default, 400 invalid body, 503 degraded bundle — every failure mode
degrades the client to deny, never allow. Amendment **A-2**: the
`evaluate_delegated()` boundary denies any action outside the delegated
vocabulary before evaluation, so the shared bundle's platform-owned allow
rules can never be served here.

### The approval API (R-2)

`POST /approvals` (deduped by `idempotency_key`), `GET /approvals/{id}`, and
`POST /approvals/{id}/decision` — the decide route authenticated by a
**human** identity-broker JWT via JWKS (the machine token is explicitly
rejected there). Self-approval and `decided_by_roles` gating come from the
winning rule; claim-once decide, TTL-as-authority expiry (sweep + lazy
reconciliation, `POLICY_CENTER_APPROVAL_TTL_SECONDS`), truthful
`already_resolved` conflicts. Durable queue in policy-center's **own
Postgres store** (dedicated `policy_center` database/user); a Postgres
failure is fail-closed 503 — never a silent in-memory fallback. Amendment
**A-3**: the optional per-rule TTL override is deferred; TTL is knob-only.

### Contracts, bundle, ops (R-3/R-4/R-5)

Two new versioned schemas (`policy-center-evaluate-request`, `approval`)
diff-verified against the shipped client copies; three **additive**
`luban-ci:*` bundle rules (read allow; mutate/destroy `require_approval`
tier_2, `decided_by_roles: [approver, platform-admin]`) propagated to all
engine copies via `make sync-policy`. Amendment **A-1**: platform-gateway
skips delegated-vocabulary `require_approval` rules at load (logged,
fail-closed) — its evaluation core is byte-identical, test-pinned.
Cluster-network-only ops: dev-k8s base Deployment/Service/Ingress-only
NetworkPolicy (no HTTPRoute), `sync-policy-center-secrets.sh` provisioning
(machine token + DSN in `policy-center-runtime-secrets`; deploy-generated
password reused on re-runs, never committed), the env-only
`policy-center-dev` runtime-profile (sixth non-LLM posture), and a
Secret-guarded rollout wait — an enabled service fails startup validation
until provisioned.

### Governance guards (R-6)

`tests/test_governance_guards.py`: gateway-unchanged sha256 diff pins against
the approved-docs baseline (tool-gateway's engine byte-identical;
platform-gateway gains only the A-1 load-time skip) and coarse-guard proofs
— the enabled route inventory has **no execution surface**, an allow never
elevates the principal, decisions carry outcome fields only, and an approved
approval is a record, not an operation. Kubernetes/Argo RBAC and the
gateways' own enforcement remain the authorization source of truth.

## Verification

- Root `make verify` **exit 0** at the delivery gate: policy-center **120
  passed**, platform-gateway **564**, tool-gateway **1127**, skills-hub
  **296** (incl. the SPEC-066 Docker-Postgres legs), portal **622**, the
  797-case SPEC-063 campaign, three-engine scenarios, version lockstep,
  docs-check.
- Independent pre-release code & doc review of the full implementation range
  (`7ed0cffb..1e13b3e9`): **ship-as-is**, no Critical/Major findings; three
  Minor items remediated before the release (empty-password rotation guard
  in the provisioning script, the R-4 acceptance wording completed per A-1,
  an evidence overclaim corrected) plus a constant-time hardening of the
  decide-route machine-token rejection. Recorded in the spec changelog.

## Boundaries

Non-Goals held: no `luban-ci-mcp` client code, no machine-credential plane,
no Plane-1 MCP-ingestion wiring, no `allow_with_conditions`, no
beyond-`tier_2` governance, no portal approval UX, no notification channels,
no audit-taxonomy change. The S5 **live-acceptance network dependency**
(luban-ci-mcp must share a cluster network with the platform) stays recorded
and open until the operator ratifies the path. Evidence and the full task
record live in the spec's
[tasks.md](../../specs/SPEC-089-policy-center-service/tasks.md).