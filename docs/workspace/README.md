# Workspace Documentation

This folder contains the documents that define how the platform should be organized as a modular workspace.

## Recommended Reading Order

1. `workspace-model.md`
2. `product-boundaries.md`
3. `product-structure-review.md`
4. `backend-service-layout-convention.md`
5. `python-container-strategy.md`
6. `repository-reorganization-plan.md`
7. `github-repository-governance.md`

## Document Set

- [workspace-model.md](workspace-model.md)
  - defines the workspace structure, design principles, dependency rules, and module layout

- [product-boundaries.md](product-boundaries.md)
  - defines the responsibility boundaries, integration points, and ownership model for each product project

- [repository-reorganization-plan.md](repository-reorganization-plan.md)
  - explains how the current repository and design set map into the new workspace model

- [github-repository-governance.md](github-repository-governance.md)
  - defines the baseline GitHub settings, labels, milestones, and review controls for the workspace repository

- [product-structure-review.md](product-structure-review.md)
  - compares the current implementation structure of each workspace product and recommends where normalization should happen next

- [backend-service-layout-convention.md](backend-service-layout-convention.md)
  - defines the recommended package structure for backend products that expose HTTP service boundaries

- [python-container-strategy.md](python-container-strategy.md)
  - defines the current Python container baseline, evaluates the environment-specific base image option, and records the recommended migration path

- [long-term-operator-memory-spike.md](long-term-operator-memory-spike.md)
  - evaluates the three agentscope 2.0.8 long-term-memory middlewares (`AgenticMemory`, `Mem0`, `ReME`) against SPEC-018's four-point adoption gate and the live audit record; finds all three fail gate points 1–3 with no passing configuration, finds the cross-session continuity need unevidenced (107 of 124 sessions single-turn, every session and incident table TTL-swept to 0 rows), and recommends closing the backlog row in favour of the governed SPEC-039 / SPEC-044/045 knowledge path — accepted by the operator 2026-10-01, so the row is closed; assessment only, no implementation authorized

- [mcp-exposure-spike.md](mcp-exposure-spike.md)
  - assesses independent MCP toolsets consumed by tool-gateway; recommends retaining native connectors until a concrete use case justifies a pilot, not exposing Luban workflows or promoting an implementation spec

- [mcp-ingestion-spike.md](mcp-ingestion-spike.md)
  - records that the MCP reopen trigger is now met, and the current MCP direction — tool-gateway as the MCP *client* of external servers via an ingestion connector beneath the gateway, staged ServiceNow → Ansible → Windows; assessment only, no implementation, ADR, or spec authorized

- [ansible-write-tier-fastfollow-spike.md](ansible-write-tier-fastfollow-spike.md)
  - boundary study for the SPEC-069 Layer-2 write-tier fast-follow (runbooks as typed tools): what it reuses from the delivered v0.48.0 adapter, what is inherited free at `risk_level="write"` (HITL park + `tools:mutate`), the four net-new contracts (launch→outcome, card payload, idempotency, blast radius), and the dev-`acting_service` vs production-`user_delegated` split that gates the production path on SPEC-070/OQ-3; assessment only, no implementation, spec, number, ADR, or approval authorized

- [semantic-skill-retrieval-eval-set.md](semantic-skill-retrieval-eval-set.md)
  - the measurement artifact for gate 1 of the semantic-retrieval spike: an 18-document catalogue, the 63 real audit queries with their lexical candidate pools, and the labeling protocol, label sheet, metrics, and pre-registered decision rule that operations needs to produce a baseline; records three measured lexical defects that no vector store is required to fix; labeling and offline scoring only, no implementation authorized

- [semantic-skill-retrieval-spike.md](semantic-skill-retrieval-spike.md)
  - evaluates semantic skill retrieval against skills-hub's lexical `rank()` baseline using live corpus and audit evidence; recommends measuring before building, corrects the `pgvector`-is-free premise, and records the sidecar-schema, embedding, gating, and go/no-go criteria; assessment only

- [agentscope-model-router-spike.md](agentscope-model-router-spike.md)
  - evaluates the agentscope 2.0.9/2.0.10 `ModelRouterMiddleware` (auto per-turn chat-model selection) against SPEC-018's four-point adoption gate; finds it **clears** all four points as a model-selection (not tool-execution) middleware that is resume-safe (`middle_context[reply_id]`, snapshot-covered) and fail-soft, and that routes via a plain `ChatModelBase` / `generate_structured_output` so no OpenAI/TypeSafe classifier dependency is needed; recommends opt-in adoption as candidate SPEC-071 pending a SPEC-024 `request > pinned > routed > default` precedence reconciliation, a `model_selected_by` audit attribution, and a routing-accuracy measurement; assessment only, no implementation authorized

- [multi-agent-orchestration-spike.md](multi-agent-orchestration-spike.md)
  - frames the operator's named multi-agent / segregation-of-duty / bounded-autonomy need (autonomous detect→troubleshoot→resolve, incident-driven diagnosis) as the SPEC-064 R-1 `GoalPipeline` reopen trigger; scores `TeamPipeline`, `A2AAgent`, and `GoalPipeline` against the four-point gate (all **fail** as shipped) and finds the change is a substrate change requiring a superseding ADR to ADR-0011 ("no control flow"); lays out the five architecture dimensions (identity, policy, audit, orchestration, contract), recommends scoping as diagnose-before-act bounded autonomy (autonomous read-only diagnosis, every mutation behind the existing HITL + signed dispatch), and proposes a superseding-ADR → phased-SPEC path; assessment only, no ADR, SPEC number, or implementation authorized

- [agentic-remediation-spike.md](agentic-remediation-spike.md)
  - design exploration for `FU-077-agentic-remediation` (a **SPEC-078 candidate**) — resolves the five Open Questions SPEC-077 deferred (conversational entry vs. card; team-*proposal* vs. team-*execution*; the autonomy gradient; the ADR-0017 Decision-2 revisit; making the `FU-076-c` policy axis live) against the delivered foundation (ADR-0017; SPEC-073/074/075/076/077) at v0.59.0; recommends conversational entry, team-proposal under the unchanged diagnose-before-act ceiling (**no new ADR**), delivering the conversational-propose rung, and folding `FU-076-c` in as a separable in-process role-axis check; assessment only, no SPEC number, ADR, or implementation authorized

- [tier-2-composition-usability-spike.md](tier-2-composition-usability-spike.md)
  - verifies that the free-form planner already receives admitted tool names and evaluates schema-guided proposal composition under unchanged safety boundaries; the approved re-pinned isolated comparison completed 2026-12-08 with 6/6 correct candidate positives versus 0/6 baseline and no plans for all four candidate negatives; cumulative spend, including the initial stopped request, was 19 calls / 31,452 tokens; paid execution is now retired before I/O for every report filename; records postcondition limitations and read-only DeepSeek/DashScope/Luban model inventories; the experiment authorized no live validation, production composition changes, spec approval, or release
  - [SPEC-083](../specs/SPEC-083-schema-guided-remediation-composition/spec.md) was separately approved for implementation on 2026-12-09: all five recommendations ratified, target v0.65.0 pinned, binding plan/tasks authored; production wiring and offline proofs are implemented, and canonical root `make verify` passed, including all 797 crash-safety cases (exit 0), portal tests/build, and integration gates. Final evidence is recorded in the spec tasks. The provider-boundary budget transport/live adapter is installed and offline-proven (31 adapter proofs; deny/dispose-only, explicit `--authorization <file>` gate); positive live acceptance remains blocked pending separate drive authorization and the live proofs themselves. Commit/push, paid/live drive, model maintenance, version bump, release, and deployment remain separate gates

- [composition-trust-model-spike.md](composition-trust-model-spike.md)
  - whether a composed skill needs its own approval gate — became ADR-0011 (composition carries no authority) and SPEC-057

- [execution-runtime-spike.md](execution-runtime-spike.md)
  - the isolated execution worker and signed execution requests — promoted to SPEC-037 / SPEC-038

- [policy-require-approval-spike.md](policy-require-approval-spike.md)
  - `require_approval` policy semantics — promoted to SPEC-030

- [policy-rollout-controls-spike.md](policy-rollout-controls-spike.md)
  - policy testing and rollout controls — promoted to SPEC-048

- [portal-framework-rebuild-spike.md](portal-framework-rebuild-spike.md)
  - portal AI-UI framework selection behind the rebuild (SPEC-023 candidate)

- [portal-help-onboarding-spike.md](portal-help-onboarding-spike.md)
  - in-portal help and onboarding — decision recorded, promotion parked

- [shared-sdk-extraction-spike.md](shared-sdk-extraction-spike.md)
  - shared-package extraction vs copy-with-parity — kept copy-with-parity, revisit on stated triggers

- [skill-authoring-spike.md](skill-authoring-spike.md)
  - skill-authoring export from sessions — Option A promoted to SPEC-044

- [agent-kernel-decomposition-spike.md](agent-kernel-decomposition-spike.md)
  - code-modularity finding C-1 — a staged, behavior-preserving plan to decompose `AgentKernel` (runtime_kernel.py, 3,393 LOC / 76 methods) into collaborators behind thin delegators; Stage 1 (`KernelStatus` + `ToolkitAssembler`) authorized 2026-11-15, Stages 2–4 proposal-only; no spec number, no feature work authorized

- [approval-lifecycle-consistency-spike.md](approval-lifecycle-consistency-spike.md)
  - two live-evidenced findings from the SPEC-086 R-5 full-drive (v0.68.1): a durable pending confirmation orphaned by session-TTL eviction stays in the approver inbox forever (expiry is request-driven only; nothing reconciles the durable record), and `highest_action()` derives the confirm-bridge action from the whole toolkit risk map so a read-only park bridges to `tools:mutate` despite its documented batch-scoped SPEC-030 R-3 contract; recommends TTL-based durable expiry + lazy 410 reconciliation and batch-scoped derivation (no new authority; per-call gates unchanged), with five ratification questions; assessment only, no implementation, spec, number, ADR, or approval authorized

- [policy-center-approval-ux-spike.md](policy-center-approval-ux-spike.md)
  - the portal inbox for SPEC-089 policy-center approvals (the tenth product's deferred operator story): recommends an additive human-authenticated `GET /approvals` list endpoint + store list methods, a platform-gateway proxy forwarding the caller's human bearer unchanged (SPEC-019 R-4 empty-URL-disabled pattern, no NetworkPolicy widening), additive `policy_approvals:list`/`policy_approvals:decide` bundle grants, and a portal view reusing the SPEC-031/087 inbox patterns; zero change to the delivered S5 client contract; OQ-1…OQ-6 ratified by the operator 2027-01-01 (all recommendations accepted); promoted to SPEC-090 and approved 2027-01-02 (target v0.72.0) — implementation authorized to begin, commit/push, version bump, release, and deployment remain separate gates

## Relationship To The Platform Study

These documents extend the main platform study in `docs/agentic-aiops-platform/` by answering:

- how the platform should be split into products
- how those products should relate to one another
- how the repository should evolve into a modular workspace

## Current Status

- Workspace model: completed and documented
- Product boundaries: completed and documented
- Product structure review: completed and documented
- Backend service layout convention: completed and documented
- Python container strategy: completed and documented
- Repository reorganization plan: completed and documented
- GitHub repository governance: completed and documented
