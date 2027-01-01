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
| `GET /health/live`, `GET /health/ready` | unauthenticated | Liveness; readiness reports the enforced bundle's version/source/sha256 |
| `GET /metrics` | unauthenticated | Always-on Prometheus RED + domain families |

Fail-closed posture: an unauthenticated caller is rejected with **401 before any
evaluation**; an unloadable bundle answers **503**; an unmatched
`(principal, action)` is a **200 `deny`** with empty `matched_rule_ids`. A
consumer denies on any error, so no failure path can produce an allow.

The approval API (`POST /approvals`, `GET /approvals/{id}`,
`POST /approvals/{id}/decision`) lands with SPEC-089 R-2; the decide route
authenticates a **human** identity-broker JWT via JWKS, never the machine token.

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
| `POLICY_CENTER_STORE_BACKEND` | `memory` | `memory` (tests) or `postgres` (OQ-2 durable queue) |
| `POLICY_CENTER_DB_URL` | unset | Required when the backend is `postgres` |
| `POLICY_CENTER_APPROVAL_TTL_SECONDS` | `3600` | Service-side TTL authority (OQ-4); the client sends no TTL |
| `POLICY_CENTER_IDENTITY_ISSUER_URL` | unset | Human identity-broker issuer for the decide route (JWKS discovery) |
| `POLICY_CENTER_IDENTITY_AUDIENCE` | `policy-center` | Expected JWT audience |
| `POLICY_CENTER_HOST` / `POLICY_CENTER_PORT` | `0.0.0.0` / `8000` | Bind address |

## Development

```sh
make -C products/policy-center sync   # frozen lockfile install
make -C products/policy-center test   # product suite
```

The packaged bundle is a `make sync-policy` target — never edit
`src/policy_center/policies/policy-default.yaml` directly; edit
`shared/shared-contracts/policies/policy-default.yaml` and re-sync.