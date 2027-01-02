# SPEC-090 Tasks: Policy-Center Approval Inbox — the Portal Operator Surface for SPEC-089 Approvals

Task states: `[ ]` pending, `[x]` done. Keep tasks small and tied to requirement IDs.

## R-1: policy-center list endpoint — `GET /approvals`

- [x] add `approval-inbox.schema.json` envelope schema (`shared/shared-contracts/schemas/`)
- [x] add `list_inbox` service function with sweep-before-list ordering (`products/policy-center/src/policy_center/services/approvals.py`)
- [x] add the human-authenticated `GET /approvals` route + `policy_center_approvals_listed` audit event (`products/policy-center/src/policy_center/api/routes/approvals.py`)
- [x] tests: auth matrix (machine 401 / no-token 401 / human 200 / degraded 503), pagination params, envelope schema validation, item field-set equality with `serialize()` (`products/policy-center/tests/`)

## R-2: `ApprovalStore` list capability

- [x] extend the `ApprovalStore` protocol with `list_pending` / `list_history` / `count_history` (`products/policy-center/src/policy_center/services/approvals.py`)
- [x] implement in `InMemoryApprovalStore` (lock-held filter + deterministic ordering)
- [x] implement in `PostgresApprovalStore` (existing connection plumbing; failures → `ApprovalStoreUnavailable`; no migration)
- [x] tests: backend parity — pending excludes settled/past-TTL, history ordering + pagination math, `history_total` (`products/policy-center/tests/`)

## R-3: platform-gateway proxy

- [x] add `policy_center_url` knob + `PLATFORM_GATEWAY_POLICY_CENTER_URL` env mapping (`products/platform-gateway/src/platform_gateway/core/config.py`)
- [x] add `policy_center_client.py` (empty-URL 503, bearer forwarded verbatim, 4xx pass-through incl. 409 detail, 5xx/transport → 502) (`products/platform-gateway/src/platform_gateway/services/`)
- [x] add `policy_approvals.py` routes (inbox + decision) with identity/policy gates and audit events; wire in `api/router.py`
- [x] tests: pass-through matrix, empty-URL 503, forwarded-bearer assertion, gate matrix per role (`products/platform-gateway/tests/`)

## R-4: bundle rules — `policy_approvals:list` / `policy_approvals:decide`

- [x] add the two additive allow rules + action constants (`shared/shared-contracts/policies/policy-default.yaml`, `products/platform-gateway/src/platform_gateway/services/policy_engine.py`)
- [x] add allow + deny scenarios incl. the named `operator` denial (`shared/shared-contracts/policies/policy-scenarios.yaml`)
- [x] `make sync-policy`; verify every consumer copy byte-identical (incl. `shared/platform-ops/gitops/dev-k8s/base/shared/policy.yaml`)
- [x] `make validate-policy` + `make validate-policy-scenarios` green (three-engine harness)

## R-5: portal view — "Policy approvals"

- [x] add `policyApprovals.ts` API module (`products/operator-portal/web-ui/app/src/api/`)
- [x] add `PolicyApprovalsView.tsx` + `usePolicyApprovalsInbox` hook (polling, TTL countdown, decide) (`products/operator-portal/web-ui/app/src/views/control/`)
- [x] add nav entry + view switch gated by `APPROVAL_DECIDER_ROLES` (`products/operator-portal/web-ui/app/src/App.tsx`)
- [x] add bespoke styles with the `(SPEC-090 R-5)` anchor comment (`products/operator-portal/web-ui/app/src/theme/global.css`)
- [x] vitest: pending render, pagination, decide success, 409 race render + refresh, 403 reason, 502/503 outage state, nav gating (`products/operator-portal/web-ui/app/src/`)

## R-6: governance posture and compatibility

- [x] re-baseline the platform-gateway sha256 diff pins; verify the diff is additive-only and pinned delivered files stay byte-identical
- [x] add `PLATFORM_GATEWAY_POLICY_CENTER_URL=http://policy-center:8000` to the dev-k8s overlay (`shared/platform-ops/gitops/dev-k8s/base/platform-gateway/runtime-config.env`); `make overlays` green
- [x] verify zero change to delivered SPEC-089 routes/schema/serialize and the three-engine + coarse-guard suites

## Delivery Gate

- [x] all acceptance criteria in `spec.md` verified
- [x] root `make verify` green
- [x] living state docs updated (see spec `Impact` section: configuration-reference, operator guide, delivery-roadmap, spec index)
- [x] `CHANGELOG.md` entry added referencing the spec ID
- [x] spec index in `docs/specs/README.md` updated
- [x] spec status set to `delivered`
