# Spike: Policy-Center Approval UX — the Portal Inbox for SPEC-089 Approvals (SPEC-090 candidate)

Status: promoted — drafted and **approved** as [SPEC-090](../specs/SPEC-090-policy-approvals-inbox/spec.md) 2027-01-02 (OQ-1…OQ-6 ratified by the operator 2027-01-01, all recommendations accepted; OQ-7 target **v0.72.0** pinned at approval). This memo is now the historical spike record; the spec is the living document.
Date: 2027-01-01
Roadmap home: SPEC-089 deferred items — "portal approval UX" (the tenth product's operator story)
Verified against: HEAD `03750373`, policy-center as delivered v0.71.0 (SPEC-089 closed, S5 joint live acceptance green)

## 1. Question

SPEC-089 shipped the policy-center approval lifecycle — create (machine,
idempotency-deduped), look-up (machine, lazy expiry reconcile), decide
(human OIDC JWT via JWKS, claim-once, `decided_by_roles` + self-approval
rules, truthful 409 `already_resolved`). But the **only way an approver can
see or decide a pending approval today is a raw HTTP call** — the S5
acceptance drive did exactly that with curl and a hand-minted human token.
The portal has zero visibility into policy-center approvals.

What is the smallest decision-complete slice that gives designated
approvers a portal inbox (pending + history) and approve/deny for
policy-center approvals, without touching any delivered SPEC-089 client
contract or the cluster-network-only posture?

## 2. Findings — verified current state

- **The portal inbox machinery exists, but for a different resource.**
  SPEC-031/087 delivered `ApprovalsView.tsx` + `useApprovalsInbox`
  (pending / history / historyTotal / refresh / decide, polling) backed by
  `GET /api/v1/approvals/inbox?historyLimit&historyOffset` on
  platform-gateway, which proxies the **agent-service confirmation inbox**
  (SPEC-020 HITL parked confirmations). Policy-center approvals are a
  distinct resource with a distinct authority — the existing inbox cannot
  simply absorb them, but its UI patterns, pagination conventions
  (SPEC-036 R-4: history paginated, pending always-complete), and
  race-handling UX (SPEC-087 `already_resolved`) are directly reusable.
- **policy-center has no list endpoint and no store list method.** Routes
  are exactly `POST /approvals`, `GET /approvals/{approval_id}`,
  `POST /approvals/{approval_id}/decision`. The `ApprovalStore` protocol
  (`services/approvals.py`) offers `create / get / claim_decision /
  claim_expired / expire_stale_pending / is_ready` — both the InMemory and
  Postgres backends need an additive list capability.
- **policy-center is cluster-network-only, permanently.** R-5 acceptance:
  no public ingress/HTTPRoute; NetworkPolicy `policy-center-ingress`
  admits same-namespace pods on 8000. The portal therefore cannot call it
  directly — a platform-gateway proxy is the only house-consistent path.
  platform-gateway runs in the same namespace, so the existing
  NetworkPolicy already admits it; **no policy widening is needed**.
- **The identity path lines up exactly.** The portal's own platform JWT
  (issuer `luban-identity-broker`, audience `platform-gateway`,
  `authentication_source=oidc`, no `act`) is precisely what
  `require_human_identity` verifies on the decide route via JWKS. The
  gateway already parses the caller's `Authorization` header
  (`resolve_request_identity`) and already forwards bearers upstream
  (`agent_client._headers`). So the proxy can forward the caller's bearer
  **unchanged** and let policy-center remain the sole verifier — no new
  credential plane, no trust delegation, and the approver principal on
  decide stays the real verified human (self-approval rules keep working).
- **The gateway proxy pattern is established.** SPEC-019 R-4 transparency
  proxies: `tool_gateway_url` / `skills_hub_url` knobs, **empty URL =
  proxy disabled (503)**, upstream 4xx pass-through, transport/5xx → 502
  ("an outage can never masquerade as an empty inbox" — the existing
  `approvals_inbox` proxy docstring). A `policy_center_url` knob follows
  the same additive shape. Today platform-gateway has **no** policy-center
  configuration at all.
- **The policy gate has a direct precedent.** The SPEC-031 inbox route
  enforces `approvals:list`, granted by bundle rule
  `allow-approvers-approvals-list` to `approver` / `platform-admin` only
  (the roles that may actually decide). The rule comment ties the action
  to the confirmation inbox specifically — reusing it for a second
  resource would blur the vocabulary (see OQ-2).
- **The wire contract is tight.** `approval.schema.json` is
  `additionalProperties: false` and the S5 client's pydantic model is
  `extra="forbid"` — any field added to an approval object breaks the
  client and denies held calls. A list response must therefore be a **new
  envelope schema** whose items serialize exactly the delivered approval
  field set (`serialize(record)` already guarantees this).
- **Expiry is TTL-as-authority.** `expire_stale_pending()` exists and
  look-up lazily reconciles; a list endpoint must reconcile too, or the
  pending queue would show stale pendings the decide route would reject.
- **Approvals are metadata-only by construction.** The record carries
  `requested_by`, `tool`, `target`, `reason`, `policy_matched_rule` — no
  session or transcript reference exists in the schema. Portal cards can
  render who/what/where/why, but cannot deep-link to the requesting
  session (consistent with the SPEC-030 Q-1 metadata-only posture).

## 3. Options weighed

| Option | Shape | Cost | Verdict |
|---|---|---|---|
| A. Merge into the SPEC-031 inbox | agent-service aggregates policy-center approvals into its confirmation inbox | Medium | Rejected — makes agent-service a policy-center client, crosses the product boundary, conflates two resources with two authorities, and puts a machine credential in the agent service |
| B. Additive list + gateway proxy + portal view | policy-center `GET /approvals` (human-authenticated) + store list methods; platform-gateway proxy routes forwarding the caller's bearer; portal view reusing SPEC-031 patterns | Medium | **Recommended** — every piece follows a delivered precedent; zero change to the S5 client contract; policy-center stays the sole approval authority |
| C. Expose policy-center to the portal directly | new ingress/HTTPRoute or portal-side cluster access | Small | Rejected — violates the permanent R-5 cluster-network-only posture |

## 4. Recommended shape (SPEC-090 candidate)

### R-1 policy-center list endpoint (additive, human-authenticated)

`GET /approvals` behind `require_human_identity` (the same JWKS dependency
as decide — the machine token is never accepted). Response: a new
versioned envelope schema in the decision-contract family
(`approval-inbox.schema.json`), mirroring the SPEC-031 inbox shape:
`pending` (always-complete), `history` (paginated, `history_limit` 1–50
default 10, `history_offset`), `history_total`. Items serialize exactly the
`approval.schema.json` field set via the existing `serialize()`. The route
runs the expiry sweep first so the queue is truthful. Fail-closed mapping
unchanged: 401 before store access, 503 degraded store — never an empty
inbox on outage. Audit `policy_center_approvals_listed` with the verified
human principal.

### R-2 store list capability (additive protocol methods)

`ApprovalStore` gains list methods (pending + paginated history, newest
first); implemented in both InMemory and Postgres backends. No change to
any existing method, the claim-once semantics, or the TTL authority.

### R-3 platform-gateway proxy (SPEC-019 R-4 pattern)

New knob `PLATFORM_GATEWAY_POLICY_CENTER_URL` (empty = routes answer 503
"not configured"). Routes:

- `GET /api/v1/policy-approvals/inbox` — `enforce_policy` gate, then proxy
  to policy-center `GET /approvals` **forwarding the caller's bearer
  unchanged**; pagination params forward verbatim.
- `POST /api/v1/policy-approvals/{approval_id}/decision` — same gate
  posture, body `{decision, reason}` forwards verbatim; policy-center
  remains the authority on decider roles, self-approval, claim-once, and
  the truthful 409.

Upstream 4xx passes through unchanged (including the 409
`already_resolved` detail); transport failures and 5xx map to 502.
`log_event` on both routes mirrors `approvals_inbox_listed`. Deployment:
dev-k8s `platform-runtime-config` gains
`PLATFORM_GATEWAY_POLICY_CENTER_URL=http://policy-center:8000`; the
existing same-namespace NetworkPolicy already admits the gateway.

### R-4 bundle rules (additive, lockstep)

New actions `policy_approvals:list` and `policy_approvals:decide` granted
to `approver` / `platform-admin` (the same grantees as `approvals:list`),
with `policy-scenarios.yaml` coverage; ride `make sync-policy` across the
five bundle copies and the GitOps overlay. policy-center's
`decided_by_roles` bundle semantics are untouched — the gateway grant is
defense-in-depth, not a second authority.

### R-5 portal view (reuse, not rebuild)

A "Policy approvals" view reusing the SPEC-031 inbox patterns: the
hook/polling shape, pending + paginated history, approve/deny with reason,
the SPEC-087 race UX (a 409 renders the winner's truthful outcome, never a
false expired). Cards are metadata-only: requester, tool, target,
reason, matched rule, TTL countdown. Nav entry appears only for roles
holding the new actions (same pattern as the existing approver inbox).

### R-6 governance

No delivered SPEC-089 behavior changes: create/get/decide wire shapes,
the machine-auth boundary, and the client contract are untouched; the
list route and envelope schema are purely additive. platform-gateway
diff-pin governance re-baselines per the house rule (the proxy is
additive-only, verified by the pin diff). Tests: store list parity across
backends, route auth/fail-closed matrix, proxy pass-through matrix, bundle
scenario coverage, portal component tests.

## 5. Open questions — ratified 2027-01-01

All six recommendations below were ratified by the operator on
2027-01-01 ("Ratify all six"); they are binding on the spec draft.

- **OQ-1 — separate view vs merged inbox.** Recommend a **separate
  "Policy approvals" view**: different resource, different authority,
  different card fields; merging would confuse agent-session confirmations
  with policy-center approvals. Component reuse keeps the cost low.
- **OQ-2 — action vocabulary.** Recommend **new additive actions**
  (`policy_approvals:list`, `policy_approvals:decide`) over reusing
  `approvals:list`: the existing rule's comment binds that action to the
  confirmation inbox, and honest vocabularies keep the live policy matrix
  and audit trail legible. Same grantees either way.
- **OQ-3 — list/decide authentication through the proxy.** Recommend
  **forwarding the caller's human bearer unchanged** (policy-center
  verifies via JWKS) over the agent-service pattern (machine credential +
  `X-User-ID`): no new credential, no trust delegation, and the
  self-approval check keeps seeing the real verified principal.
- **OQ-4 — decide in this slice?** Recommend **yes** — an inbox without
  approve/deny is a read-only tease, and the decide route already exists;
  the proxy adds only forwarding + gate. Read-only-first remains the
  fallback if the operator wants a smaller slice.
- **OQ-5 — requester context on cards.** Recommend **metadata-only** (the
  delivered schema field set). Adding a session/transcript reference is a
  contract revision against `additionalProperties: false` + the client's
  `extra="forbid"` — defer to a future slice if operators ask for it.
- **OQ-6 — notifications.** Recommend **out of scope**: polling matches
  the SPEC-031 inbox; notification channels are a separately deferred
  SPEC-089 item and deserve their own slice.

## 6. Explicitly out of scope

Machine-identity plane (identity-broker client credentials), Plane-1 MCP
ingestion wiring, `allow_with_conditions`, notification channels, any
snd/prd or GitOps posture change beyond the additive bundle sync, and any
change to the `luban-ci-mcp` client repo.

## Changelog

- 2027-01-01 — spike authored against HEAD `03750373` (SPEC-089 closed at
  v0.71.0); recommendations pending operator ratification of OQ-1…OQ-6.
- 2027-01-01 — operator ratified all six recommendations (OQ-1…OQ-6);
  the recommended shape in §4 is the ratified candidate. Spec drafting,
  approval, and implementation remain separate gates.
- 2027-01-02 — promoted to [SPEC-090](../specs/SPEC-090-policy-approvals-inbox/spec.md)
  (`draft`); the ratified resolutions are recorded in the spec's Open
  Questions, with OQ-7 (target version, recommended v0.72.0) the only
  question blocking approval. Approval and implementation remain separate
  gates.
- 2027-01-02 — SPEC-090 **approved** at operator direction: OQ-7 resolved
  as recommended (target v0.72.0 pinned); the binding plan/tasks triad is
  authored. Implementation authorized to *begin*; commit/push, version
  bump, release, and deployment remain separate gates.