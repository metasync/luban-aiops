# SPEC-089 Plan: Policy Center — Central Decision & Approval Hub

Binding plan for the [approved spec](spec.md). This is the AIOps-side
counterpart to the `luban-ci-mcp` S5 client, which is already shipped
contract-first; the plan therefore starts from the **exact contracts and
behaviors the client speaks** (verified against `policies.py` / `approvals.py`
/ `contracts.py` and the client's schema copies) and builds the standalone
`policy-center` service behind them — the central PDP + approval hub for
first-party MCP servers (operator-named roadmap; luban-ci-mcp is the first
consumer).

## Approach

Six pieces, each reusing a delivered seam or house pattern:

1. **R-3 contracts** — the two versioned schemas (drafted; structural parity
   with the client copies verified by diff) plus the `agent_role`
   description-only semantics fix; `policy-decision` v2 reused unchanged.
2. **R-4 bundle rules** — minimal additive `luban-ci:*` rules (ratified role
   vocabulary) + `validate-policy-scenarios` coverage.
3. **Product registration + R-1 engine lift** — the tenth product skeleton per
   the house template; the decision endpoint evaluates via a lift of
   **platform-gateway's full-vocabulary engine**, pinned by the three-engine
   scenario harness.
4. **R-2 approval queue** — policy-center's own Postgres store reusing the
   SPEC-087-hardened lifecycle patterns; create/look-up/decide routes.
5. **R-5 auth + reachability** — deploy.sh Secret provisioning, NetworkPolicy,
   fail-closed machine-token middleware; human-JWT validation on decide;
   cluster-network-only.
6. **R-6 gates** — governance-posture scenario proofs, diff guards (gateway
   engines unchanged; bundle change additive-only), living docs, delivery.

No change to either gateway's policy engine, the audit taxonomy, or the portal.

## Client facts this plan is pinned to (verified in `luban-ci-mcp`)

- **Endpoint knobs are asymmetric:** the evaluate endpoint is configured as a
  **full URL** (POSTed verbatim); the approvals endpoint is a **base URL**
  (`{base}/approvals`, `{base}/approvals/{id}`). Paths are therefore free; this
  plan serves `POST /policy/evaluate` and `/approvals[…]` (OQ-1 ratified).
- **Decision parsing:** the client consumes only `decision`,
  `matched_rule_ids[0]`, `reason`; unknown outcomes or malformed bodies raise →
  fail-closed deny (with the optional audited `local-config` degrade).
- **Approval validation:** the client's pydantic `Approval` model is
  `extra="forbid"` and field-for-field identical to `approval.schema.json` —
  responses must carry no extra fields (no `_links`, no `approval_tier`).
  `created_at` is required; `expires_at` is optional client-side but always
  served (R-2).
- **`agent_role`** is populated with `identity.agent.agent_id` (e.g.
  `agent:<name>`), not a SPEC-073 role name — hence the R-3 description fix.
- **Auth:** both providers attach `Authorization: Bearer <token>` when a token
  is configured; timeouts are 5 s; any HTTP error (including 404 on look-up)
  raises → the runtime denies the held call. *Client-owner review 2026-12-30
  confirmed a gap against this pin:* `PolicyCenterApprovalProvider` raises raw
  transport/validation errors while the runtime catches only `ApprovalError`,
  so an approval-path failure currently escapes as an unhandled exception
  instead of a clean audited denial (the decision path wraps everything).
  *Closed 2027-01-01:* the owner shipped the fix — both `request()` and
  `get()` normalize `URLError`/`OSError`/`JSONDecodeError`/pydantic
  `ValidationError` to `ApprovalError` (verified in the client working tree;
  unit tests on both paths + a runtime-level hold-submits-nothing test; 49
  tests green). No server contract change.
- **Roles claim seam — closed 2027-01-01:** the client read roles from the
  `luban_roles` access-token claim while the platform identity-broker emits
  `roles`. The owner took the additive route: identity resolution now reads
  `luban_roles` **falling back to `roles`** (verified in the client working
  tree), so the R-4 vocabulary
  (`platform-admin`/`approver`/`operator`/`developer`) reaches the decision
  request without an IdP rename. The only remaining joint live-acceptance
  gate is the shared cluster network (R-5).
- **Action mapping:** `_ACTION_BY_RISK_TIER` = read_only→`luban-ci:read`,
  mutating_*→`luban-ci:mutate`, destructive→`luban-ci:destroy`, unknown
  tier→`luban-ci:destroy` (fail-safe default).

## Design Per Requirement

### R-1: Decision API — `POST /policy/evaluate`

- affected files: `products/policy-center/src/policy_center/services/policy_engine.py`
  (lifted from `products/platform-gateway/src/platform_gateway/services/policy_engine.py`),
  `products/policy-center/src/policy_center/api/` (routes), bundle loading per
  the house path-config convention, tests; the product skeleton (below)
- chosen approach:
  - **Product skeleton (house template):** `Makefile` (`IMAGE_NAME :=
    policy-center`, includes `mk/image.mk` + `mk/python.mk`), `Dockerfile`
    (`FROM luban-aiops/base-uv:al2023`, non-root, `uv sync --frozen --no-dev`,
    port 8000), `pyproject.toml` + `uv.lock` + `.python-version`,
    `src/policy_center/metadata.py` (`SERVICE_VERSION` lockstep), frozen
    dataclass settings (`core/config.py`, env-only, `from_env()` +
    `get_settings()`, startup validation), root `Makefile`
    `PYTHON_PRODUCTS`/`IMAGE_PRODUCTS` registration, `.images.env` entry.
  - **Engine lift:** copy platform-gateway's full-vocabulary engine
    (`deny > require_approval > allow`, priority within outcome, disabled
    rules ignored, `agent_roles_any`, approval-block mirroring) — **not**
    tool-gateway's variant (it skips `require_approval` rules at load). No
    cross-product runtime imports exist in this repo (per-product packaging;
    each image ships only its own package), so the copy is deliberate per the
    ratified copy-with-parity decision (shared-sdk spike); the copy is
    identical to platform-gateway's engine modulo package/settings renames
    (the `token_verifier` parity pattern) from `OUTCOME_ALLOW` down, with a
    product-authored vocabulary block and the A-2 `evaluate_delegated()`
    boundary in front of it; drift is guarded by the
    three-engine scenario harness (R-6), the existing two-engine pattern
    extended. Note: the two gateway engines deliberately diverge and are
    excluded from `test_module_parity.py` — the guard here is behavioral
    (scenarios), not byte-parity between gateways. Shared-library extraction
    stays deferred (third engine copy; under the five-copy revisit trigger).
  - The route validates the body against
    `policy-center-evaluate-request.schema.json`, evaluates the canonical
    bundle (same path-config + restart-to-reload convention as the gateways),
    and returns the `policy-decision` v2 object the engine builds.
  - Unparseable body → 400 with no evaluation; unauthenticated caller → 401
    before any evaluation (R-5); degraded/unloadable bundle → 503 (the client
    denies on any error — never an allow).
  - Structured log events (`policy_center_decision_served` with caller,
    action, outcome); no new audit event type.
- alternatives considered: hosting the endpoints on platform-gateway +
  agent-platform (the 2026-12-29 interim decision — superseded 2026-12-30 by
  the operator-named first-party-server roadmap: a stable standalone hub
  avoids a later migration across N delegators and owns its rollout lifecycle);
  lifting tool-gateway's engine (rejected — cannot produce `require_approval`);
  a fixed action allow-list (rejected — namespaced per-consumer vocabulary,
  deny-by-default already fails closed); a cached decision store (deferred —
  no requirement yet).

### R-2: Approval API — create, look up, decide

- affected files: `products/policy-center/src/policy_center/services/approvals.py`
  (store interface + Postgres + in-memory backends), routes, additive SQL
  migration under `shared/shared-contracts` (house migration pattern),
  `deploy.sh` database/user provisioning (dedicated `policy_center` database
  on the existing dev-k8s Postgres), tests
- chosen approach:
  - **Store:** a `policy_center_approvals` table: `approval_id` (stable),
    `idempotency_key` (**unique constraint** — create-dedupe for free, race
    included), `status`, `tool`, `target` JSONB, `requested_by`,
    `on_behalf_of`, `reason`, `approver`, `policy_matched_rule`, `created_at`,
    `expires_at`, `decided_at` — the claim itself is the conditional update
    on `status` (no separate claim columns; `approver`/`decided_at` record the
    winning claim). In-memory backend behind the same interface for tests.
  - **Create** `POST /approvals` (machine token): insert-or-return on the
    unique constraint; `status: pending`; `expires_at = created_at + TTL`
    (OQ-4: knob default 3600 s; the optional per-rule bundle override is
    deferred — amendment A-3, it would modify the diff-guarded lifted core).
  - **Look up** `GET /approvals/{approval_id}` (machine token): current handle
    or 404 (never a fabricated pending); a past-`expires_at` pending handle is
    reported `expired` — the SPEC-087 TTL-sweep + lazy-reconciliation patterns
    transfer to this store.
  - **Decide** `POST /approvals/{approval_id}/decision` (**human
    identity-broker JWT via JWKS**, not the machine token): records
    `approved`/`denied` with the `approver` principal + `decided_at`;
    claim-once via conditional update (`WHERE status = 'pending'`); a settled
    record answers the truthful structured conflict (SPEC-087's
    `already_resolved` precedent — never a false `expired` over an
    `approved`); self-approval rejected unless the winning rule's
    `approval.allow_self_approval`/tier default permits it, gated by
    `decided_by_roles` (SPEC-030 `tier_1`/`tier_2` semantics reused).
  - Responses serialize exactly the `approval.schema.json` field set
    (`extra="forbid"` client pin).
  - The approval resource is **distinct from an execution/operation**; nothing
    is executed by this service — the client's Article-IV `Operation`
    lifecycle is untouched.
- alternatives considered: reusing agent-platform's `confirmation_records`
  (rejected — session-scoped and kernel-park-shaped; luban-ci-mcp approvals
  have no platform session); folding approval into the decision response
  (rejected — the client keeps a distinct `Approval` handle by design); a
  blocking decision endpoint (rejected — approval is asynchronous by nature).

### R-3: Versioned contracts

- affected files: `shared/shared-contracts/schemas/policy-center-evaluate-request.schema.json`,
  `shared/shared-contracts/schemas/approval.schema.json`,
  `shared/shared-contracts/README.md`
- chosen approach: the two drafted schemas (draft 2020-12,
  `additionalProperties: false`) are the contract; structural parity with the
  client copies is a diff-verified fact (properties/required/enums identical;
  only descriptions/titles/`$id` differ by design). The `agent_role`
  description documents the as-given agent-identifier semantics (F-4); the
  matching description-only edit in the `luban-ci-mcp` copy is a coordinated
  follow-up owned by that repo. `policy-decision.schema.json` v2 untouched.
- alternatives considered: extending `policy-decision` (rejected — the request
  and the approval resource are distinct contracts, exactly as the client
  modeled them).

### R-4: Canonical bundle rules for `luban-ci:*`

- affected files: `shared/shared-contracts/policies/policy-default.yaml`
  (additive rules within format `version: 1` — that field is the format
  version pinned by `validate_policy.py`, amendment A-1), `policy-scenarios.yaml`,
  `make sync-policy` propagation, scenario-harness additions
- chosen approach (OQ-3 ratified): three minimal rules — `luban-ci:read` →
  `allow`, `roles_any: ["platform-admin", "approver", "operator", "developer"]`;
  `luban-ci:mutate` → `require_approval` `tier_2`; `luban-ci:destroy` →
  `require_approval` `tier_2`; both with `decided_by_roles: ["approver",
  "platform-admin"]` and full `approval` blocks (the
  `require-approval-tools-mutate` authoring pattern). The policy-center engine loads and mirrors them;
  platform-gateway skips them at load as delegated vocabulary (amendment
  A-1 — its engine hard-fails on unbridged require_approval actions, so
  without the skip the ratified rules break its bundle load) and never
  evaluates `luban-ci:*`; tool-gateway skips every `require_approval` rule
  per its existing documented contract (logged) and never evaluates
  `luban-ci:*` — no evaluation-semantics change on either gateway.
- alternatives considered: shipping deny-all and leaving rule authoring to ops
  (rejected — the client's S5 live acceptance is gated on this service);
  `destroy` as explicit `deny` (operator chose require_approval tier_2 at F-2;
  a future deny rule can still override via precedence).

### R-5: Caller authentication and network reachability

- affected files: `products/policy-center/src/policy_center/` (token middleware
  + JWKS validation + config knobs), `shared/platform-ops/gitops/dev-k8s/deploy.sh`
  (Secret + database provisioning), dev-k8s base overlay
  (Deployment/Service/runtime-config.env/NetworkPolicy), a dev runtime-profile
  enabling the knob, docs/guides configuration rows
- chosen approach: a static machine bearer token generated/provisioned by
  `deploy.sh` into a Secret (house secret model); the middleware compares it in
  constant time on the machine-authenticated routes (`evaluate`, approvals
  create/look-up) and rejects missing/malformed/mismatched tokens with 401
  **before** any evaluation or store access. The decide route validates the
  human identity-broker JWT via JWKS (the `identity-token` contract) and never
  accepts the machine token. No public ingress/HTTPRoute; in-cluster Service
  only; NetworkPolicy admits the caller namespace where the overlay supports
  it. `POLICY_CENTER_ENABLED` defaults off in the base overlay (OQ-5); a dev
  profile enables it. The cross-cluster fact (luban-ci-mcp in orbstack vs
  platform in dev-k8s kind) is recorded in the spec as a dependency of S5 live
  acceptance, not solved here.
- alternatives considered: network-trust-only with no token (rejected — any
  pod in the cluster could request decisions/approvals); building the
  identity-broker machine-credential plane now (deferred by operator decision;
  the `Authorization: Bearer` wire shape means swapping the validation source
  later is a server-only change).

### R-6: Governance posture, engine strategy, and compatibility

- affected files: `validate-policy-scenarios` harness (three engines), diff
  guards, scenario proofs, living docs
- chosen approach: extend the existing two-engine scenario harness to evaluate
  the shared suite against **three engines** (tool-gateway, platform-gateway,
  policy-center) — the drift guard for the deliberate engine copy. Scenario
  proofs: deny-by-default on unknown/unmatched actions; no `allow` for an
  unauthenticated or malformed request; a policy `allow` remains subject to
  downstream RBAC (coarse guard); knob-off → endpoints unavailable → client
  denies. Diff guards: tool-gateway's `policy_engine.py` **unchanged by this
  spec**; platform-gateway's gains only the A-1 load-time skip (its
  `evaluate()` core unchanged); the two deliberately diverge — tool-gateway
  skips `require_approval` — and are excluded from the byte-parity suite;
  the policy-center copy identical to platform-gateway's modulo
  package/settings renames from `OUTCOME_ALLOW` down (test-enforced), with
  the A-2 boundary product-authored; bundle
  diff additive-only; no audit-taxonomy or portal file touched. Scope boundary
  pinned in docs: policy-center serves first-party delegators only; vendor
  ingestion governance stays in the gateways permanently.

## Sequencing And Dependencies

1. R-3 contracts (schemas drafted; finalize) + R-4 bundle rules + scenarios —
   depend on nothing (the client copies pin the shape; OQ-3 ratified).
2. Product skeleton + registration + R-1 engine lift + decision endpoint —
   depends on stage 1.
3. R-2 approval store + migration + routes — depends on stage 2 (the service
   exists); independent of the decision endpoint's internals.
4. R-5 ops surfaces (Secret, database provisioning, NetworkPolicy, knobs, dev
   profile) — depends on stages 2–3.
5. R-6 gates + living docs + delivery — depends on stages 1–4.

## Test Strategy

- unit tests: `products/policy-center/tests/` — decision precedence /
  deny-by-default / mirrored approval block / 400-401-503 fail-closed paths /
  token middleware / JWKS decide auth; store create + dedupe (unique-constraint
  race included), look-up, 404, TTL-expiry sweep, decide claim-once,
  settled-record conflict, self-approval gating.
- contract tests: every served request/response validates against the two new
  schemas and the unchanged `policy-decision`; approval responses contain no
  field beyond `approval.schema.json` (the client's `extra="forbid"` pin); the
  `luban-ci:read|mutate|destroy` actions evaluate to the R-4 outcomes.
- scenario validation: `validate-policy-scenarios` runs the shared suite
  against three engines; the `luban-ci:*` expectations and the tool-gateway
  require_approval-skip behavior are pinned.
- integration: API tests against the in-memory store backend (mocked I/O); no
  cluster, no paid call. Live acceptance belongs to `luban-ci-mcp` S5 and needs
  the R-5 recorded dependency resolved first.

## Rollout And Migration

- deployment/configuration: one new Deployment/Service (tenth product) in the
  dev-k8s base overlay with `POLICY_CENTER_ENABLED=false`; a dev
  runtime-profile enables it; one new Secret (machine token), one new
  database/user + additive migration; NetworkPolicy admission; coordinated
  `IMAGE_TAG`/`.images.env` participation; version-lockstep surfaces grow with
  the new `pyproject.toml` (the validator globs it automatically).
- backward compatibility: both gateway engines untouched (diff-guarded);
  existing platform behavior byte-identical; the schemas and bundle rules are
  additive to the policy family — no consumer migration; the external client
  needs no change (flipping it on is server-side config only).
- rollback: knob off (endpoints unavailable → the client's fail-closed
  provider denies — never allows); the store is inert. Full removal drops the
  deployment, Secret, database, and product registration.
