# SPEC-090: Policy-Center Approval Inbox — the Portal Operator Surface for SPEC-089 Approvals

## Status

- status: `delivered`
- owner: chi
- created: 2027-01-02
- approved: 2027-01-02 — OQ-7 resolved at operator decision (target
  **v0.72.0** pinned; OQ-1…OQ-6 already carried dated ratifications from
  the spike memo). The binding [plan](plan.md) / [tasks](tasks.md)
  authorize implementation to *begin*; commit/push, version bump, release,
  and deployment remain separate gates.
- delivered: 2027-01-02 as **v0.72.0** — all six requirements landed in one
  additive `feat(spec-090)` commit (`f9555a3c`): policy-center human-auth
  `GET /approvals` + the `approval-inbox` envelope + store list methods
  (R-1/R-2), the platform-gateway bearer-forwarding proxy + knob (R-3),
  additive `policy_approvals:list`/`decide` bundle rules synced byte-identical
  to all copies (R-4), the distinct portal "Policy approvals" view + role-gated
  nav (R-5), and additive-only governance with the diff-pin re-baseline +
  dev-k8s knob (R-6). An 11-test RTL UI pass rendered the real view/hook and
  caught + fixed a latent antd v6 `Space` deprecation. policy-center **134**,
  platform-gateway **573**, portal **639**; root `make verify` exit 0.
  Released as **v0.72.0** and deployed to dev-k8s (`0.72.0-dev-k8s-69efa950`);
  the live browser walkthrough passed 2027-01-02 (see the Changelog).
- release slice: R5 control-plane remainder — the operator surface for the
  tenth product; target **v0.72.0**, pinned on approval
- related ADRs: none required — contract-first; the decision-contract family
  already exists (`approval`, SPEC-089) and this spec adds one versioned
  envelope schema plus additive bundle rules
- promoted from: [Policy-center approval UX
  spike](../../workspace/policy-center-approval-ux-spike.md) (2027-01-01) —
  OQ-1…OQ-6 ratified by the operator the same day, all recommendations
  accepted; the ratified shape is the design basis of this draft
- lineage: [SPEC-089](../SPEC-089-policy-center-service/spec.md) (policy-center
  v0.71.0, delivered — its Non-Goal "portal approval UX" is exactly this
  slice); [SPEC-031](../SPEC-031-approval-inbox-persistent-confirmation/spec.md)
  (the confirmation
  inbox UI/hook/pagination patterns reused here);
  [SPEC-087](../SPEC-087-approval-lifecycle-consistency/spec.md) (the truthful
  409 `already_resolved` race posture mirrored here);
  [SPEC-019](../SPEC-019-portal-transparency-navigation/spec.md) R-4 (the
  gateway additive-proxy pattern: empty URL = disabled 503)

> **Approved 2027-01-02:** the operator directed the approval gate with
> OQ-7 resolved as recommended — target **v0.72.0** pinned (`draft →
> approved`; OQ-1…OQ-6 carry their 2027-01-01 spike ratifications). The
> binding [plan](plan.md) / [tasks](tasks.md) authorize implementation to
> *begin*. Commit/push, version bump, release, and deployment remain
> separate gates.

## Summary

Give designated approvers a portal inbox (pending + paginated history) and
approve/deny for **policy-center approvals** — the SPEC-089 resource whose
only decision surface today is a raw HTTP call with a hand-minted human JWT.
The slice is purely additive: a human-authenticated `GET /approvals` list
endpoint + store list methods in policy-center, two platform-gateway proxy
routes forwarding the caller's bearer unchanged, two additive bundle actions,
a new inbox envelope schema, and a portal view reusing the SPEC-031/087
patterns. **Zero change** to any delivered SPEC-089 wire contract, the S5
client (`luban-ci-mcp`), or the cluster-network-only posture.

## Motivation

- **The tenth product has no operator story.** SPEC-089 delivered the full
  approval lifecycle (create/get/decide, claim-once, TTL-as-authority,
  truthful 409), but the S5 joint live acceptance drove decisions with curl
  and a hand-minted token — an approver cannot see or decide a pending
  policy-center approval from the portal at all. The spec's own Non-Goals
  named "portal approval UX" as the deferred counterpart; this is that slice.
- **Every seam to mirror is delivered and field-soaked.** The SPEC-031
  approver inbox (view + hook + polling + pagination), the SPEC-019 R-4
  gateway proxy pattern (`tool_gateway_url`/`skills_hub_url`, empty URL =
  503), the `approvals:list` bundle-grant precedent (approver /
  platform-admin only), and the SPEC-087 race UX (`already_resolved` renders
  the winner's truthful outcome) all ship in v0.71.0's tree.
- **The identity path lines up exactly.** The portal's own platform JWT
  (issuer `luban-identity-broker`, audience `platform-gateway`,
  `authentication_source=oidc`, no `act`) is precisely what policy-center's
  `require_human_identity` verifies via JWKS on the decide route — a gateway
  proxy can forward the caller's bearer unchanged, keeping policy-center the
  sole verifier and the self-approval rules bound to the real principal.
- **The spike's recon fixed the gaps.** policy-center has no list endpoint;
  the `ApprovalStore` protocol has no list method; platform-gateway has no
  policy-center configuration at all. All three are additive.

## Requirements

Each requirement is stable once the spec is `approved` and carries testable
acceptance criteria.

### R-1: policy-center list endpoint — `GET /approvals` (human-authenticated)

A single new route listing the caller-visible approval queue, authenticated
by the **same** `require_human_identity` JWKS dependency as decide (the
machine token is never accepted), and serialized as a new versioned envelope
whose items are exactly the delivered `approval.schema.json` field set.

Acceptance criteria:

- `GET /approvals` returns `200` with the envelope
  `{"pending": [...], "history": [...], "history_total": N}`; pending is
  always-complete; history is paginated via `history_limit` (1–50, default
  10) and `history_offset` (default 0), newest first — the SPEC-036 R-4
  conventions
- envelope items serialize via the existing `serialize(record)` — byte-for-byte
  the delivered approval field set (`additionalProperties: false` and the
  client's `extra="forbid"` are untouched); the envelope itself ships as a
  new versioned schema `approval-inbox.schema.json` in the decision-contract
  family
- the route runs the expiry sweep (`expire_stale_pending`) before listing,
  so a past-TTL pending never appears in the queue (TTL-as-authority stays
  the only expiry source); the lazy reconcile on get/decide is unchanged
- the machine bearer is rejected with 401 before any store access; a missing
  or invalid human JWT is rejected the same way; a degraded store or bundle
  answers the existing 503 `{"status": "degraded", ...}` shapes — never an
  empty inbox masquerading as success
- audit: `policy_center_approvals_listed` logged with the verified human
  principal, pending/history counts, and `x-request-id`

### R-2: `ApprovalStore` list capability (additive protocol methods)

Both backends gain list methods behind the existing protocol; no existing
method, the claim-once semantics, or the TTL authority change.

Acceptance criteria:

- the `ApprovalStore` protocol gains list-pending and list-history
  (limit/offset + total count) methods; InMemory and Postgres implement
  them with parity (an ordered, deterministic result set)
- the Postgres implementation reads through the existing connection/health
  plumbing and maps failures to `ApprovalStoreUnavailable` (the route's 503
  path); no schema migration is required — the list reads the delivered
  `approvals` table
- behavior-parity tests cover both backends: pending excludes settled and
  past-TTL records, history pagination math (`history_total` vs page size),
  and ordering

### R-3: platform-gateway proxy (SPEC-019 R-4 pattern)

Two additive gateway routes proxy the portal to policy-center, forwarding
the caller's human bearer **unchanged** (policy-center stays the sole
verifier; the gateway adds no identity of its own).

Acceptance criteria:

- new knob `PLATFORM_GATEWAY_POLICY_CENTER_URL` (default empty): empty URL =
  both proxy routes answer 503 "policy center not configured" — the
  delivered `tool_gateway_url` posture
- `GET /api/v1/policy-approvals/inbox` — `resolve_request_identity` →
  `enforce_policy(..., policy_approvals:list, ...)` → proxy to policy-center
  `GET /approvals` with the caller's `Authorization` header forwarded
  verbatim; `historyLimit`/`historyOffset` forward as
  `history_limit`/`history_offset`
- `POST /api/v1/policy-approvals/{approval_id}/decision` — same identity +
  gate posture with `policy_approvals:decide`; body `{decision, reason}`
  forwards verbatim; policy-center remains the authority on decider roles
  (`decided_by_roles`), self-approval, claim-once, and expiry
- upstream 4xx passes through unchanged — including the 409
  `already_resolved` detail (winner's status/approver/decided_at) and the
  403 decider-forbidden reason; transport failures and upstream 5xx map to
  502 ("an outage can never masquerade as an empty inbox")
- audit: `log_event` on both routes mirroring `approvals_inbox_listed`
  (counts, principal, roles, request id); decisions additionally log the
  approval id and outcome
- deployment: dev-k8s `platform-runtime-config` gains
  `PLATFORM_GATEWAY_POLICY_CENTER_URL=http://policy-center:8000`; the
  existing same-namespace NetworkPolicy `policy-center-ingress` already
  admits the gateway — **no NetworkPolicy widening, no new ingress**

### R-4: bundle rules — `policy_approvals:list` / `policy_approvals:decide`

Two new actions in the canonical bundle vocabulary, granted to the same
roles that may actually decide, with scenario coverage; the live policy
matrix and audit trail stay legible (ratified OQ-2: new actions, never a
reuse of `approvals:list` which the SPEC-031 rule comment binds to the
confirmation inbox).

Acceptance criteria:

- `policy-default.yaml` gains two additive allow rules granting
  `policy_approvals:list` and `policy_approvals:decide` to `roles_any:
  ["approver", "platform-admin"]`; deny-by-default for every other role is
  unchanged
- `policy-scenarios.yaml` gains allow + deny scenarios mirroring the
  `allow-approvers-approvals-list` set (including the named `operator`
  denial pattern); `make validate-policy` / `validate-policy-scenarios`
  green
- the rules ride `make sync-policy` to all bundle copies and the dev-k8s
  GitOps overlay byte-identically (additive-only diff)
- platform-gateway's action constants and the portal's nav gating consume
  the new actions; no delivered action's grants change

### R-5: portal view — "Policy approvals" (reuse, not rebuild)

A distinct portal view for policy-center approvals (ratified OQ-1), reusing
the SPEC-031 inbox patterns: hook + polling, pending always-complete,
paginated history, approve/deny with reason, and the SPEC-087 race UX.

Acceptance criteria:

- new API module hitting the two gateway proxy routes; a
  `usePolicyApprovalsInbox`-style hook with pending/history/historyTotal/
  refresh/decide and the established polling interval
- cards render the metadata-only field set (ratified OQ-5): requester, tool,
  target (project/environment/cluster), reason, matched rule, and a TTL
  countdown from `expires_at`; **no session or transcript deep-link exists
  or is fabricated**
- approve/deny sends `{decision, reason}`; a 409 `already_resolved` renders
  the winner's truthful outcome (status/approver/decided_at) and refreshes
  the inbox — never a false "expired" over an approved; a 403 renders the
  policy-center denial reason; a 502/503 renders a distinct outage state
  (never an empty inbox)
- the nav entry appears only for identities holding `policy_approvals:list`
  (the same role-gating pattern as the existing approver inbox); component
  tests cover pending render, pagination, decide success, 409 race, and
  outage states

### R-6: governance posture and compatibility

The slice is additive end to end: no delivered SPEC-089 behavior changes,
the client contract is untouched, and the gateway diff-pin governance
re-baselines per the house rule.

Acceptance criteria:

- create/get/decide wire shapes, the machine-auth boundary, `serialize()`'s
  field set, and the client's pydantic models are untouched; the new list
  route and envelope schema are the only contract additions
- the platform-gateway sha256 diff pins re-baseline with an
  **additive-only** verified diff (no delivered gateway behavior edited);
  the three-engine harness and coarse-guard tests stay green
- test matrix: store list parity (R-2), route auth/fail-closed matrix
  (R-1), proxy pass-through matrix incl. 409/403/5xx→502 (R-3), bundle
  scenario coverage (R-4), portal component tests (R-5)
- living docs on delivery: configuration-reference (new env var), operator
  guide (approver workflow), delivery-roadmap status, release notes; root
  `make verify` green at the delivery gate

## Non-Goals

- **the machine-identity plane** (identity-broker client credentials) —
  SPEC-089's permanent deferral; the proxy forwards a human bearer and needs
  no machine credential
- **Plane-1 MCP-ingestion wiring** (registration descriptor) and any
  `luban-ci-mcp` client-repo change — the client contract is frozen here
- **merging with the SPEC-031 confirmation inbox** (ratified OQ-1) — the two
  resources keep separate views, routes, and actions
- **session/transcript deep-links on approval cards** (ratified OQ-5) — a
  contract revision against `additionalProperties: false`; deferred until
  operators name the need
- **notification channels / push** (ratified OQ-6) — polling matches
  SPEC-031; channels are a separately deferred SPEC-089 item
- **`allow_with_conditions`, beyond-`tier_2` governance, decision-engine
  changes** — untouched SPEC-089 deferrals
- **any snd/prd or GitOps posture change** beyond the additive bundle sync
  and the dev-k8s proxy knob

## Impact

- products touched: `products/policy-center` (list route, store list
  methods, both backends), `products/platform-gateway` (config knob,
  policy-center proxy client module, two routes, action constants),
  `products/operator-portal/web-ui` (API module, hook, view, nav gating)
- contracts touched: `shared/shared-contracts` — new
  `schemas/approval-inbox.schema.json` (additive; the `approval` schema is
  untouched) + `policies/policy-default.yaml` / `policy-scenarios.yaml`
  additive rules and scenarios, synced to all bundle copies
- identity / policy / audit / execution safety impact: no new credential or
  trust plane — the caller's human JWT travels to policy-center unchanged
  and policy-center stays the sole verifier of decider identity; two
  additive policy actions granted to the existing decider roles; new audit
  events on both sides (`policy_center_approvals_listed`, gateway proxy
  events); no execution-path change
- deployment: dev-k8s `platform-runtime-config` gains
  `PLATFORM_GATEWAY_POLICY_CENTER_URL`; no NetworkPolicy, ingress, Secret,
  or database migration change
- living state docs to update on delivery: `docs/specs/README.md`,
  `docs/agentic-aiops-platform/delivery-roadmap.md`,
  `docs/guides/configuration-reference.md`, the operator guide's approval
  workflow, `CHANGELOG.md` / release notes

## Open Questions

OQ-1…OQ-6 were resolved by the operator's ratification of the spike memo
(2027-01-01, "Ratify all six") before drafting; per the SPEC-078 exemplar
their full text is retained with dated resolutions — the ratified set is the
design basis of this spec. OQ-7 was resolved at the approval gate; no open
question remains.

- **OQ-1 — separate view vs merged inbox.** Should policy-center approvals
  appear in their own portal view or merge into the SPEC-031 confirmation
  inbox? *Resolved (ratified 2027-01-01): a **separate "Policy approvals"
  view*** — different resource, different authority, different card fields;
  component reuse keeps the cost low.
- **OQ-2 — action vocabulary.** Reuse `approvals:list` or add new actions?
  *Resolved (ratified 2027-01-01): **new additive actions**
  `policy_approvals:list` / `policy_approvals:decide`* — the existing rule
  binds `approvals:list` to the confirmation inbox; same grantees
  (approver / platform-admin) either way.
- **OQ-3 — proxy authentication.** Forward the caller's human bearer, or
  use the agent-service pattern (machine credential + `X-User-ID`)?
  *Resolved (ratified 2027-01-01): **forward the human bearer unchanged*** —
  policy-center verifies via JWKS; no new credential, no trust delegation;
  self-approval keeps seeing the real verified principal.
- **OQ-4 — decide in this slice?** Inbox-only vs inbox + decide. *Resolved
  (ratified 2027-01-01): **decide is in scope*** — an inbox without
  approve/deny is a read-only tease; the decide route already exists, the
  proxy adds only forwarding + gate.
- **OQ-5 — requester context on cards.** Metadata-only vs a session/
  transcript reference. *Resolved (ratified 2027-01-01): **metadata-only*** —
  the delivered schema field set; a reference would be a contract revision
  against `additionalProperties: false` + the client's `extra="forbid"`.
- **OQ-6 — notifications.** Push/notification channels in this slice?
  *Resolved (ratified 2027-01-01): **out of scope*** — polling matches the
  SPEC-031 inbox; channels are a separately deferred SPEC-089 item.
- **OQ-7 — target version.** Recommendation: **v0.72.0** (the next minor
  after v0.71.0; the slice spans three products + contracts, which the
  house rules make a minor, not a patch). *Resolved (approved 2027-01-02):
  target **v0.72.0** pinned.*

## Changelog

- 2027-01-02: created as `draft`, promoted from the operator-ratified
  [policy-center approval UX spike](../../workspace/policy-center-approval-ux-spike.md)
  (OQ-1…OQ-6 ratified 2027-01-01); OQ-7 (target version) is the only open
  question blocking approval. Drafting is authorized by the ratification;
  approval, plan/tasks authoring, implementation, commit/push, version bump,
  release, and deployment remain separate gates.
- 2027-01-02: **approved** at operator direction — OQ-7 resolved as
  recommended (target **v0.72.0** pinned); `draft → approved`. The binding
  [plan](plan.md) (four stages, real source paths, per-requirement design
  and rejected alternatives) and [tasks](tasks.md) (per-R-N checklists +
  Delivery Gate) are authored and authorize implementation to *begin*.
  Commit/push, version bump, release, and deployment remain separate gates.
- 2027-01-02: **delivered as v0.72.0** — implementation authorized at approval
  ran across all four plan stages in one additive `feat(spec-090)` commit
  (`f9555a3c`, 29 files): R-1 human-authenticated `GET /approvals` +
  `approval-inbox.schema.json` envelope (items serialize the delivered
  `approval.schema.json` field set; expiry sweep before listing;
  `policy_center_approvals_listed` audit); R-2 additive
  `list_pending`/`list_history`/`count_history` on both store backends
  (deterministic newest-first, no migration); R-3 the
  `PLATFORM_GATEWAY_POLICY_CENTER_URL` knob + bearer-forwarding proxy client +
  two routes (4xx verbatim incl. the truthful 409, 5xx/transport → 502);
  R-4 additive `policy_approvals:list`/`decide` rules + scenarios synced
  byte-identical to all five copies, constants registered in
  `PROTECTED_ACTIONS`; R-5 the distinct portal "Policy approvals" view + hook
  + role-gated nav (metadata-only cards, live TTL countdown, 409/403/502·503
  states; `ApprovalsView` byte-frozen); R-6 additive-only governance — the
  tool-gateway engine pin and platform-gateway evaluation-core pin stayed
  byte-identical while the full-file pin re-baselined under SPEC-090 authority,
  dev-k8s knob wired (no NetworkPolicy widening), configuration-reference
  updated. A pre-commit RTL UI pass (11 tests) rendered the real view/hook and
  caught + fixed a latent antd v6 `Space direction→orientation` deprecation the
  mocked `App.studio` test had never exercised. policy-center **134**,
  platform-gateway **573**, portal **639** (46 files); root `make verify`
  exit 0 (SPEC-063 campaign 797 passed / 2 deselected). `tasks.md` fully
  ticked; spec index, delivery-roadmap, operator + portal guides, CHANGELOG
  0.72.0, and the release note updated. Pushed after a clean L3 deep review;
  released as **v0.72.0** (31-surface lockstep, annotated tag pushed).
- 2027-01-02: **deployed to dev-k8s + live browser walkthrough passed** —
  `make build` exit 0 (ten images at the coordinated tag
  `0.72.0-dev-k8s-69efa950`, clean tree at the release commit `69efa950`);
  `make deploy` exit 0 (all ten deployments rolled, the
  `PLATFORM_GATEWAY_POLICY_CENTER_URL=http://policy-center:8000` knob live in
  `platform-runtime-config`, gateway `/health/ready` at 0.72.0 with the
  additive bundle fingerprint matching policy-center's). Three pending
  approvals seeded via the machine-token create path (`luban-ci.register_location`,
  requester `luban-ci-mcp-s5`, target payments/snd/dev-k8s, matched rule
  `require-approval-luban-ci-mutate`). The browser walkthrough (canonical
  metasync.cc origin) passed 8/8: approver sign-in at the v0.72.0 chip, the
  role-gated "Policy approvals" nav with pending badge, three metadata-only
  cards with a live TTL countdown, one-click approve + deny (the SPEC-031
  pattern — `reason` stays an optional contract field), history attribution
  to `luban-approver` newest-first with the totals advancing 26→28, one
  pending left, and the `operator` role correctly shown no nav entry.
  Server-side evidence: `policy_approvals_inbox_listed` /
  `policy_approval_decision_proxied` (gateway) correlated by `request_id`
  with `policy_center_approvals_listed` / `policy_center_approval_decided`
  (policy-center), all under the verified human principal. Screenshots in
  `.qoder/s90-live-step*.png`.
- 2027-01-02: **post-release code & doc review — PASSED-WITH-NITS, L-1 fixed**
  (untagged polish, no version bump; `v0.72.0` stays at `69efa950`). The
  review of the full train (`f9555a3c~1..b590fee6`) confirmed: all five bundle
  copies byte-identical, the list endpoint's human-auth posture (machine
  token rejected before store access), 31-surface version lockstep, honest
  governance re-baseline (evaluation-core pin byte-identical), and doc-vs-code
  accuracy across CHANGELOG/release note/guides/index. One Low finding
  (L-1) in `policy_center_client.submit_decision`: the `approval_id` was
  interpolated unquoted into the upstream URL (a crafted `?`/`#` id could
  shift the path/query) and the response guard was `>= 400` instead of
  `!= 200` (a 3xx with an empty body under `follow_redirects=False` fell
  through to `.json()` → opaque 500). Fixed with `quote(approval_id, safe='')`
  (the `agent_client` precedent) and the `!= 200` guard; +2 regression tests
  (crafted-id quoting, 3xx → honest 502). platform-gateway suite **575**
  passed (573 + 2).
