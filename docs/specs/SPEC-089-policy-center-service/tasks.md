# SPEC-089 Tasks: Policy Center — Central Decision & Approval Hub

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement
IDs.

> **Handoff context.** This is the AIOps-side counterpart to `luban-ci-mcp`
> stage S5 M2/M3, which is **already shipped contract-first** (a
> `policy-center`-backed `PolicyDecisionProvider` + a distinct `Approval` handle
> mediated by an `ApprovalProvider`). The client copies of
> `policy-center-evaluate-request.schema.json`, `approval.schema.json`, and
> `policy-decision.schema.json` pin the exact field shapes below.
>
> **Positioning (approved 2026-12-30).** `policy-center` is a **standalone
> service** (the tenth product) — the central PDP + approval hub for
> **first-party MCP servers** (operator-named suite roadmap; luban-ci-mcp is
> the first consumer). Vendor/third-party MCP-ingestion governance stays in the
> gateways permanently. OQ-1…OQ-5 resolved; target **v0.71.0**;
> `POLICY_CENTER_ENABLED` default-off. Implementation authorized to begin;
> commit/push, bump, release, and deployment remain separate gates.
>
> **Implementation amendments** (spec.md `Implementation amendments`): **A-1**
> platform-gateway's engine hard-failed at load on unbridged `require_approval`
> actions, so it gained a fail-closed delegated-vocabulary skip; the bundle
> `version:` field is the *format* version pinned to 1 and does not move.
> **A-2** the shared bundle's platform `allow` rules load on the lifted engine,
> so policy-center enforces a delegated-vocabulary boundary
> (`evaluate_delegated`) — it never authorizes gateway-owned vocabulary.
> **A-3** OQ-4's optional per-rule TTL override is deferred (it would modify
> the diff-guarded lifted core); the TTL is knob-only.

## R-3: Versioned contracts

- [x] Draft `shared/shared-contracts/schemas/policy-center-evaluate-request.schema.json` (draft 2020-12, `additionalProperties: false`) — drafted 2026-12-26; structural parity with the client copy diff-verified 2026-12-29 (properties/required/enums identical; description/title/`$id` differences only); `agent_role` description fixed 2026-12-29 to the as-given agent-identifier semantics (F-4)
- [x] Draft `shared/shared-contracts/schemas/approval.schema.json` — drafted 2026-12-26; structural parity with the client copy diff-verified 2026-12-29
- [x] Reuse `policy-decision.schema.json` v2 unchanged (verified: title "Policy Decision (v2)", SPEC-030 vocabulary); both new schemas listed in the shared-contracts inventory (`shared/shared-contracts/README.md`, 36-schema count)
- [x] Coordinate the description-only `agent_role` fix in the `luban-ci-mcp` schema copy — closed 2027-01-01: the owner mirrored the description verbatim; cross-repo diff verified byte-identical (`DESC_IDENTICAL`)
- [x] Contract tests: both new schemas validate (draft 2020-12) and round-trip the client's request/response shapes; approval responses carry no field beyond the schema (client `extra="forbid"` pin) (`products/policy-center/tests/`) — completed 2027-01-01: the evaluate half landed with Stage 2 (`test_routes.py` validates live responses against `policy-decision.schema.json`, pins the approval mirror, rejects extra/missing/unknown-enum fields with 400); the approval half with Stage 3 (`test_approvals_routes.py` validates live create/lookup/decide responses against `approval.schema.json` — `additionalProperties: false` enforces the no-extra-fields pin — and rejects extra/missing/unknown-enum create and decision bodies with 400)

## R-4: Canonical bundle rules for `luban-ci:*`

- [x] Add minimal additive rules to `policies/policy-default.yaml` (OQ-3 ratified): `luban-ci:read` → allow, `roles_any: ["platform-admin", "approver", "operator", "developer"]`; `luban-ci:mutate` → require_approval tier_2; `luban-ci:destroy` → require_approval tier_2; both `decided_by_roles: ["approver", "platform-admin"]`, full `approval` blocks (`require-approval-tools-mutate` pattern); no existing rule modified; `make sync-policy` propagates — landed 2027-01-01 (commit `6e3bbdd0`). Bundle format `version: 1` unchanged (A-1: that field is the format version asserted by `validate_policy.py`, not a content revision)
- [x] `validate-policy` passes; `policy-scenarios.yaml` + `validate-policy-scenarios` gain `luban-ci:*` scenarios (allow / require_approval / tier_2-distinct-approver / unknown-verb deny-by-default); the tool-gateway require_approval-skip contract re-pinned unchanged — 2027-01-01: `validate-policy` OK (28 rules); new `policy_center` section (25 scenarios, 12 delegated pairs covered) incl. the cross-vocabulary deny floor; tool-gateway suite 1127 green

## Product registration + R-1: Decision API

- [x] Tenth-product skeleton per the house template: `Makefile` (`IMAGE_NAME := policy-center`, mk fragments), `Dockerfile` (base-uv, non-root, frozen sync, port 8000), `pyproject.toml` + `uv.lock` + `.python-version`, `src/policy_center/metadata.py` lockstep, frozen-dataclass settings (`core/config.py`, env-only, startup validation); root `Makefile` `PYTHON_PRODUCTS`/`IMAGE_PRODUCTS` registration; `.images.env` participation; `make validate-version` green with the grown surface set — 2027-01-01: lockstep 0.70.0 OK; build/kind-load lists and `POLICY_TARGETS` gained the product; `core/telemetry.py` + `core/observability.py` copied byte-identical (diff-verified)
- [x] Lift the full-vocabulary engine from `products/platform-gateway/src/platform_gateway/services/policy_engine.py` into `products/policy-center/src/policy_center/services/policy_engine.py` (never the tool-gateway variant — it skips require_approval rules); the copy identical modulo package/settings renames from `OUTCOME_ALLOW` down (test-enforced lift guard); tool-gateway's engine unchanged, platform-gateway's gains only the A-1 load-time skip with its `evaluate()` core unchanged
- [x] `POST /policy/evaluate`: validate against `policy-center-evaluate-request`, evaluate the canonical bundle (house path-config convention), return `policy-decision` v2 with the winning `require_approval` rule's `approval` block mirrored; 400 unparseable / 401 unauthenticated (before any evaluation) / 503 degraded bundle — all fail-closed for the client — 2027-01-01, incl. the A-2 delegated-vocabulary boundary and knob-off route unavailability (404)
- [x] Tests: unmatched action → `deny` (empty `matched_rule_ids`); mixed match → strongest outcome; `require_approval` carries `approval_tier`/`approval` (mirror pinned — the client parses only `decision`/`matched_rule_ids[0]`/`reason`); namespaced `luban-ci:*` actions evaluate with no service-side *tool* table (the vocabulary is the A-2 boundary, not a tool allow-list); unknown action denies — 42 tests green

## R-2: Approval API — create, look up, decide

- [x] Approval store behind an interface: Postgres backend (dedicated `policy_center` database/user on the dev-k8s Postgres, additive SQL migration under `shared/shared-contracts`, `deploy.sh` provisioning) + in-memory backend for tests; create-dedupe on the `idempotency_key` unique constraint (race included) (`products/policy-center/src/policy_center/services/approvals.py`) — *store + migration done 2027-01-01: `ApprovalStore` protocol, `InMemoryApprovalStore` (lock-atomic claim guards) + `PostgresApprovalStore` (injectable connect factory, `INSERT … ON CONFLICT (idempotency_key) DO NOTHING` + read-back, driver failures → `ApprovalStoreUnavailable` 503 — fail-closed, never a memory fallback); canonical `sql/policy-center-approvals-v1.sql` + byte-identical packaged copy (parity test); R-5 provisioning done 2027-01-01: `sync-policy-center-secrets.sh` in `deploy.sh`'s chain creates the dedicated database/user idempotently (initdb SQL for fresh clusters), deploy-generated role password reused on re-runs, DSN delivered via the `policy-center-runtime-secrets` Secret*
- [x] Lifecycle reuse of the SPEC-087-hardened patterns: TTL-as-authority expiry (past-`expires_at` pending → `expired`, sweep + lazy reconciliation), claim-once decide (`WHERE status = 'pending'` conditional update), truthful structured conflict on a settled record (never a false `expired` over an `approved`); TTL knob default 3600 s + optional per-rule bundle override (OQ-4) — 2027-01-01: decide claim additionally TTL-guarded (`AND expires_at > now()`); expiry uses the same claim-once guard inverted; `already_resolved` 409 carries the truthful status/approver/decided_at; racing approve/sweep and lost-claim tests pin one-outcome semantics; the optional per-rule override is deferred (amendment **A-3** — it would modify the diff-guarded lifted core), TTL knob-only
- [x] `POST /approvals` (machine token): create-or-return a `pending` handle, stable `approval_id`, `expires_at`; `GET /approvals/{approval_id}` (machine token): current handle or 404 (never a fabricated pending) — 2027-01-01: both routes live, 401 proven to precede store access by a guarded test; a repeat create after expiry returns the same id as `expired`, never a new pending
- [x] `POST /approvals/{approval_id}/decision` (human identity-broker JWT via JWKS — the machine token is not accepted): record `approved`/`denied` with `approver` + `decided_at`, claim-once, self-approval rejected unless the winning rule's `approval.allow_self_approval`/tier default permits it, gated by `decided_by_roles` (SPEC-030 `tier_1`/`tier_2`) — 2027-01-01: `services/identity_auth.py` (the platform-gateway `token_verifier` pattern: RS256 + issuer/audience + interactive-human provenance); the machine token is explicitly rejected on decide (401 before store access, test-pinned); unconfigured JWKS/issuer fails closed; gates run before the claim so a forbidden decider never consumes it; unresolvable `policy_matched_rule` → 403 `approval_rule_unavailable`; `on_behalf_of` counts as self
- [x] Tests: create + dedupe returns the same id; unknown → not-found; decide grants/denies; settled/unknown cannot be decided; expiry reported; self-approval gating; responses carry no field beyond `approval.schema.json` — 2027-01-01: 71 new tests (store semantics, Postgres SQL shape via fake driver, migration parity + additive-only pin, route contracts validated live against the schema, auth split, lifecycle races, tier overrides incl. the `tier_2 + allow_self_approval: true` load rejection); policy-center suite 113 green

## R-5: Caller authentication and reachability

- [x] Machine bearer token: `deploy.sh` provisions the Secret (house secret model); constant-time validation on the machine-authenticated routes; missing/malformed/mismatched → 401 before evaluation or store access; calls and rejections audit-logged with the caller identity — *service half done 2027-01-01 (`services/machine_auth.py`: `hmac.compare_digest`, fail-closed on an unconfigured token, 401 proven to precede evaluation **and store access** by guarded tests, structured rejection log + `policy_center_auth_rejected_total`); Stage 3 added the decide audience split (`services/identity_auth.py` human JWT via JWKS; the machine token explicitly rejected on decide, unconfigured identity plane fails closed); ops half done 2027-01-01: `sync-policy-center-secrets.sh` provisions `policy-center-runtime-secrets` (token generated or reused from the existing Secret on re-runs, `SKIP_POLICY_CENTER_SECRETS=true` for CI), wired into `deploy.sh`; `deploy-overlay.sh` carries the coordinated `POLICY_CENTER_IMAGE` and a Secret-guarded rollout wait (an enabled service fails startup validation until provisioned — fail-closed)*
- [x] Cluster-network-only: no public ingress/HTTPRoute; dev-k8s base overlay gains the Deployment/Service/runtime-config.env (`POLICY_CENTER_ENABLED=false` default) + NetworkPolicy admission; a dev runtime-profile enables the knob (`make overlays` green) — 2027-01-01: `base/policy-center/` (Deployment mounts the shared `platform-policy` bundle; Ingress-only NetworkPolicy admits namespace-local callers, egress unrestricted per repo convention; kindnet does not enforce — declarative boundary); the env-only `policy-center-dev` profile (the `secrets-dev` precedent) sets `ENABLED=true` + `STORE_BACKEND=postgres`, wired permanently into dev-k8s and preserved by `select-runtime-profile.sh`; `make overlays` green — dev-k8s renders the knob `true`, the base-layering delegated-dev overlay stays `false`
- [x] Record the S5 live-acceptance dependency: `luban-ci-mcp` (orbstack cluster) must share a cluster network with the platform (dev-k8s kind) — co-deployment or an operator-ratified path — before the client's live acceptance can run (spec R-5; no code here) — *recorded in spec R-5; now the **only** remaining joint gate (the roles-claim seam closed client-side 2027-01-01). The recording task is complete; the dependency itself stays open until the operator ratifies the network path*
- [x] Configuration guides: rows for `POLICY_CENTER_ENABLED`, the TTL knob, the token Secret, and the database DSN (`docs/guides/configuration-reference.md`) — *the product README carries the full knob table; 2027-01-01 the shared guide gained the activation-matrix row, the `### policy-center` per-service table (all knobs incl. TTL + DSN), the `policy-center-runtime-secrets` Secret contract, and the sixth non-LLM posture in Runtime Profiles; the product README gained the Deployment (dev-k8s) section*

## R-6: Governance posture, engine strategy, and compatibility

- [x] Three-engine scenario harness: `validate-policy-scenarios` evaluates the shared suite against tool-gateway, platform-gateway, and policy-center engines (the drift guard for the deliberate engine copy) — 2027-01-01: `--engine policy_center` added, evaluating through `evaluate_delegated` (the same entry point the route uses); root target runs all three; OK 169 api / 42 tools / 25 policy_center
- [ ] Scenario proofs: deny-by-default for an unknown/unmatched action; no `allow` for an unauthenticated/malformed request; a policy `allow` remains subject to downstream RBAC (coarse guard); knob-off degrades the client to deny — *engine/route proofs done (42 tests incl. 401-before-evaluation, 400 invalid body, 503 degraded, knob-off 404); the downstream-RBAC coarse-guard proof remains*
- [ ] Diff guards: tool-gateway's `policy_engine.py` unchanged by this spec; platform-gateway's gains only the A-1 skip (evaluation core unchanged); the policy-center copy identical to platform-gateway's modulo package/settings renames (**test-enforced** in `tests/test_policy_engine.py::LiftGuardTests`); bundle diff additive-only (`luban-ci:*` rules); no audit-taxonomy or portal change; scope boundary documented (first-party delegators only; vendor ingestion stays in the gateways) — *lift guard + additive bundle + README boundary done; the gateway-unchanged diff guards remain*

## Delivery Gate

- [ ] all acceptance criteria in `spec.md` verified (incl. root `make verify` green)
- [ ] living state docs updated (see spec `Impact`) — `products/policy-center/README.md` (stub → service, **done 2027-01-01**), `shared/shared-contracts/README.md` stub claim, configuration guides
- [ ] `CHANGELOG.md` entry added referencing the spec ID
- [ ] spec index in `docs/specs/README.md` updated
- [ ] spec status set to `delivered`