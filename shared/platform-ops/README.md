# Platform Ops

## Purpose

`platform-ops` contains the shared operational assets for running the workspace in Kubernetes and exposing it through enterprise infrastructure.

Typical contents include:

- Kubernetes manifests or Helm charts
- gateway configuration
- environment overlays
- shared deployment assets

## Ownership

Recommended owner:

- platform operations or platform engineering team

## Current Scope

This module covers:

- Kubernetes deployment assets
- gateway and ingress configuration
- environment overlays and release wiring
- shared operational conventions across workspace products

Current implementation artifacts:

- `gitops/dev-k8s/README.md`
- `gitops/dev-k8s/kustomization.yaml`
- `gitops/dev-k8s/base/`
- `gitops/runtime-profiles/`

The current implementation provides a single development Kubernetes overlay under a durable `gitops/` root. The `dev-k8s` overlay deploys the full platform — nine application workloads (operator-portal, platform-gateway, agent-platform, tool-gateway, execution-runtime, identity-broker, audit-service, skills-hub, incident-service) plus Redis and PostgreSQL — into the `dev-luban-aiops` namespace. Provider choice is modeled as a separate shared runtime profile layer so the active profile remains reviewable and Git-diffable. The source manifests are grouped by shared infrastructure and product ownership so the overlay stays maintainable as the workspace grows.

## Execution reliability operations (SPEC-063)

- `e2e/execution-failure-test.sh` runs the required disposable Postgres/process
  campaign; missing prerequisites and incomplete coverage fail, never skip to green.
- `gitops/execution-cutover.sh` guards deliberate downgrade/unknown-version changes
  with operator-confirmed disabled mutations and verified empty sender inventory.
- `gitops/rotate-execution-epoch.sh` updates only the DSN-selected disabled catalog;
  it neither configures consumer epochs nor enables admission.
- The [cutover/restore runbook](../../docs/guides/execution-cutover-restore.md)
  defines the mandatory first protocol upgrade, old-sender accounting, restore wait,
  and limits. Stock deploy does not automate that procedure. No wrapper proves
  exactly-once remote effects or cancellation of already dispatched work.

## Conversational remediation acceptance

From the workspace root:

```sh
make conversational-remediation-livecheck
```

This default `--local` mode runs mocked-I/O safety, route, and positive-controller
tests. It uses no live cluster or paid provider. The existing `--live` mode performs
a read-only cluster preflight; its separately authorized paid-turn flag drives the
legacy branch-tolerant park-or-refusal safety smoke. Neither a refusal nor a
published-template/declared-step park proves positive free-form composition.

SPEC-083 adds a distinct entry:

```sh
sh shared/platform-ops/e2e/conversational-remediation-livecheck.sh --live-positive
```

It exits **POSITIVE_COMPOSITION_BLOCKED before I/O**, even if the legacy
paid-turn flag is set. The injectable [controller](e2e/positive_composition.py)
now has an installed production transport: [provider_budget.py](e2e/provider_budget.py)
(a cumulative request/token/deadline lease enforced at the chat-model boundary,
with SDK transport retries pinned to 0) and
[positive_live_adapter.py](e2e/positive_live_adapter.py) (drives the real
in-process agent app, reads durable audit-family evidence, and issues only
denials/disposal). The transport is reached ONLY through an explicit operator
authorization file:

```sh
uv run --directory products/agent-platform python \
    shared/platform-ops/e2e/positive_composition.py --authorization <file>
```

Without that file the CLI blocks before any I/O; the `--live-positive` shell
entry passes no authorization and therefore stays blocked. Offline proofs live
in `products/agent-platform/tests/test_positive_live_adapter.py`. Installing
the transport is not acceptance: no paid/provider turn has run through it.

Before any authorized drive, obtain separate authorization naming the
environment, provider/model, exact synthetic targets, cumulative request/token/time
ceilings, retry policy, cleanup, and the distinct requester/approver identities
with their token environment variables. Enforce spend and no-retry limits at the actual
provider boundary; one SDK turn can make multiple requests. Read-only preflight
must establish whole-mutation-catalog compatibility, target/controller/health
evidence, flags, a distinct approver, and no winning template. Missing prerequisites
block acceptance; do not change live tools, policies, or models to force a pass.
The drive must prove both one-step and two-step `freeform` plans, exact calls/order,
human-assessed postconditions, advisory review for two steps, first-card denial,
zero approvals/execution across derived sessions, and disposal/deletion of every
test session. See [SPEC-083 tasks](../../docs/specs/SPEC-083-schema-guided-remediation-composition/tasks.md)
for offline evidence and outstanding live/release gates. The historical paid
comparison runner remains retired; its unused allowance grants no new authority.

## Expected Integration Points

- all deployable `products/` services
- `shared/shared-contracts` and `shared/shared-sdk` where runtime configuration depends on shared platform conventions
- cluster, ingress, and secret-management infrastructure

## Boundary

This module supports deployment and operations, but should not own application business logic.
