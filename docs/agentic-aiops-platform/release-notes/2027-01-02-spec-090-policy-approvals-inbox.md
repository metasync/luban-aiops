# SPEC-090 — Policy-Center Approval Inbox: The Portal Operator Surface for SPEC-089 Approvals

**Release:** v0.72.0 (minor) — delivered 2027-01-02
**Spec:** [SPEC-090](../../specs/SPEC-090-policy-approvals-inbox/spec.md)
(approved 2027-01-02, OQ-7 target version resolved at operator decision;
OQ-1..OQ-6 carried dated ratifications from the approval-UX spike)

## What shipped

The operator counterpart to SPEC-089's approval lifecycle: designated
approvers can now **see and decide** a pending policy-center approval from
the portal, instead of a raw HTTP call with a hand-minted human JWT. The
slice is purely additive across three products + contracts — a
human-authenticated list endpoint and store list methods in policy-center,
two platform-gateway proxy routes, two additive bundle actions, a new inbox
envelope schema, and a distinct portal view reusing the SPEC-031/087 inbox
patterns. **Zero change** to any delivered SPEC-089 wire contract, the S5
client (`luban-ci-mcp`), or the cluster-network-only posture.

### The list endpoint + store capability (R-1/R-2)

`GET /approvals` is authenticated by the **same** `require_human_identity`
JWKS dependency as decide — the machine token is rejected 401 before any
store access. It returns the new versioned `approval-inbox.schema.json`
envelope `{"pending": [...], "history": [...], "history_total": N}`: pending
always-complete, history paginated (`history_limit` 1–50 default 10,
`history_offset`, newest first — the SPEC-036 R-4 conventions). Items
serialize via the existing `serialize(record)`, byte-for-byte the delivered
approval field set (`additionalProperties: false` and the client's
`extra="forbid"` untouched). The route runs the expiry sweep before listing,
so a past-TTL pending never appears (TTL-as-authority stays the only expiry
source). The `ApprovalStore` protocol gains `list_pending`/`list_history`/
`count_history`, implemented with parity in the InMemory and Postgres
backends — no schema migration; a Postgres failure maps to the fail-closed
503 path, never an empty inbox masquerading as success. New
`policy_center_approvals_listed` audit event.

### The gateway proxy (R-3)

New `PLATFORM_GATEWAY_POLICY_CENTER_URL` knob (default empty = both routes
fail closed 503, the delivered `tool_gateway_url` posture).
`GET /api/v1/policy-approvals/inbox` and
`POST /api/v1/policy-approvals/{approval_id}/decision` resolve identity,
enforce the new policy actions, then proxy to policy-center forwarding the
caller's `Authorization` header **verbatim** — policy-center stays the sole
verifier of decider identity, and self-approval keeps seeing the real
verified principal (no new credential, no trust delegation). Upstream 4xx
passes through unchanged, including the 409 `already_resolved` detail
(winner's status/approver/decided_at) and the 403 decider-forbidden reason;
transport failures and upstream 5xx map to 502. dev-k8s
`platform-runtime-config` gains the knob; the existing same-namespace
NetworkPolicy already admits the gateway — no NetworkPolicy widening, no new
ingress.

### Bundle actions + portal view (R-4/R-5)

Two additive allow rules grant `policy_approvals:list` /
`policy_approvals:decide` to `approver` and `platform-admin` (new actions,
never a reuse of `approvals:list`, which the SPEC-031 rule binds to the
confirmation inbox); deny-by-default for every other role is unchanged.
Allow + deny scenarios (incl. the named `operator` denial) ride
`make sync-policy` byte-identically to all bundle copies and the dev-k8s
overlay. A distinct portal **"Policy approvals"** view (Control section,
decider roles only) reuses the SPEC-031 inbox patterns: hook + polling,
pending always-complete, paginated history, approve/deny with reason, a TTL
countdown from `expires_at`, and the SPEC-087 race UX — a 409 renders the
winner's truthful outcome and refreshes (never a false "expired" over an
approved), a 403 renders the policy-center denial reason, a 502/503 renders
a distinct outage state. Cards are **metadata-only** (requester, tool,
target, reason, matched rule, TTL) — no session/transcript deep-link exists
or is fabricated.

### Governance posture (R-6)

The platform-gateway sha256 diff pins re-baseline with an **additive-only**
verified diff (no delivered gateway behavior edited); the three-engine
scenario harness and coarse-guard suites stay green. create/get/decide wire
shapes, the machine-auth boundary, `serialize()`'s field set, and the
client's pydantic models are untouched — the new list route and envelope
schema are the only contract additions.

## Verification

- Root `make verify` **exit 0** at the delivery gate: policy-center **134**,
  platform-gateway **573**, portal **639**, three-engine scenarios, version
  lockstep (31-surface bump to 0.72.0), docs-check.
- An 11-test React Testing Library UI pass rendered the real view + hook
  (pending render, pagination, decide success, 409 race + refresh, 403
  reason, 502/503 outage, nav gating) and caught + fixed a latent antd v6
  `Space` deprecation before commit.

## Boundaries

Non-Goals held: no machine-identity plane, no Plane-1 MCP-ingestion wiring or
`luban-ci-mcp` client change, no merge with the SPEC-031 confirmation inbox
(the two resources keep separate views, routes, and actions), no
session/transcript deep-links on cards, no notification channels (polling
matches SPEC-031), no `allow_with_conditions` or beyond-`tier_2` governance,
no snd/prd or GitOps posture change beyond the additive bundle sync and the
dev-k8s proxy knob. Deployed to dev-k8s at `0.72.0-dev-k8s-69efa950`
(`make deploy` exit 0); the live browser walkthrough passed 2027-01-02 —
approver inbox render with live TTL countdown, approve + deny with history
attribution, operator role denied the nav — with gateway ↔ policy-center
audit events correlated by request id. Evidence and the full task record
live in the spec's
[tasks.md](../../specs/SPEC-090-policy-approvals-inbox/tasks.md).