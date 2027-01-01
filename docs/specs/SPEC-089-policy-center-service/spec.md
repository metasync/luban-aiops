# SPEC-089: Policy Center — Central Decision & Approval Hub for First-Party MCP Servers (luban-ci-mcp S5 handoff)

## Status

- status: `delivered`
- owner: chi
- created: 2026-12-26
- approved: 2026-12-30 — OQ-1…OQ-5 resolved at operator decision (see Open
  Questions); target **v0.71.0** pinned. The binding [plan](plan.md) /
  [tasks](tasks.md) authorize implementation to *begin*; commit/push, version
  bump, release, and deployment remain separate gates.
- delivered: 2027-01-01 as **v0.71.0** — all acceptance criteria met, root
  `make verify` green (evidence in the Changelog and `tasks.md`); the
  pre-release code & doc review closed ship-as-is with three Minor
  remediations. The S5 live-acceptance network dependency (R-5) was closed
  the same day by the operator-ratified co-deployment path — joint live
  acceptance green (evidence in the Changelog).
- revised: 2026-12-29 — cross-repo review against the `luban-ci-mcp` S5 client
  resolved findings F-1…F-5 (hosting, bundle rules, caller auth, `agent_role`
  semantics, impact surfaces). 2026-12-30 — the operator named the product
  roadmap (**a suite of first-party MCP servers; luban-ci-mcp is the first,
  not the only one**), satisfying the multi-consumer carve-out condition by
  intent: policy-center is built as a **standalone service** (the tenth
  product), not hosted on the gateways.
- release slice: R5 control-plane remainder — the `policy-center` service (the
  "R5-shaped remainder" the SPEC-030 require-approval spike and the
  policy-rollout-controls spike explicitly deferred), scoped to the two
  contracts an external consumer needs; target **v0.71.0**
- related ADRs: none required — contract-first; the decision contract family
  already exists (`policy-decision` v2, SPEC-030) and this spec adds only two
  versioned schemas in the same family plus additive bundle rules
- handoff from: **`luban-ci-mcp` stage S5 — AIOps integration**, milestones
  **M2 (policy delegation to `policy-center`)** and **M3 (approval path)**. The
  client side is already shipped contract-first: a `policy-center`-backed
  `PolicyDecisionProvider` and a distinct `Approval` handle mediated by an
  `ApprovalProvider`. This spec is the **AIOps-side counterpart** so the
  service is built to the exact same contract.
- reference spikes: [policy-require-approval
  spike](../../workspace/policy-require-approval-spike.md) (option C — the
  queue-persistence + tiers slice ships here; two-person rules and change
  windows stay deferred), [policy-rollout-controls
  spike](../../workspace/policy-rollout-controls-spike.md) (the reload/staging
  remainder), [hitl-bridging
  spike](../../workspace/hitl-bridging-spike.md)

## Summary

Stand up `policy-center` as the **central policy decision point (PDP) and
approval hub for first-party MCP servers** in the Luban suite. A first-party
server (luban-ci-mcp today; more named on the roadmap) enforces locally (PEP)
but delegates the run-time **decision** and the **approval path** here, so
policy is authored once — in the canonical bundle — for the whole suite.
Vendor/third-party MCP servers ingested by luban-aiops are **not** clients:
their governance stays permanently at the tool-gateway ingestion boundary
(Plane 1), evaluated in-process against the same bundle.

The service serves the two versioned HTTP contracts the `luban-ci-mcp` S5
client already speaks: a synchronous `POST /policy/evaluate` returning a
`policy-decision` v2, and an approval resource with a `pending | approved |
denied | expired` lifecycle. No decision vocabulary and no approval semantics
are invented — both are the already-ratified SPEC-030 outcomes, now served
over the wire by a dedicated service with its own durable queue.

## Motivation

- **An external consumer already implements the contract.** `luban-ci-mcp` S5
  ships a `policy-center`-backed `PolicyDecisionProvider` (a single synchronous
  decision call, fail-closed) and a policy-center-mediated `ApprovalProvider`
  (create + look up an `Approval` handle), both selected server-side by
  configuration and both validated against the schemas in this repo. Without a
  service behind them the integration is a no-op, and the client's contract-first
  work is wasted.
- **The positioning is structural, not incidental.** The MCP spec standardizes
  authentication but leaves authorization to each server. Vendor servers
  (Ansible/AAP, ServiceNow) cannot call back into a platform PDP — they are
  governed at our ingestion gateway. First-party servers run their own
  runtimes and serve consumers that never pass through luban-aiops, so they
  need governance at their own edge: enforce locally, decide centrally.
  Policy-center is that central decision + approval authority for the
  first-party plane, and the operator has named a multi-server roadmap for it.
- **The substrate already exists.** The full-vocabulary evaluation (`deny >
  require_approval > allow`, approval mirroring, `agent_roles_any`) is
  delivered in platform-gateway (`services/policy_engine.py`, SPEC-030); the
  approval lifecycle (claim-once decide, TTL-as-authority expiry,
  self-approval gating, decider ≠ owner) is delivered and live-proven in
  agent-platform's confirmation substrate (SPEC-030/031/087). Policy-center
  lifts the evaluation and reuses the lifecycle patterns — it invents neither.
- **The deferral is explicit and named.** The SPEC-030 spike lists option C
  ("Standalone service, queue persistence, tiers, two-person rules, change
  windows") as *Deferred — this is the R5-shaped remainder*; the rollout-controls
  spike likewise names "the policy-center service" as the deferred remainder.
  This spec ships the queue-persistence + tiers slice of that remainder.
- **Smallest possible surface for a standalone hub.** Two versioned schemas
  (`policy-center-evaluate-request`, `approval`) join the existing policy
  family; the decision contract is unchanged (`policy-decision` v2); additive
  `luban-ci:*` bundle rules; the gateway engines, the audit taxonomy, and the
  portal are unchanged consumers.

## Requirements

Each requirement is stable once the spec is `approved` and carries testable
acceptance criteria.

### R-1: Decision API — `POST /policy/evaluate`

`policy-center` exposes a synchronous decision endpoint that evaluates the
canonical policy bundle (`policies/policy-default.yaml`, deny-by-default,
precedence `deny > require_approval > allow`) for a
`policy-center-evaluate-request` body and returns a `policy-decision` (v2)
object. The evaluation engine is **lifted from platform-gateway's
full-vocabulary engine** (never tool-gateway's variant, which deliberately
skips `require_approval` rules at load); the lift is pinned by the shared
scenario harness (R-6).

Acceptance criteria:

- a request validating against
  [`policy-center-evaluate-request.schema.json`](../../../shared/shared-contracts/schemas/policy-center-evaluate-request.schema.json)
  returns a body validating against
  [`policy-decision.schema.json`](../../../shared/shared-contracts/schemas/policy-decision.schema.json)
- an unmatched `(principal, action)` returns **`deny`** with an empty
  `matched_rule_ids` (deny-by-default); a mixed match returns the **strongest**
  outcome (`deny` > `require_approval` > `allow`)
- a `require_approval` decision carries `approval_tier` and the `approval`
  object (`tier`, `decided_by_roles`, optional `allow_self_approval`) mirrored
  from the winning rule
- the evaluated `action` uses the caller's namespaced vocabulary
  (`<resource>:<verb>`, e.g. `luban-ci:read` / `luban-ci:mutate` /
  `luban-ci:destroy`); the endpoint does not assume a fixed action set
- an unknown/absent action still evaluates deny-by-default (no accidental
  allow on a vocabulary the bundle does not know)
- the client parses only `decision`, `matched_rule_ids[0]`, and `reason`; the
  mirrored `approval_tier`/`approval` block serves the approver side and is
  pinned by contract tests so it is never "simplified away"
- tool-gateway's engine is **unchanged by this spec** (diff guard against the
  pre-delivery tree). platform-gateway's engine gains **only** the A-1
  load-time skip for delegated-vocabulary `require_approval` rules — without
  it the ratified R-4 rules break its bundle load — and its `evaluate()`
  semantics are unchanged (diff guard on the evaluation core). The two gateway
  engines deliberately diverge today (tool-gateway skips `require_approval`
  rules) and are explicitly excluded from the byte-parity suite. The lifted
  policy-center copy is identical to platform-gateway's engine modulo
  package/settings renames (the `token_verifier` parity pattern), pinned by a
  diff guard on everything from `OUTCOME_ALLOW` down; the vocabulary block and
  the A-2 delegated-vocabulary boundary are product-authored. Behavioral drift
  across all three engines is pinned by the shared scenario suite (R-6
  three-engine harness)
- policy-center answers **only** its delegated vocabulary (A-2): an action
  outside `PROTECTED_ACTIONS` is denied before evaluation with a truthful
  reason and empty `matched_rule_ids`, because the shared bundle's
  platform-vocabulary `allow` rules otherwise load on this engine and would
  let it authorize vocabulary the gateways own

### R-2: Approval API — create, look up, decide

`policy-center` owns the approval resource and its durable queue (its own
Postgres store — OQ-2), with lifecycle `pending | approved | denied | expired`
(never a silent no-op), reusing the SPEC-087-hardened patterns: claim-once
decide, TTL-as-authority expiry, truthful structured responses on
settled-record races (never a false `expired` over an `approved`).

Only an integration that received a `require_approval` decision creates an
approval; the resource is deduplicated by the caller's `idempotency_key` so a
repeated held call returns the **same** approval.

Authentication splits by audience: create/look-up authenticate the **machine
caller** (R-5 token); the decide operation authenticates a **human platform
identity** (identity-broker JWT validated via JWKS — the `identity-token`
contract), so a future portal approval UX plugs in with no contract change.

Acceptance criteria:

- **Create** — `POST /approvals` with a body carrying `tool`, `requested_by`,
  `idempotency_key` (and optional `target`, `on_behalf_of`, `reason`,
  `policy_matched_rule`) returns an `Approval` handle validating against
  [`approval.schema.json`](../../../shared/shared-contracts/schemas/approval.schema.json)
  with `status: pending`, a stable `approval_id`, and an `expires_at`
- a repeated create with the same `idempotency_key` returns the same
  `approval_id` (idempotent); the resource is **not** re-created
- **Look up** — `GET /approvals/{approval_id}` returns the current handle; an
  unknown id is a not-found (not a fabricated pending). Client note: the
  `luban-ci-mcp` provider treats any HTTP error as a fail-closed raise (it
  never observes a 404→`None`); the server-side not-found contract is unchanged
- **Decide** — `POST /approvals/{approval_id}/decision` (human-authenticated)
  records `approved`/`denied` with the `approver` principal and a `decided_at`;
  only a `pending` approval may be decided (a settled one is rejected,
  claim-once); self-approval is rejected unless the winning rule's
  `approval.allow_self_approval` (or its tier default) permits it, using the
  decision's `decided_by_roles` as the approver gate; SPEC-030 tier semantics
  reused (`tier_1` allows self-approval, `tier_2` forbids)
- a `pending` approval whose `expires_at` has elapsed reports `expired` (its TTL
  is the authority — OQ-4); expiry is never hidden behind a stale `pending`
- the approval carries the requesting principal and `on_behalf_of` where
  applicable, so the audit trail attributes the outcome to the requester
- responses carry **no fields beyond `approval.schema.json`** — the client's
  pydantic model is `extra="forbid"`, so any added field fails client
  validation and denies the held call

### R-3: Versioned contracts (incl. the `agent_role` semantics fix)

The decision-request and approval contracts are versioned JSON Schemas under
`shared/shared-contracts/schemas/`, aligned with the client copies
`luban-ci-mcp` already validates against, so both sides validate against one
definition.

Acceptance criteria:

- `policy-center-evaluate-request.schema.json` and `approval.schema.json` ship
  under `shared/shared-contracts/schemas/`, draft 2020-12, `additionalProperties:
  false`, and are listed in `shared/shared-contracts/README.md`
- the fields the `luban-ci-mcp` provider builds and parses are exactly the
  fields the schemas declare (no field the client sends is undeclared and no
  declaration the client cannot satisfy); structural parity with the client
  copies is verified by diff (properties/required/enums identical)
- **`agent_role` is documented as the caller's agent identity as-given** — the
  SPEC-073 role name where the caller's identity model has one, otherwise its
  agent identifier (`luban-ci-mcp` sends its `agent_id`, e.g. `agent:<name>`),
  matched as-given against the `agent_roles_any` axis. Description-only fix; no
  structural change. The matching description edit in the `luban-ci-mcp` schema
  copy is a coordinated follow-up owned by that repo
- `policy-decision.schema.json` is reused **unchanged** (v2, SPEC-030); no
  decision vocabulary is added
- the approval lifecycle enum and the decision outcome enum are the already
  reserved SPEC-030 values — no new outcome, tier, or status

### R-4: Canonical bundle rules for `luban-ci:*` actions

The canonical bundle gains the **minimal additive** rules that make the
delegation usable; without them every `luban-ci-mcp` evaluation denies by
default and the client's S5 live acceptance cannot pass.

Acceptance criteria (role vocabulary ratified at OQ-3):

- additive rules only: `luban-ci:read` → `allow`, `roles_any: ["platform-admin",
  "approver", "operator", "developer"]`; `luban-ci:mutate` → `require_approval`
  `tier_2`, `decided_by_roles: ["approver", "platform-admin"]`;
  `luban-ci:destroy` → `require_approval` `tier_2`, same `decided_by_roles`
  (the `require-approval-tools-mutate` authoring pattern)
- **no existing rule is modified or removed** — the diff guard pins the change
  to added `luban-ci:*` rules within format `version: 1` (amendment A-1: the
  `version` field is the format version asserted `== 1` by `validate_policy.py`,
  not a content revision — the earlier "version bump" wording here was corrected
  by A-1); `policy-scenarios.yaml` updates per the bundle-integrity convention;
  `make sync-policy` propagates as usual
- `validate-policy` passes; `validate-policy-scenarios` gains `luban-ci:*`
  scenarios (allow / require_approval / tier_2-distinct-approver /
  deny-by-default on an unknown `luban-ci:*` verb)
- the `tool-gateway` engine continues to skip `require_approval` rules at load
  per its existing documented contract (logged, never silent) — no behavior
  change there; it never evaluates `luban-ci:*` actions

### R-5: Caller authentication and network reachability

The service is reachable **cluster-network-only** and authenticates the machine
caller with a deploy-provisioned static bearer token, fail-closed. The real
machine-identity plane (identity-broker client credentials) stays deferred;
the `Authorization: Bearer` wire shape means swapping the validation source
later is a server-only change with no client contract change.

Acceptance criteria:

- no public ingress/HTTPRoute is added for policy-center; reachability is the
  in-cluster Service, with NetworkPolicy admitting the caller where the
  overlay supports it
- `deploy.sh` provisions the machine token as a Secret (house secret model);
  the client's existing optional-token knob consumes it
- machine-authenticated routes fail **closed**: a missing, malformed, or
  mismatched token is rejected before any evaluation or store access (never a
  decision without authentication); rejections and successful calls are
  audit-logged with the caller identity
- the decide route does **not** accept the machine token — it requires the
  human platform identity (R-2 audience split)
- **recorded dependency — RESOLVED 2027-01-01 (operator-ratified
  co-deployment):** `luban-ci-mcp` deploys today in the orbstack cluster
  (`snd-luban-ci-mcp`/`prd-luban-ci-mcp`, ArgoCD GitOps) while the platform
  runs in the dev-k8s kind cluster; "same cluster network" was made true by
  the operator-ratified path: an ephemeral dev acceptance instance of the S5
  client co-deployed into `dev-luban-aiops` beside policy-center (the existing
  same-namespace NetworkPolicy admits it; no policy widening, no snd/prd or
  GitOps change). Joint live acceptance ran green against the deployed
  v0.71.0 service — evidence in the Changelog; drive script
  `shared/platform-ops/e2e/policy-center-s5-acceptance.sh`
- **roles claim mapping — RESOLVED client-side 2027-01-01:** the client read
  roles from the `luban_roles` access-token claim while the platform
  identity-broker emits `roles`; the owner shipped an additive fallback
  (`luban_roles` → `roles`, verified in the client working tree), so the R-4
  vocabulary reaches the decision request without an IdP rename. With the
  network dependency resolved above (2027-01-01), no joint live-acceptance
  gate remains open

### R-6: Governance posture, engine strategy, and compatibility

The service is a **coarse, fail-fast guard** — not the source of truth — and
must not change any delivered behavior of the in-gateway evaluation.

Acceptance criteria:

- **scope boundary (permanent, not a deferral):** policy-center serves
  **first-party delegators only**; vendor/third-party MCP-ingestion governance
  stays in the gateways — ingested servers are not and will not be
  policy-center clients
- **engine strategy:** the lifted engine is a copy of platform-gateway's
  full-vocabulary engine — no cross-product runtime imports exist in this
  repo (per-product packaging; each image ships only its own package), and
  the ratified copy-with-parity decision governs deliberate duplication;
  drift is guarded by extending `validate-policy-scenarios` to evaluate the
  shared scenario suite against **three engines** (tool-gateway,
  platform-gateway, policy-center) — the existing two-engine harness pattern.
  Shared-library extraction stays deferred (shared-sdk precedent; this is the
  third engine copy, under the five-copy revisit trigger — the
  workspace-model "avoid copied policy logic" aspiration is superseded by
  that ratified decision until a trigger fires)
- the service is authoritative for **action outcomes** (allow/deny/
  require_approval) only; Kubernetes / Argo RBAC and the gateway's own
  enforcement remain the source of truth for authorization (a policy `allow`
  that platform RBAC rejects is still a downstream denial)
- the in-gateway `action_authz` engines (both gateways), the audit taxonomy
  (`confirmation_decided` unchanged; policy-center emits its own structured
  log events, no new audit event type), and the portal matrix are unchanged by
  this spec
- an unauthorized/unknown principal or an unparseable request fails **closed**
  (deny), never open; the request carries no secret values (the optional
  `request`/`target` context is non-secret provenance only)
- rollback: the service is feature-knob gated (`POLICY_CENTER_ENABLED`,
  default off — OQ-5); disabling it makes the endpoints unavailable and the
  client's fail-closed provider denies — never allows

## Non-Goals

- **`luban-ci-mcp` (or any external consumer) implementation** — the client S5
  M2/M3 providers are owned by `luban-ci-mcp` and already shipped
  contract-first; the only cross-repo edit is the coordinated description-only
  `agent_role` fix in its schema copy (R-3), owned by that repo.
- **Plane-1 ingestion wiring of `luban-ci-mcp`** (the S5 M1
  `registration-descriptor` consumed by tool-gateway / mcp-broker) — a separate
  integration path; if it lands later, calls are evaluated twice (in-gateway +
  delegated) against the same bundle: defense-in-depth, not conflict.
- **A machine-consumer credential plane** (identity-broker client credentials,
  per-service principals, rotation/revocation) — deferred; the static token
  (R-5) is the bounded interim, swappable server-side later.
- **`allow_with_conditions` / conditions** — stays reserved (SPEC-030 spike),
  not built here.
- **Beyond `tier_1`/`tier_2`** — tier-3 governance, two-person rules, and change
  windows remain deferred (the spike's option-C remainder beyond this slice).
- **Portal approval UX** — where an approver acts in the UI is the
  operator-portal's concern; the decide route's human-identity authentication
  makes that a plug-in later.
- **An approval notification channel** — out of scope; the API + queue
  persistence is the slice.
- **Retiring in-gateway evaluation** — both gateway engines stay; policy-center
  is the service form of the same evaluation for first-party delegators, not a
  replacement of the fail-fast in-process guards.
- **A shared policy-engine library extraction** — deferred (shared-sdk
  precedent); the three-engine scenario harness is the drift guard.

## Impact

- products touched: `products/policy-center` (**the tenth product** — stub →
  service: decision endpoint, approval resource + durable queue, policy-bundle
  loading, machine-token + human-JWT auth); full house registration: product
  skeleton (Makefile/Dockerfile/pyproject/uv.lock/.python-version/metadata),
  root `Makefile` `PYTHON_PRODUCTS`/`IMAGE_PRODUCTS`, dev-k8s overlay
  (Deployment/Service/runtime-config/NetworkPolicy), `deploy.sh` Secret
  provisioning, `.images.env` entry; version-lockstep surfaces grow
  (`validate_version.py` globs `products/*/pyproject.toml` automatically)
- contracts touched:
  [`shared/shared-contracts/schemas/policy-center-evaluate-request.schema.json`](../../../shared/shared-contracts/schemas/policy-center-evaluate-request.schema.json)
  (new),
  [`shared/shared-contracts/schemas/approval.schema.json`](../../../shared/shared-contracts/schemas/approval.schema.json)
  (new); `policy-decision.schema.json` reused unchanged;
  `policies/policy-default.yaml` gains additive `luban-ci:*` rules (R-4,
  propagated by `make sync-policy`; the bundle's `version:` field is the
  *format* version pinned to `1` by `validate_policy.py` and does not move —
  see amendment A-1); `platform-gateway`'s `services/policy_engine.py` gains
  the A-1 load-time skip for delegated-vocabulary `require_approval` rules;
  approval-store SQL migration
  under `shared/shared-contracts`; `shared/shared-contracts/README.md`
  inventory updated
- validation surfaces: `validate-policy-scenarios` extended to the three-engine
  harness; configuration guides gain the knob/Secret rows
- identity / policy / audit / execution safety impact: coarse guard; RBAC stays
  the source of truth; `require_approval` reuses the already-enforced tier
  semantics; no new audit event type and no new authority are introduced
- living state docs to update on delivery: `products/policy-center/README.md`
  (stub → service), `docs/specs/README.md` index, `CHANGELOG.md`,
  `docs/guides/configuration-reference.md`, and any present-tense
  "policy-center is a stub" claim (e.g. `shared/shared-contracts/README.md`)

## Open Questions

All resolved at operator decision, 2026-12-30:

- **OQ-1 (resolved — standalone positioning):** policy-center is a standalone
  service — the central PDP + approval hub for **first-party MCP servers**
  (operator-named multi-server roadmap; luban-ci-mcp is the first use case).
  Vendor-ingestion governance stays in the gateways permanently (R-6). Paths:
  `POST /policy/evaluate`, `POST /approvals`, `GET /approvals/{approval_id}`,
  `POST /approvals/{approval_id}/decision` — the client pins no path (its
  evaluate knob is a full URL, its approvals knob a base URL).
- **OQ-2 (resolved — persistence):** policy-center's own Postgres store on the
  existing dev-k8s Postgres (house pattern: dedicated database + user,
  additive migration under `shared/shared-contracts`, provisioned by
  `deploy.sh`); an in-memory backend behind the same interface serves tests.
  Claim-once via conditional update; dedupe via the `idempotency_key` unique
  constraint.
- **OQ-3 (resolved — rule authoring):** `luban-ci:read` → allow for
  `["platform-admin", "approver", "operator", "developer"]`; `luban-ci:mutate`
  and `luban-ci:destroy` → require_approval `tier_2` with `decided_by_roles:
  ["approver", "platform-admin"]` (the `require-approval-tools-mutate`
  pattern). Additive only, within bundle format `version: 1` — that field is
  the format version pinned by `validate_policy.py`, not a content revision,
  so it does not move (amendment A-1).
- **OQ-4 (resolved — TTL authority):** service-side knob, default **3600 s**
  (matching the client's in-memory provider), with an optional per-rule bundle
  override (deferred — amendment A-3); the client sends no TTL.
- **OQ-5 (resolved — release slice / rollout):** target **v0.71.0**;
  `POLICY_CENTER_ENABLED` defaults **off** in the base overlay (routes
  unavailable → client denies); a dev runtime-profile enables it for the S5
  acceptance drive, which also needs the R-5 recorded cross-cluster dependency
  resolved first.

## Implementation amendments

Amendments are implementation-time discoveries that change what the approved
requirement text implied. They are recorded here rather than silently folded
into the requirements, and each keeps the approved intent intact.

- **A-1 (2027-01-01, found while implementing R-4):** platform-gateway's
  engine **hard-fails at load** on any `require_approval` rule whose actions
  are not all in its `APPROVAL_BRIDGED_ACTIONS` set (today only
  `tools:mutate`). Adding the ratified `luban-ci:mutate`/`luban-ci:destroy`
  `require_approval` rules to the canonical bundle would therefore have broken
  platform-gateway's bundle load — a shared-bundle coupling the approved spec
  did not account for. Resolution, fail-closed and minimal: a
  `require_approval` rule whose actions are **all** outside that engine's
  `PROTECTED_ACTIONS` vocabulary is skipped at load with an info log (the
  tool-gateway SPEC-030 R-2 skip pattern applied to rules this gateway can
  never bridge). `evaluate()` semantics are unchanged, unknown actions still
  deny by default on that engine, and mixed rules (any action in-vocabulary)
  remain subject to the strict bridged validation, so ambiguous authoring
  still fails. Same discovery, second half: the bundle's `version:` field is
  the **format** version asserted `== 1` by
  `shared/shared-contracts/scripts/validate_policy.py`, not a content
  revision — the earlier "version bump" wording in R-4/OQ-3 was wrong and is
  corrected above. R-4 lands additive-only inside format `version: 1`.
  Evidence: `validate-policy` OK (28 rules), scenario harness OK on both
  existing engines (169 api / 42 tools), platform-gateway 564 tests and
  tool-gateway 1127 tests green.

- **A-2 (2027-01-01, found by the Stage 2 smoke test):** the canonical bundle is
  shared, and only `require_approval` rules are vocabulary-skipped at load —
  the platform-vocabulary **`allow`** rules load on the lifted policy-center
  engine too. A first smoke run therefore returned `allow` for
  `platform-admin × tools:mutate` (and would for `secrets:deliver`), i.e.
  policy-center answering decisions for vocabulary the gateways own, against
  the SPEC-089 scope boundary. Resolution: a product-authored
  `evaluate_delegated()` boundary in front of the pristine lifted core denies
  any action outside `PROTECTED_ACTIONS` before evaluation, with a truthful
  reason and empty `matched_rule_ids`; the route and the scenario harness both
  call that entry point, so the guard is enforced where decisions are actually
  served. Fail-closed and additive — a future first-party consumer joins by
  adding its namespace plus its bundle rules. Evidence: three-engine harness
  OK (169 api / 42 tools / 25 policy_center, 12 delegated pairs covered),
  policy-center 42 tests green including the boundary and lift-guard tests.

- **A-3 (2027-01-01, found while implementing R-2):** OQ-4's *optional*
  per-rule bundle TTL override is **deferred** — the lifted engine's
  `ApprovalSpec` parses only `tier` / `decided_by_roles` /
  `allow_self_approval`, and adding a TTL field would modify the lifted core
  that the R-6 diff guard pins to platform-gateway's engine text. The TTL is
  therefore knob-only (`POLICY_CENTER_APPROVAL_TTL_SECONDS`, default 3600 s),
  which satisfies the ratified OQ-4 authority (service-side; the client sends
  no TTL). The optional override stays available as a future additive change
  coordinated across the engine-copy family. Related pin (existing SPEC-030
  semantics, not a change): the engine rejects `tier_2` +
  `allow_self_approval: true` at load, so the only valid explicit-override
  direction is `tier_1` + `allow_self_approval: false` — both directions are
  test-pinned. Evidence: policy-center 113 tests green including the
  bundle-override and load-rejection tests.

## Changelog

- 2026-12-26: created as `draft` — the AIOps-side handoff from `luban-ci-mcp`
  stage S5 (M2 policy delegation + M3 approval path), contract-first client
  already shipped. Adds the versioned `policy-center-evaluate-request` and
  `approval` schemas; reuses `policy-decision` v2. No implementation authorized.
- 2026-12-29: revised after the cross-repo review against the `luban-ci-mcp`
  client code (structural schema parity verified by diff; client behaviors
  verified in `policies.py`/`approvals.py`/`contracts.py`). Operator decisions:
  minimal additive `luban-ci:*` bundle rules (F-2, new R-4), static machine
  token + cluster-network-only reachability with the machine-identity plane
  deferred (F-3, new R-5), `agent_role` description-only semantics fix (F-4,
  folded into R-3). Interim hosting decision (F-1) recorded same day.
- 2026-12-30: **approved** — the operator named the first-party-server suite
  roadmap, superseding the interim hosted form: policy-center ships as a
  standalone service (tenth product) with the full registration surfaces, the
  platform-gateway engine lift pinned by a three-engine scenario harness, and
  its own Postgres approval queue. OQ-1…OQ-5 resolved exactly as recommended
  (standalone positioning; own Postgres; ratified role vocabulary; 3600 s TTL
  knob; v0.71.0 with default-off knob). Implementation authorized to begin;
  commit/push, bump, release, and deployment remain separate gates.
- 2026-12-30 (clarification): operator pre-implementation review of the
  "no cross-product imports" claim corrected two overstatements in the
  approved text: (a) the two gateway `policy_engine.py` copies are **not**
  byte-identical (they deliberately diverge and are excluded from
  `test_module_parity.py`) — the R-1/R-6 guard is now "gateway engines
  unchanged by this spec; the policy-center copy identical to
  platform-gateway's modulo package/settings renames; behavioral drift pinned
  by the three-engine scenario harness"; (b) "repo forbids cross-product
  imports" restated accurately as the structural convention (per-product
  packaging, images ship only their own package) plus the ratified
  copy-with-parity decision, with the workspace-model "avoid copied policy
  logic" tension recorded (third engine copy, under the five-copy revisit
  trigger). No requirement, scope, or authority change.
- 2026-12-30 (client-owner cross-repo review): the `luban-ci-mcp` owner
  confirmed contract/behavior parity and the configuration-only consumption
  verdict; two items recorded — (a) a client-side gap where approval-path
  transport/validation errors escape uncaught instead of denying as
  `ApprovalError` (fix committed client-side; server contract unchanged), and
  (b) a new roles-claim-name seam (`luban_roles` client-side vs `roles` from
  identity-broker; vocabulary matches R-4) added to the R-5 recorded
  dependencies as a joint live-acceptance gate. No requirement change.
- 2027-01-01: the client owner reported all review items closed on the
  `luban-ci-mcp` side; each claim independently verified against the client
  working tree — `agent_role` description byte-identical, approval provider
  fail-closed wrapping on both `request()`/`get()` (transport/JSON/validation
  errors → `ApprovalError`; 49 unit tests green incl. a runtime-level
  hold-submits-nothing proof), and the roles-claim seam resolved by an
  additive `luban_roles`→`roles` fallback (R-5 dependency marked resolved;
  the shared cluster network is now the only joint live-acceptance gate).
  The client is configuration-ready for the service
  (`policy_provider=policy-center` + `approval_provider=policy-center`). No
  spec requirement change.
- 2027-01-01: implementation begun (docs commit `7ed0cffb` first). Stage 1
  landed: the additive R-4 `luban-ci:*` bundle rules (format `version: 1`
  unchanged), the `policy_center` scenario section for the three-engine
  harness, and amendment **A-1** — platform-gateway's engine gained a
  fail-closed load-time skip for delegated-vocabulary `require_approval`
  rules, without which the ratified rules would have broken its bundle
  load. Green: validate-policy 28 rules, scenarios 169 api / 42 tools,
  platform-gateway 564 tests, tool-gateway 1127 tests.
- 2027-01-01: Stage 2 landed — the tenth product `policy-center` exists: house
  skeleton (Makefile/Dockerfile/pyproject + uv.lock/metadata lockstep at
  0.70.0), root-Makefile `PYTHON_PRODUCTS`/`IMAGE_PRODUCTS`/build/kind-load
  registration, `POLICY_TARGETS` sync entry, the R-1 engine lift with its
  diff guard, `POST /policy/evaluate` (machine bearer, 401 before evaluation,
  400 invalid body, 503 degraded bundle, 200 deny-by-default), and the R-6
  three-engine harness wiring (`--engine policy_center`). Amendment **A-2**
  added: the delegated-vocabulary boundary, without which the shared bundle's
  platform allow rules let this engine authorize gateway-owned vocabulary.
  Green: policy-center 42 tests, harness 169/42/25, version lockstep 0.70.0.
  R-2 approvals, R-5 ops and the delivery gate remain.
- 2027-01-01: Stage 3 landed — the R-2 approval API: `services/approvals.py`
  (store interface + in-memory and Postgres backends, create-dedupe on the
  `idempotency_key` unique constraint, claim-once TTL-guarded decide,
  TTL-as-authority expiry via sweep + lazy reconciliation, truthful
  `already_resolved` conflicts), the additive
  `shared/shared-contracts/sql/policy-center-approvals-v1.sql` migration with
  its byte-identical packaged copy (parity-tested), create/look-up routes on
  the machine bearer and the decide route on a human identity-broker JWT via
  JWKS (`services/identity_auth.py`, the platform-gateway `token_verifier`
  pattern; the machine token is explicitly rejected there), self-approval and
  `decided_by_roles` gating from the winning rule with fail-closed
  unresolvable-rule handling. A Postgres failure is fail-closed (503) — never
  a silent in-memory fallback. Amendment **A-3** added: OQ-4's optional
  per-rule TTL override deferred (it would modify the diff-guarded lifted
  core); TTL is knob-only. Green: policy-center 113 tests (incl. live-response
  validation against `approval.schema.json`), harness 169/42/25,
  validate-policy 28 rules, lockstep 0.70.0; platform-gateway 564 and
  tool-gateway 1127 suites green with no gateway file touched. R-5 ops
  (Secret/DB provisioning, overlay, NetworkPolicy) and the delivery gate
  remain.
- 2027-01-01: Stage 4 landed — the R-5 ops surfaces: the dev-k8s base overlay
  gains `base/policy-center/` (Deployment mounting the shared
  `platform-policy` bundle, Service, Ingress-only NetworkPolicy admitting
  namespace-local callers — no HTTPRoute anywhere; `runtime-config.env`
  keeps `POLICY_CENTER_ENABLED=false`, OQ-5), `infra/create-policy-center-db.sql`
  for fresh clusters, and the env-only `policy-center-dev` runtime-profile
  (the `secrets-dev` precedent) flipping the knob + `postgres` backend for
  dev-k8s, wired permanently into the overlay and preserved by
  `select-runtime-profile.sh`. `sync-policy-center-secrets.sh` (in
  `deploy.sh`'s chain, `SKIP_POLICY_CENTER_SECRETS` for CI) provisions the
  `policy-center-runtime-secrets` Secret — machine token plus the
  approval-queue DSN on a dedicated `policy_center` database/user whose
  password is generated at deploy time, reused on re-runs, streamed to psql
  via a 0600 stdin file (never argv/committed; `kubectl exec` does not
  propagate client env, so the custody script's `\getenv` prefix is not
  reusable). `deploy-overlay.sh` gained the coordinated `POLICY_CENTER_IMAGE`
  participation and a Secret-guarded rollout wait: an enabled policy-center
  fails startup validation until provisioning (fail-closed), and the overlay
  applies before the sync scripts run, so the sync script owns the
  authoritative wait. Dev decide-audience configuration note (no requirement
  change): the dev broker signs human tokens with issuer
  `luban-identity-broker` and the single audience `platform-gateway`, so the
  dev `runtime-config.env` accepts that audience; the code default stays
  `policy-center`. Green: `make overlays` (all seven overlays render;
  dev-k8s shows the knob `true` via the profile, the base-layering
  delegated-dev overlay stays `false`), configuration-reference rows
  (activation matrix, per-service table, Secret contract, profile list) and
  the product README deployment section. R-6 diff guards and the delivery
  gate remain.
- 2027-01-01: Stage 5 landed — the R-6 governance guards
  (`tests/test_governance_guards.py`, 7 tests; policy-center suite now 120).
  **Gateway-unchanged diff pins** (`GatewayDiffGuardTests`): sha256 constants
  computed from the approved-docs baseline `7ed0cffb` — tool-gateway's engine
  is byte-identical (full-file pin); platform-gateway matches its post-A-1
  full-file pin with the `SPEC-089 A-1` marker strictly upstream of
  `def evaluate(`; the evaluation core (`def evaluate(` → EOF) hashes
  identically before and after A-1, proving the skip is load-time only.
  Together with the existing `LiftGuardTests` this closes the three-engine
  chain: baseline → A-1-only platform-gateway → renamed policy-center lift.
  **Coarse-guard proofs** (`CoarseGuardTests`): the enabled app's OpenAPI
  path inventory is pinned exactly (decisions, approval records, health —
  no execution surface exists), an `allow` on one (principal, action) pair
  elevates nothing on any other pair, decision payloads are pinned to the
  outcome-only key set (`decision`, `matched_rule_ids`, `reason`, `action`
  — schema-validated; one implementation-time correction: the initial pin
  expected a `policy_version` field the lifted engine does not emit), and
  an approved approval is a schema-valid decision record with no execution
  handle. Downstream Kubernetes/Argo RBAC and gateway enforcement remain
  the authorization source of truth — the proofs model that boundary at
  the service surface, honestly (the service cannot execute anything).
  Living docs: the shared-contracts README stub claim replaced with the
  implemented paragraph, spec status `approved` → `in-progress`, the spec
  index row updated with the stage commits, and the CHANGELOG `Unreleased`
  entry added. The delivery gate (root `make verify` + status flip) remains.
- 2027-01-01: **Delivered** — the delivery gate closed: root `make verify`
  green end-to-end (docs-check PASS; validate-policy 28 rules; three-engine
  scenarios 169 api / 42 tools / 25 policy_center; version lockstep 0.70.0;
  vocabulary/contract gates OK; product suites incl. policy-center 120,
  platform-gateway 564, tool-gateway 1127, skills-hub 296 — the SPEC-066
  Docker-Postgres legs included; portal 622; SPEC-063 campaign 797).
  Environment note (no code impact): the first verify attempt failed
  because the local OrbStack Docker engine was hung (skills-hub's SPEC-066
  Postgres tests could not start their container); an operator-approved
  OrbStack restart recovered the engine and the rerun passed — the failure
  was a host prerequisite, not a SPEC-089 regression. Status flipped
  `in-progress` → `delivered`; the spec index row updated. Remaining
  separate gates, unchanged: push (L3 security review first), the v0.71.0
  version bump/release (the CHANGELOG `Unreleased` entry closes into it),
  deployment, and the recorded S5 live-acceptance network dependency.
- 2027-01-01: **Pre-release code & doc review** (operator-requested, full
  range `7ed0cffb..1e13b3e9`, independent CodeReview pass): verdict
  **ship-as-is** — no Critical/Major findings; the reviewer re-ran the
  policy-center 120 / platform-gateway 564 / tool-gateway 1127 suites and
  the three-engine harness, recomputed every governance sha256 pin against
  the baseline, and diffed all bundle/SQL copies — all matched the recorded
  claims. Three Minor findings remediated before the release gate:
  (1) `sync-policy-center-secrets.sh` now refuses to rotate the role to an
  **empty** password when an externally-injected Secret lacks the
  `policy-center-db-password` key (the reuse path previously would have
  silently destroyed a working credential; fail-closed 503 afterwards, but
  destructive and hard to diagnose); (2) the R-4 acceptance bullet's stale
  "bundle `version` field bumps" wording corrected to the format-version
  semantics — this completes the clerical correction A-1 already recorded
  ("corrected above") but had missed in this one bullet (no requirement
  change); (3) the tasks.md skeleton evidence overclaimed
  `core/observability.py` as "copied byte-identical" — it differs from
  platform-gateway's by one docstring line (telemetry.py is byte-identical);
  wording corrected. Also remediated: the decide-route machine-token
  rejection shortcut now uses `hmac.compare_digest` (was plain `==`;
  rejection-only, no bypass, but the constant-time discipline is now
  uniform), and the CHANGELOG's "tool-gateway is untouched" clarified to
  engine-scoped (its packaged bundle copy gains the additive rules via
  `make sync-policy`). Reviewed and accepted without change (recorded
  nits): `ApprovalStore.is_ready()` is implemented but not consulted by
  `/health/ready` (every store route already fails closed 503; wiring it
  as a hard gate would crash-loop on transient DB blips); the store-factory
  singleton is unsynchronized but the lifespan warm-up closes the window
  (Postgres stores are stateless, a duplicate build is harmless);
  `upsert_env_line`'s sed replacement would mangle an operator-supplied
  token override containing `|`/`&`/`\` (generated values are hex-safe;
  the helper mirrors the house incident-script pattern — a family-wide
  rewrite belongs to a future spec).
- 2027-01-01: **Released as v0.71.0** — the CHANGELOG `Unreleased` section
  closed into `## 0.71.0 — 2027-01-01`; release note
  `docs/agentic-aiops-platform/release-notes/2027-01-01-spec-089-policy-center.md`
  (+ README index entry) and the delivery-roadmap closure paragraph added;
  VERSION bumped with the full lockstep surface set (`4d8783a6` docs close,
  `cd7f769f` 31-surface bump). Root `make verify` re-run **exit 0 at 0.71.0**
  (all suites incl. the skills-hub Docker-Postgres legs and the 797-case
  campaign; log `.s89-verify-071-r2.log`); the first 0.71.0 attempt hit a
  re-hung OrbStack Docker engine mid-run — the same host prerequisite as at
  the delivery gate, recovered with a second operator-approved restart, not
  a regression. Push (L3 review first), deployment, and the S5
  live-acceptance network dependency remain separate gates.
- 2027-01-01: **Deployed to dev-k8s; live in-cluster smoke green.**
  `make build` exit 0 (`IMAGE_TAG=0.71.0-dev-k8s-f5b3450d`); `make deploy`
  exit 0 after two live-discovered fixes. (1) A genuine Stage 4 defect in
  `sync-policy-center-secrets.sh`, surfaced only by the first real
  provisioning run: kubectl forbids combining `--from-env-file` with
  `--from-file`; secret creation now uses three `--from-file=KEY=file`
  entries (the machine token written to a 0600 temp file without a trailing
  newline), matching the custody-script pattern — the unit-level `sh -n`
  gate could not catch this kubectl-side constraint. (2) A pre-existing
  deploy-chain flake **outside SPEC-089 scope**: the browser/ansible/
  servicenow credential syncs each rollout-restart tool-gateway
  back-to-back and kubectl rejects a second restart within one second;
  `dev-k8s/deploy.sh` now sleeps 2 s between those sync calls (disclosed as
  an ops fix, not a spec change). Post-deploy: 17/17 pods Running,
  policy-center 1/1. Live smoke from inside the pod (machine token passed
  via stdin, never argv): `/health/live` + `/health/ready` 200 (version
  0.71.0, enabled, configured bundle sha256 `c4b98ad5…`); evaluate returns
  `allow` for `luban-ci:read`/operator, `require_approval` tier_2 with
  `decided_by_roles` for `luban-ci:mutate`/developer, `deny` for an unknown
  action **and** for `tools:mutate`/platform-admin (the A-2 boundary —
  platform-owned allow rules are never served here); 401 for bad and
  missing machine tokens. Approval resource against the durable Postgres
  store: create → get → idempotency dedupe returns the same `approval_id`
  (TTL 1 h), decide with the machine token rejected 401 ("verified human
  identity required"), unknown id 404. Push + annotated tag remain the
  final gate; the S5 live-acceptance network dependency stays open.
- 2027-01-01: **Pushed — all SPEC-089 gates closed.** The final commit set
  (incl. the live-deploy fixes, `b768bb8b`) passed a second operator-approved
  L3 deep security review with no findings; `main` (`41b2ce56..b768bb8b`)
  and the annotated tag `v0.71.0` pushed to origin. The S5 live-acceptance
  network dependency (luban-ci-mcp must share a cluster network with the
  platform) remains the only open item.
- 2027-01-01: **S5 joint live acceptance green — the last open item closed.**
  The operator ratified the **co-deployment path**: an ephemeral dev
  acceptance instance of the `luban-ci-mcp` S5 client ran in
  `dev-luban-aiops` beside the deployed v0.71.0 policy-center, admitted by
  the existing same-namespace NetworkPolicy — no policy widening, no
  snd/prd or GitOps change, no client-repo commit. Drive script:
  `shared/platform-ops/e2e/policy-center-s5-acceptance.sh` (creates the
  instance, drives the legs, tears everything down incl. its RBAC; restores
  any temporarily-churned platform config).
  **Provenance disclosure:** the client image
  (`luban-aiops/luban-ci-mcp:s5-acceptance-ab7bcd5-wt`) was built from the
  client repo **working tree** at HEAD `ab7bcd5` — the S5 client ships
  contract-first ahead of its own release train, so the acceptance exercised
  the owner's uncommitted S5 code; the deployed snd instance (0.2.0) was not
  touched. The acceptance instance ran with a dedicated ServiceAccount and a
  resourceName-scoped `get configmaps/luban-config` Role in `luban-ci`
  (narrower than the client's own snd ClusterRole; the mock operation backend
  never writes to the cluster), machine token from
  `policy-center-runtime-secrets`, `OPERATION_BACKEND=mock` (the Argo
  backend is S2-verified and out of this gate's scope), and
  `LUBAN_CI_MCP_CLUSTER_REGISTRY_KEY=cluster_map` (the deployed
  `luban-config` stores the registry under that key, not the client's
  default `cluster_registry`).
  **Human decide identity minted the genuine way:** Keycloak ROPC for the
  dev-only `luban-approver` test user → identity-broker `/api/v1/auth/refresh`
  → platform JWT with `authentication_source=oidc`, `roles=[approver]`, no
  `act` (the dev mint is development-source and correctly rejected by
  decide). The human decide token travelled via stdin, never argv.
  **Legs (all green, log `.s5-acceptance-drive6.log`):** read-allow
  (`luban://whoami`, policy allow audited with `provider: policy-center`,
  `matched_rule: allow-luban-ci-read`); approval-pending
  (`register_location` → `apr-2f28f0b0…` pending, nothing submitted);
  approval-dedupe (repeat call → same `approval_id`); human-approve (200,
  `approver: luban-approver`); grant-submits (re-call accepted,
  `mock-000001` submitted; terminal audit event carries *"executed after
  approval apr-2f28f0b0… granted by luban-approver"* — M2/M3 provenance end
  to end); grant-recall-still-granted (further re-calls stay accepted with
  no new approval — the mock backend mints a fresh operation per submit;
  operation-level dedupe is the Argo backend's S2 scope); human-deny (200,
  denied); deny-submits-nothing (re-call denied, nothing submitted);
  outage-fail-closed (policy-center scaled to 0 → call denied with
  *"policy-center unavailable … denying (fail-closed)"*, audited, then
  restored); expiry-denies (TTL temporarily 30 s → pending approval expired
  and the re-call denied; TTL restored to 3600 and rollout verified).
  Post-run state verified: policy-center 1/1, TTL 3600, acceptance instance
  + SA + Role/RoleBinding deleted.
  **Drive iterations disclosed (environment/config seams, not service
  defects):** the in-pod driver needed the mcp 2.x SDK API (the runtime
  image ships `httpx2`, not dev-only `httpx`); per-run idempotency keys were
  required because approval records are durable across runs; the first
  grant attempt hit `rbac_denied` on `luban-config` (default SA — fixed with
  the scoped Role above, incidentally demonstrating the RBAC-source-of-truth
  invariant live), then `cluster_unreachable` (registry-key mismatch — fixed
  by the env override above). No policy-center code or configuration changed
  for the acceptance beyond the temporary, restored TTL churn. The drive
  script + evidence records committed as `4d15ec38` and pushed to origin
  after an operator-approved L3 deep security review — no findings. **No
  SPEC-089 open item remains.**
- 2027-01-01: **Final close-out code & doc review — ship-as-is, remediations
  landed.** An independent review of the full development set
  (`6e3bbdd0^..483085c6`, 14 commits) re-verified the evidence live:
  policy-center suite 120 passed, three-engine harness 169/42/25, governance
  sha256 pins recomputed against baseline `7ed0cffb` (tool-gateway engine
  byte-identical; platform-gateway A-1-only; evaluation core hash-identical),
  all five bundle copies byte-identical and additive-only, schemas matched to
  the route models field-for-field, version lockstep and tag verified.
  Verdict: no Critical/Major; three Minor + two Nit, all remediated:
  (1) stale present-tense "dependency still open" wording corrected in
  `docs/guides/configuration-reference.md`, `delivery-roadmap.md`, and the
  release-notes index (the dated release-note bodies keep their historical
  wording); (2) the drive script's Keycloak refresh-token exchange (and the
  ROPC call) moved from curl argv to stdin (`--data-binary @-`) — the
  original acceptance run had passed the dev-only refresh token via argv on
  the local host (bounded exposure, disclosed here); the changelog claim
  above was narrowed to the human decide token, which always travelled via
  stdin; (3) restore flags now clear only after the restore commands succeed
  (a failed restore under `set -e` previously escaped the cleanup trap);
  (4) the TTL restore captures and restores the pre-churn value instead of
  hardcoding 3600; (5) the shared-contracts README's "with a `version` bump"
  wording aligned with the A-1 remediation (format `version: 1` unchanged).
  **Re-verification found one more drive-script race (runs 7–8, disclosed):**
  after the TTL-churn rollout restart, the first expiry call can race
  policy-center startup and receive the *correct* fail-closed startup deny
  (run 6 had won the race by timing); the second call then legitimately
  created a pending approval. Fixed with a `wait_pc_serving` probe of the
  real evaluate route after every restore/restart, plus tightened
  deny/expiry assertions (a `denied_reason` is now required — no vacuous
  passes on error envelopes). The remediated drive re-ran fully green:
  11/11 assertions, exit 0 (log `.s5-acceptance-drive9.log`); post-run state
  verified (policy-center 1/1, TTL 3600, instance + RBAC torn down);
  `make docs-check` PASS. No service code changed — every finding was doc
  accuracy or drive-script hygiene; the startup deny itself re-proved the
  fail-closed posture live.
