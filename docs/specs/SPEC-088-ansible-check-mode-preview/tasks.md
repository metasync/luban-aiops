# SPEC-088 Tasks — Ansible Check-Mode Preview

Binding tasks approved 2026-12-24 with the spec and [plan](plan.md).
Target **v0.70.0**. Implementation authorized to begin; commit/push,
version bump, release, and deployment remain separate gates.

## Stage 1 — generic `const` validation

- [x] `validate_parameters` + `_validate_object` enforce declared `const`
      (both levels, dotted paths, structured `INVALID_PARAMETERS`, never raises)
      — `_const_ok` is bool/int-safe (`1` never satisfies `const: true`);
      check ordered after required/type, before integer bounds
- [x] const tests: match / mismatch / missing, top level + nested;
      no-const schemas validate unchanged (existing adapter suite green)
      — `ConstValidationTests` (8 tests) in
      `products/tool-gateway/tests/test_ansible_mcp_ingestion.py`; the plan
      named `test_mcp_adapter.py`, which does not exist — the adapter suite
      lives in `test_ansible_mcp_ingestion.py` (naming note only, no
      production-surface deviation). Focused run: 57 passed + 10 subtests.

## Stage 2 — binding entry + mock check path

- [x] registry grounding: two admitted entries sharing one `server_name`
      (surface an amendment if the seam refuses) — verified: the registry
      keys by canonical tool name, two entries on
      `controller.job_templates_launch_create` coexist; no amendment needed
- [x] `ansible.check_job_template` admitted: write tier, required
      `check_mode` const `true`, plan-facts-only description, machinery-proof
      flag; real launch entry byte-identical — `_LAUNCH_PARAMETERS_SCHEMA`
      extracted byte-identical; `_CHECK_PARAMETERS_SCHEMA` derived via
      deepcopy; launch regression pin in `CheckPreviewTests`
- [x] mock check-mode path: check job pending → first poll terminal with
      plan facts (per-task verdicts incl. ≥1 `not_checkable`, counts,
      `check_mode: true`), CHECK MODE stdout; non-check path unchanged
      — driven in-process via `MCPServer.call_tool` in the new
      `products/tool-gateway/tests/test_ansible_dev_mock.py` (5 tests;
      in-process results carry text JSON, not `structured_content`)
- [x] admission/tier/allowlist posture tests + const-violation negatives
      (zero server contact) + launch regression pin — 4 existing posture
      tests deliberately re-pinned (two write tools now admitted);
      `CheckPreviewTests` (9 tests). Full tool-gateway suite:
      **1127 passed + 87 subtests, exit 0** (`.s088-tg-suite.log`)

## Stage 3 — check-mode card

- [x] A-2 formatter recognizes the check tool; headline names CHECK MODE
      preview (no changes applied); masking + raw-parameters fail-closed
      inherited — `_cr_ansible_check_job_template` delegates to the launch
      formatter and rewrites the summary; neither ansible tool is in
      `KNOWN_SAFE_FIELDS`, so raw parameters mask wholesale
- [x] check-card payload + masking tests; launch-card regression pin
      — 7 tests in `test_hitl_confirmations.py` (focused 238 passed);
      full agent-platform suite: **2587 passed + 32 subtests, exit 0**
      (`.s088-ap-suite.log`)

## Stage 4 — livecheck + evidence

- [x] `ansible-mcp-check.sh` check leg (discovery, park → distinct-human
      approval → terminal plan facts incl. not_checkable, const negative);
      existing legs unchanged — script edits done, `sh -n` clean:
      discovery asserts both write tools under the mutating gate;
      const-violation negatives (false / "true" / missing → 400
      INVALID_PARAMETERS naming check_mode, zero server contact);
      mock-only check leg (never under LIVE_TARGET=true) dispatches ONE
      preview and asserts terminal plan facts incl. not_checkable + counts
      + CHECK MODE stdout with changed=0. The park → distinct-human
      approval → signed dispatch drive is the separate gated live drive
      recorded under Live-drive evidence below.
- [x] focused suites green; root `make verify` green (record exit + campaign)
      — root verify 2026-12-24: **VERIFY_EXIT=0** (`.s088-verify.log`);
      agent-platform 2587 passed, tool-gateway 1127 passed, SPEC-063
      campaign **797 passed, 2 deselected in 35:26, exit 0** (evidence
      `.workspaces/spec063-evidence/20261224T172846Z-7b75328c8164`);
      no live acceptance performed
- [x] gated dev-k8s live drive evidence recorded below (separate live gate)
      — livecheck leg AND the R-5 park → distinct-human approval → signed
      dispatch portal drive both passed 2026-12-25 (see Live-drive evidence)

## Stage 5 — delivery boundary (separate gates)

- [x] living docs reconciled (tool-configuration, READMEs; config-reference
      only if a knob changes) — no knob changed; tool-configuration (heading,
      intro contract, check-tool row, deny-by-default note, activation
      checklist, discovery snippet), configuration-reference (both Ansible
      rows), tool-gateway README MCP bullet
- [x] CHANGELOG + release note + spec index + roadmap; spec status flips
      — CHANGELOG 0.70.0 section; release note
      `2026-12-26-spec-088-ansible-check-mode-preview.md` + README index;
      spec index row `approved → delivered`; roadmap closure paragraph;
      spec.md status `delivered` + delivered date
- [x] 27-surface bump to 0.70.0 + validate-version + docs-check —
      VERSION + 26 product surfaces (8 pyproject + 8 metadata + 2 __init__ +
      8 uv.lock); `make validate-version` OK (all products and portal match
      VERSION=0.70.0); `make docs-check` PASS (pre-existing warnings only)
- [x] split commits + annotated tag v0.70.0 (commit gate) — implementation
      `cda5a86f` feat(spec-088) (9 files, +1014/−108); docs sweep `ab6e3f83`
      docs(spec-088); bump `b4bcd535` chore 0.70.0 27-surface lockstep;
      annotated tag `v0.70.0` on the bump commit
- [ ] L3 deep review (scan gate) + push (push gate) — L3 deep review ran
      2026-12-26 on the committed set: **no security issues found**.
      **Push environment-blocked**: github.com git transports all fail from
      the host (smart-HTTPS `/info/refs` connect timeout after 75 s, SSH 22
      and SSH-over-443 also time out) while plain `https://github.com`
      answers 200 — a network-path block, not a repo/credential failure.
      `origin/main` stays at `7f01c663`; retry the push when the network
      path recovers (SPEC-069 env-blocked precedent).
- [x] rebuild + redeploy clean coordinated tag (deployment gate) —
      **BUILD_EXIT=0 / DEPLOY_EXIT=0** first try, images
      `0.70.0-dev-k8s-b4bcd535` (clean — no `-dirty`, built from the clean
      tree at tag `v0.70.0`); smoke 2026-12-26: 16/16 pods Running,
      tool-gateway image `luban-aiops/tool-gateway:0.70.0-dev-k8s-b4bcd535`,
      portal 200 (`.s088-deploy-0700.log`)

## Live-drive evidence

**2026-12-25 — implementation deployed to dev-k8s and livecheck green.**

- Build/deploy: first `make build` attempt failed (BUILD_EXIT=2, Docker Hub
  flake); the retry script succeeded — **BUILD_EXIT=0**, images tagged
  `0.69.1-dev-k8s-31995f33-dirty-20261225083102`, overlay applied,
  **DEPLOY_EXIT=0** (`.s088-build-deploy.log`, `.s088-bd2.log`). Cluster
  16/16 pods Running. Tag carries `-dirty` because the implementation is
  uncommitted at this point (commit is a separate gate).
- `ansible-mcp-check.sh` against the cluster (identity port-forward,
  `luban-operator`, `.s088-livecheck.log`): **all six legs passed** —
  - [3/6] discovery: six read tools + `ansible.launch_job_template` and
    `ansible.check_job_template` at risk_level=write under the mutating gate;
    no other mutating verb admitted (proves the new build is live).
  - [4/6] const-violation negatives: `check_mode` false / "true" / missing
    each → 400 INVALID_PARAMETERS, zero server contact.
  - [5/6] mock-only check leg: ONE check preview dispatched (job 2, pending
    launch fact) → terminal plan facts (`check_mode=true`, per-task verdicts
    incl. `not_checkable` reported explicitly, counts consistent) → CHECK
    MODE stdout (`changed=0`, nothing applied).
  - [6/6] redaction: the mock bearer never appears in any tool-result body.
- Outstanding under R-5: the park → distinct-human approval → signed
  dispatch portal drive (a check preview parked by the kernel, approved by a
  human other than the requester, then dispatched with plan-facts reporting).

**2026-12-25 — R-5 park drive PASSED (browser-driven portal drive, one
continuous run, same deployed build).** Session
`ses-7723273a-e863-4fc2-aa24-9bbc0d4ff98b`, owner **luban-operator**;
request: check-mode dry-run preview of job template 10 against inventory
demo (`extra_vars` target_host=mock-host-01, app_version=1.2.3), then poll
`ansible.get_job` and report per-task plan facts.

- **Park**: curated card headline verbatim `CHECK MODE preview (no changes
  applied) of runbook job template "10" against inventory "demo" —
  extra_vars: target_host, app_version`; badges Pending / mutating /
  approver required; expanded fields job_template_id 10, inventory demo,
  extra_vars.target_host mock-host-01, extra_vars.app_version 1.2.3;
  raw parameters masked wholesale (`check_mode` renders `***` inside the
  fail-closed raw block — by design it is not a curated projection field).
  Self-approval blocked for the operator ("your current role cannot approve
  or deny it") — no self-approval occurred.
- **Distinct-human approval**: **luban-approver** approved the check-preview
  confirmation 2026-12-25T17:08:37Z; the follow-up `ansible.get_job` poll
  parked as a second confirmation (known mutating-dev tier-2 bridging,
  SPEC-086 drive observation) and was approved by luban-approver at
  17:09:14Z; inbox drained to Pending (0).
- **Dispatch + outcome**: tool evidence shows exactly 2 calls, 2 ok
  (`ansible.check_job_template`, `ansible.get_job`), both "arguments
  matched the signed request", both "Approved by luban-approver". Final
  durable reply: job **3**, status **successful**, `check_mode true`,
  per-task verdicts Gather facts `ok` / Install package `would_change` /
  Restart service `not_checkable` ("module does not support check mode") /
  Optional tuning `skipped`; counts 1/1/1/1; explicit notes that
  would_change ≠ applied and that nothing was applied (changed=0).
- Screenshots: `.qoder/s88-r5-01-signed-in.png` … `-04-check-card.png`,
  `-05-approver-approved.png`, `-06-second-approval.png`,
  `-07/-08-final-reply*.png` (8 total).
- Audit-DB cross-check (sessions `confirmation_records`, 2026-12-26): both
  rows for session `ses-7723273a-…` show **owner_user_id luban-operator,
  decider_user_id luban-approver** (≠ owner), decision approve, status
  approved — check preview `00f51431-7761-4ab8-9a35-e48414905e23`
  (action `tools:mutate`, message = the verbatim CHECK MODE headline,
  decided 17:08:37Z) and the `ansible.get_job` poll follow-up
  `576c71cb-187f-4d1f-8f53-152e955eb299` (action `tools:invoke`,
  decided 17:09:14Z).

**R-1..R-5 now all demonstrated**: R-1..R-4 offline (Stages 1–3 suites +
root verify), R-5 live (livecheck six legs + the park drive above).

## Delivery Gate

- [x] all acceptance criteria in `spec.md` verified (R-1..R-4 offline + R-5 live)
- [x] diff guard held (only plan-named surfaces + bump + docs)
- [x] living state docs updated
- [x] CHANGELOG entry referencing SPEC-088
- [x] spec index updated; spec status `delivered`