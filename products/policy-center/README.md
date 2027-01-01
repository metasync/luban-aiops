# policy-center

Central policy decision and approval hub for **first-party MCP servers**
(SPEC-089). A consumer that has no authorization layer of its own — today
`luban-ci-mcp` — delegates its decision here over HTTP and receives the same
`policy-decision` v2 object the platform gateways build in-process.

Scope boundary: vendor/third-party MCP-ingestion governance stays in the
gateways permanently. This service serves the first-party product suite.

## Surface

| Route | Audience | Purpose |
| --- | --- | --- |
| `POST /policy/evaluate` | machine bearer token | Evaluate a namespaced action (`luban-ci:read` / `:mutate` / `:destroy`) against the canonical bundle |
| `POST /approvals` | machine bearer token | Create-or-return a pending approval handle, deduped on `idempotency_key` |
| `GET /approvals/{approval_id}` | machine bearer token | Current handle or 404; a past-TTL pending reports `expired` |
| `POST /approvals/{approval_id}/decision` | **human** identity-broker JWT (JWKS) | Claim-once approve/deny; the machine token is never accepted |
| `GET /health/live`, `GET /health/ready` | unauthenticated | Liveness; readiness reports the enforced bundle's version/source/sha256 |
| `GET /metrics` | unauthenticated | Always-on Prometheus RED + domain families |

Fail-closed posture: an unauthenticated caller is rejected with **401 before any
evaluation or store access**; an unloadable bundle or unavailable store answers
**503**; an unmatched `(principal, action)` is a **200 `deny`** with empty
`matched_rule_ids`. A consumer denies on any error, so no failure path can
produce an allow.

Approval lifecycle (SPEC-089 R-2, the SPEC-087-hardened patterns): create-dedupe
on the `idempotency_key` unique constraint (race included); claim-once decide
guarded on `status = 'pending'` and the TTL; TTL-as-authority expiry (sweep +
lazy reconciliation); a settled record answers the truthful structured
`already_resolved` 409 — never a false `expired` over an `approved`. Decide is
gated by the winning rule's `decided_by_roles` and self-approval semantics
(SPEC-030 tiers); an unresolvable rule fails closed. Responses carry exactly the
`approval.schema.json` field set (the client's `extra="forbid"` pin). The
approval resource is distinct from an operation — nothing is executed here.

## Engine

`services/policy_engine.py` is lifted from platform-gateway's full-vocabulary
engine under the ratified copy-with-parity decision. Everything from
`OUTCOME_ALLOW` down is that module's text verbatim modulo package/settings
renames; the vocabulary block is the deliberate per-product difference.
Behavioral drift across all three engines is pinned by the shared scenario
harness (`shared/shared-contracts/policies/policy-scenarios.yaml`,
`policy_center` section).

## Configuration

| Knob | Default | Meaning |
| --- | --- | --- |
| `POLICY_CENTER_ENABLED` | `false` | Off ⇒ decision/approval routes are not registered (consumers deny) |
| `POLICY_CENTER_POLICY_PATH` | unset | Configured bundle path; unset ⇒ packaged default; invalid ⇒ 503, never a silent fallback |
| `POLICY_CENTER_MACHINE_TOKEN` | unset | Static machine bearer token (Secret). Required when enabled |
| `POLICY_CENTER_STORE_BACKEND` | `memory` | `memory` (tests) or `postgres` (OQ-2 durable queue). Postgres failure is fail-closed (503) — never a silent memory fallback |
| `POLICY_CENTER_DB_URL` | unset | Required when the backend is `postgres` |
| `POLICY_CENTER_APPROVAL_TTL_SECONDS` | `3600` | Service-side TTL authority (OQ-4); the client sends no TTL |
| `POLICY_CENTER_IDENTITY_ISSUER_URL` | unset | Human identity-broker issuer for the decide route; unset ⇒ decide fails closed (401) |
| `POLICY_CENTER_IDENTITY_AUDIENCE` | `policy-center` | Expected JWT audience |
| `POLICY_CENTER_IDENTITY_JWKS_URL` | unset | JWKS endpoint for local JWT verification; unset ⇒ decide fails closed (401) |
| `POLICY_CENTER_IDENTITY_JWKS_CACHE_SECONDS` | `300` | JWKS key-cache lifetime |
| `POLICY_CENTER_HOST` / `POLICY_CENTER_PORT` | `0.0.0.0` / `8000` | Bind address |

## Deployment (dev-k8s)

The dev-k8s base overlay ships the Deployment/Service plus an Ingress-only
NetworkPolicy admitting namespace-local callers — **cluster-network-only, no
HTTPRoute/Ingress**. `POLICY_CENTER_ENABLED=false` in the base
(`runtime-config.env`); the env-only `policy-center-dev` runtime-profile
flips it on for dev-k8s together with `POLICY_CENTER_STORE_BACKEND=postgres`.
The pod mounts the shared `platform-policy` ConfigMap, so a bundle rollout
(SPEC-048) reaches this engine exactly like the gateways.

`shared/platform-ops/gitops/sync-policy-center-secrets.sh` (wired into
`deploy.sh`) provisions the `policy-center-runtime-secrets` Secret — the
machine token and the approval-queue DSN on a dedicated `policy_center`
database/user whose password is generated at deploy time (custody pattern,
reused on re-runs, never committed). Until it runs, an enabled service fails
startup validation — fail-closed, never an unauthenticated decision. The
decide audience needs no secret: human identity-broker JWTs are verified via
JWKS (dev accepts the broker's single `platform-gateway` audience; the code
default stays `policy-center`).

## Development

```sh
make -C products/policy-center sync   # frozen lockfile install
make -C products/policy-center test   # product suite
```

The packaged bundle is a `make sync-policy` target — never edit
`src/policy_center/policies/policy-default.yaml` directly; edit
`shared/shared-contracts/policies/policy-default.yaml` and re-sync.