# SPEC-090 Plan: Policy-Center Approval Inbox — the Portal Operator Surface for SPEC-089 Approvals

## Approach

Purely additive slice across four surfaces, sequenced so each stage is
independently testable before the next consumes it: (1) policy-center gains
the human-authenticated list endpoint + store list methods; (2)
shared-contracts gains the `approval-inbox` envelope schema and the two
additive bundle actions (synced to every consumer copy); (3)
platform-gateway gains the proxy knob, client module, and two routes;
(4) the portal gains the API module, hook, view, and role-gated nav entry.
Stage 5 is the governance close: diff-pin re-baseline, docs, and the
dev-k8s overlay knob. Every seam mirrors a delivered precedent named in
the spec's lineage — SPEC-031 (inbox shape/pagination), SPEC-019 R-4
(empty-URL-disabled proxy), SPEC-087 (truthful 409 race posture), SPEC-089
(human JWKS dependency, serialize(), fail-closed 503 shapes).

## Design Per Requirement

### R-1: policy-center list endpoint — `GET /approvals`

- affected files:
  `products/policy-center/src/policy_center/api/routes/approvals.py` (new
  route beside the delivered three), `products/policy-center/src/policy_center/services/approvals.py`
  (new `list_inbox(settings, store, history_limit, history_offset)` service
  function beside `lookup_approval`/`decide_approval`),
  `shared/shared-contracts/schemas/approval-inbox.schema.json` (new)
- approach: reuse `Depends(require_human_identity)` exactly as decide does —
  the machine token never reaches the route. The service calls
  `store.expire_stale_pending()` first (TTL-as-authority; same sweep the
  delivered paths use), then `store.list_pending()` and
  `store.list_history(limit, offset)`, serializing every record through the
  delivered `serialize(record)` so items are byte-for-byte the
  `approval.schema.json` field set. The envelope
  `{"pending", "history", "history_total"}` is validated against the new
  schema in tests. Query params mirror the gateway inbox conventions
  (`history_limit` 1–50 default 10, `history_offset` default 0). Error
  mapping reuses `_store()`'s 503 and adds nothing new: 401 before store
  access (dependency), 503 `{"status": "degraded", "reason":
  "approval_store_unavailable"}`. `log_event("policy_center_approvals_listed", ...)`
  with principal, counts, and request id.
- alternatives rejected: a machine-authenticated list with `X-User-ID`
  filtering (ratified OQ-3 — would add a trust delegation the platform
  doesn't need); merging the list into `/policy/evaluate` (wrong resource,
  wrong auth plane); adding fields to the envelope beyond the SPEC-031
  shape (no consumer need; keeps the schema small).

### R-2: `ApprovalStore` list capability

- affected files:
  `products/policy-center/src/policy_center/services/approvals.py` —
  the `ApprovalStore` Protocol plus `InMemoryApprovalStore` and
  `PostgresApprovalStore` implementations
- approach: two additive protocol methods — `list_pending()` returning all
  unresolved-and-unexpired records newest-first, and `list_history(limit,
  offset)` returning settled-or-expired records newest-first plus a
  `count_history()` total. InMemory filters its dict under the existing
  lock and sorts by `created_at`; Postgres issues `SELECT ... WHERE
  status = 'pending' AND expires_at > now()` / `WHERE status <> 'pending'
  ORDER BY created_at DESC LIMIT/OFFSET` plus one `COUNT(*)` through the
  existing connection plumbing, mapping failures to
  `ApprovalStoreUnavailable`. No migration: the delivered `approvals` table
  already carries every column (status, created_at, expires_at).
- alternatives rejected: a cursor-based pagination scheme (the SPEC-036 R-4
  offset convention is what the portal already speaks); lazy per-row expiry
  filtering at the route (the sweep-first ordering is the delivered
  TTL-as-authority posture and keeps the count truthful).

### R-3: platform-gateway proxy

- affected files:
  `products/platform-gateway/src/platform_gateway/core/config.py` (new
  `policy_center_url: str = ""` field + `PLATFORM_GATEWAY_POLICY_CENTER_URL`
  env mapping, beside `tool_gateway_url`), a new
  `products/platform-gateway/src/platform_gateway/services/policy_center_client.py`
  (bounded httpx client: `_base_url()` 503-when-empty exactly like
  `tool_gateway_client.py`; `fetch_inbox(...)` and `decide(...)` forwarding
  the caller's `Authorization` header verbatim plus `x-request-id`), a new
  `products/platform-gateway/src/platform_gateway/api/routes/policy_approvals.py`
  (two routes mirroring `routes/approvals.py`: `resolve_request_id` →
  `resolve_request_identity` → `enforce_policy(..., ACTION_POLICY_APPROVALS_LIST /
  _DECIDE, ...)` → client call → `log_event`), wired in
  `products/platform-gateway/src/platform_gateway/api/router.py`
- approach: the client raises through the delivered pass-through matrix —
  upstream 4xx re-raised with the upstream body preserved (the 409
  `already_resolved` detail and the 403 reason must survive verbatim),
  transport errors and 5xx mapped to 502. The decision body forwards
  verbatim (`{decision, reason}`); the gateway adds no identity of its own
  beyond the forwarded bearer. Audit events mirror
  `approvals_inbox_listed` (counts, principal, roles) and add a
  `policy_approval_decision_proxied` event with approval id + outcome.
- alternatives rejected: gateway-side JWT re-issuance or a machine
  credential + `X-User-ID` (ratified OQ-3 — policy-center stays the sole
  verifier); proxying create/get too (no portal consumer; keep the surface
  minimal); a generic pass-through proxy (house posture is explicit typed
  routes with per-route policy gates).

### R-4: bundle rules — `policy_approvals:list` / `policy_approvals:decide`

- affected files:
  `shared/shared-contracts/policies/policy-default.yaml` (two additive allow
  rules modeled on `allow-approvers-approvals-list`, `roles_any:
  ["approver", "platform-admin"]`),
  `shared/shared-contracts/policies/policy-scenarios.yaml` (allow + deny
  scenarios mirroring the existing approvals-list set, including the named
  `operator` denial), then `make sync-policy` to every consumer copy
  (including `shared/platform-ops/gitops/dev-k8s/base/shared/policy.yaml`)
- approach: new rule ids `allow-approvers-policy-approvals-list` /
  `-decide`, priority matching the sibling rule; `ACTION_POLICY_APPROVALS_LIST`
  and `ACTION_POLICY_APPROVALS_DECIDE` constants added to
  `products/platform-gateway/src/platform_gateway/services/policy_engine.py`
  beside `ACTION_APPROVALS_LIST`. `make validate-policy` and
  `validate-policy-scenarios` (three-engine harness) must stay green.
- alternatives rejected: reusing `approvals:list` (ratified OQ-2 — the
  delivered rule comment binds it to the confirmation inbox; honest
  vocabularies keep the live policy matrix legible); granting the actions
  to `developer` (the SPEC-031 posture deliberately restricts inbox
  visibility to actual deciders).

### R-5: portal view — "Policy approvals"

- affected files: new
  `products/operator-portal/web-ui/app/src/api/policyApprovals.ts` (typed
  fetchers for the two proxy routes, mirroring `src/api/approvals.ts`), new
  `products/operator-portal/web-ui/app/src/views/control/PolicyApprovalsView.tsx`
  (view + `usePolicyApprovalsInbox` hook modeled on `ApprovalsView.tsx`:
  polling, refresh, decide), edits to
  `products/operator-portal/web-ui/app/src/App.tsx` (nav entry + view
  switch, gated by the existing `APPROVAL_DECIDER_ROLES` set in
  `src/roles.ts` — the same client-side mirror pattern as the approvals
  entry, gateway re-enforces), and bespoke styles in
  `products/operator-portal/web-ui/app/src/theme/global.css` anchored with
  a `(SPEC-090 R-5)` comment per the portal convention
- approach: cards render only the delivered schema fields — requester,
  tool, target, reason, matched rule, and a TTL countdown computed from
  `expires_at` (ratified OQ-5: no session deep-link exists or is
  fabricated). Decide sends `{decision, reason}`; a 409 renders the
  winner's truthful outcome (status/approver/decided_at) and triggers a
  refresh (the SPEC-087 UX); a 403 renders the policy-center denial
  reason; 502/503 render a distinct outage alert — never an empty inbox.
  Component tests use the delivered vitest patterns.
- alternatives rejected: extending `ApprovalsView` with a second resource
  tab (ratified OQ-1 — two authorities, two views; the existing view stays
  byte-frozen); optimistic local state on decide (the claim-once authority
  is server-side; the UI must render the server's truthful outcome).

### R-6: governance posture and compatibility

- affected files: the SPEC-089 diff-pin baseline documents/tests
  (platform-gateway sha256 pins re-baselined with an additive-only verified
  diff), `docs/guides/configuration-reference.md` (new env var row),
  `docs/agentic-aiops-platform/delivery-roadmap.md`, operator guide
  approval-workflow section, `CHANGELOG.md`, spec index row
- approach: the pin re-baseline follows the SPEC-089 A-1 precedent — the
  new gateway diff must show only the additive knob/client/routes/
  constants; delivered files in the pin set (policy engine evaluation,
  existing routes) stay byte-identical. The three-engine harness and
  coarse-guard tests run unchanged. Root `make verify` is the delivery
  gate.
- alternatives rejected: treating the proxy as a delivered-behavior change
  requiring an ADR (it follows the ratified SPEC-019 R-4 pattern exactly;
  no architectural decision remains).

## Sequencing And Dependencies

1. **Stage 1 — contracts + policy-center** (R-4 schema/bundle parts + R-2 +
   R-1): envelope schema, bundle rules + scenarios + `make sync-policy`,
   store list methods, list route. Depends on nothing; testable standalone
   (policy-center suite is self-contained).
2. **Stage 2 — platform-gateway proxy** (R-3 + R-4 gateway constants):
   knob, client module, two routes, router wiring. Depends on Stage 1's
   contract shapes (envelope + action names).
3. **Stage 3 — portal** (R-5): API module, hook, view, nav, styles.
   Depends on Stage 2's route paths; can be developed against the typed
   envelope before the gateway is live.
4. **Stage 4 — governance + deploy close** (R-6): diff-pin re-baseline,
   dev-k8s overlay knob
   (`shared/platform-ops/gitops/dev-k8s/base/platform-gateway/runtime-config.env`
   gains `PLATFORM_GATEWAY_POLICY_CENTER_URL=http://policy-center:8000`),
   living docs, root `make verify`.

Commit/push, version bump (target **v0.72.0**), release, and deployment
remain separate operator gates.

## Test Strategy

- unit tests: policy-center — store list parity across both backends
  (pending excludes settled/past-TTL, history pagination math, ordering,
  `history_total`), list route auth matrix (machine token 401, no token
  401, valid human 200, degraded store 503, sweep-before-list proof);
  platform-gateway — proxy client pass-through matrix (4xx verbatim incl.
  409 detail, 5xx→502, transport→502, empty URL→503), route policy-gate
  matrix (allow/deny per role), forwarded-bearer assertion (the upstream
  request carries the caller's Authorization header unchanged); portal —
  vitest component tests (pending render, TTL countdown, pagination,
  decide success, 409 race render + refresh, 403 reason, outage state,
  nav gating)
- contract tests: `approval-inbox.schema.json` validated against route
  output; the delivered `approval.schema.json` diff-pinned unchanged;
  envelope items field-for-field equal to `serialize()` output
- integration / overlay validation: `make validate-policy` +
  `validate-policy-scenarios` (three engines) with the new scenarios;
  `make overlays` renders the dev-k8s knob; bundle copies byte-identical
  after `make sync-policy`; root `make verify` at the delivery gate; live
  dev-k8s validation post-deploy (mint a human token as in the S5 drive,
  create an approval via the machine path, see it in the portal inbox,
  decide it, observe the truthful outcome + audit events)

## Rollout And Migration

- deployment/configuration: one new dev-k8s ConfigMap entry
  (`PLATFORM_GATEWAY_POLICY_CENTER_URL`); no Secret, no database
  migration, no NetworkPolicy change (the same-namespace
  `policy-center-ingress` already admits the gateway), no new ingress
- backward compatibility: every addition is knob-gated or route-additive —
  with the URL empty the gateway answers 503 "not configured" and all
  delivered behavior is byte-identical; the S5 client sees no change on any
  route it calls; bundle changes are additive allow rules for existing
  decider roles only
- rollback: revert the commit set; or operationally, clear
  `PLATFORM_GATEWAY_POLICY_CENTER_URL` (proxy disables to 503) and/or
  disable the two bundle rules — degradation removes visibility only, never
  grants or denies anything the delivered paths decide
