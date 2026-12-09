# Schema-Guided Remediation Composition (v0.65.0)

Date: 2026-12-09

A feature release delivering **SPEC-083 schema-guided remediation composition**.
The opt-in tier-2 free-form path now composes proposals against a **request-local
catalog of discovered mutation parameter schemas**, a fresh discovered-name
output enum, and **strict local whole-artifact / per-tool argument validation**
before any review or staging. An attempted tier-2 path that produces no usable
proposal ends in an explicit terminal outcome — never a silent declared-step
(tier-3) substitution. Published-template preference, the free-form-disabled
declared path, advisory plan review, per-mutation human approval, and signed
at-most-one dispatch are all unchanged. The release also carries the gated
positive live-acceptance machinery (provider-boundary budget transport +
deny/dispose-only live adapter), the **PASSED** positive live acceptance it
drove, and the two live-found defects that acceptance surfaced and fixed.

## What changed

- **Request-local proposal catalog (R-1).** Discovery uses the requester's own
  delegated token through the existing gateway boundary; only explicitly
  classified `write`/`admin` tools enter the bounded, deterministic catalog
  (64 tools / 64 KiB, sorted canonical names, sanitized schemas, no credentials
  or executable callbacks). Missing/unknown risk metadata, duplicate names,
  malformed mutation schemas, or oversized input fail the **whole** catalog
  closed. Catalog membership is discoverability, never per-call authorization.
- **Bounded schema guidance + authoritative local validation (R-2).** A fresh
  Draft 2020-12 subset output schema per attempt (tool-name enum, four proposal
  fields, `steps: []` as valid no-proposal output); the complete returned
  artifact and every argument object are validated locally against the
  attempt's own catalog definitions plus all SPEC-081 admission checks. No
  schema weakening, argument repair/coercion/defaulting, plan truncation, or
  valid-subset retention. Fixed resource bounds apply before and after
  sanitization; validation errors expose stable codes, never schema fragments
  or raw provider text.
- **Explicit terminal outcomes (R-3).** `valid` / `no_proposal` / `ineligible` /
  `invalid` / `unavailable` are typed internal results; every non-`valid`
  tier-2 result is terminal for that attempt — no declared-step substitution,
  retry/repair loop, automatic model switch, or implicit opt-out. One read-only
  `executor` elicitation turn on the derived planning session, 10-second
  discovery cap inside the 120-second composition deadline, cancellation
  propagates without fallback.
- **Grounded proposals, honest postconditions (R-4).** The prompt distinguishes
  shape correctness, target support, observable action effect, and service
  recovery; missing evidence stays an explicit gap, and controller-managed
  replacement creation alone is never graded as recovery.
- **Revalidation at existing staging boundaries (R-5).** Fresh current-token
  discovery revalidates before single-step staging, after advisory review
  (including the remainder), and before each chained step. A removed tool,
  changed schema, disabled flag, or unavailable discovery stops staging without
  repair or substitution. Confirmation continuation retains the **requester's**
  credentials — free-form discovery never borrows the approver's token.
- **Safe evidence (R-6).** Stable outcome/refusal codes, catalog count/size,
  elapsed time, and session/request correlation ride existing log/audit
  surfaces; no proposal bodies, schemas, arguments, or provider text in new
  logs/audit metadata. The audit `event_type` enum stays closed.

## Positive live acceptance (delivery gate)

**PASSED — 2026-12-09, drive r8** against the dev-k8s cluster under a separately
ratified authorization (deepseek/deepseek-v4-flash; ≤40 requests / ≤300,000
tokens / ≤900 s; retries 0; distinct requester `luban-positive-requester`
platform-admin and approver `luban-positive-approver` approver via env-only
tokens; deny-only; cleanup always). The read-only preflight verified usable
schemas for the **entire** discovered mutation catalog, sufficient
target/controller evidence, flags, distinct approver identity, and no winning
tier-1 template; bounded fault injection produced two crash-looping pods of the
`scratch-restart-demo` rehearsal deployment as the authorized synthetic targets.

- **One-step scenario:** a `freeform` plan composed the exact authorized
  `k8s.delete_pod` target, parked one mutation card for a distinct human, and
  was **denied** — zero execution, zero approval.
- **Two-step scenario:** a `freeform` plan composed both authorized targets in
  the exact order, visibly traversed **owner advisory review** before staging,
  parked step 1 for a distinct human, and was **denied** — zero execution, zero
  approval, no second mutation card.
- Family evidence across every derived session: complete audit trail, exactly
  one mutation card per scenario, zero pending parks after disposal; sessions
  disposed and deleted. Cleanup restored the rehearsal workload (2/2 Running,
  RollingUpdate, original command) and closed all port-forwards.

Sanitized evidence (drive log, proposals, human assessments, verdicts) is
archived under `.workspaces/spec083-r8-evidence/`; the acceptance record lives
in the SPEC-083 [tasks](../../specs/SPEC-083-schema-guided-remediation-composition/tasks.md).

## Two live-found defects, fixed under separate ratifications

1. **Gateway `web.type` description exceeded the 512-character catalog
   contract**, failing the whole mutation catalog closed (the desired pod tool
   was compatible; one unsupported definition blocks the path by design). Fixed
   at the connector with a bounded description and a whole-catalog contract
   regression (`test_composition_catalog_contract.py`).
2. **The reply boundary's blanket prose-literal redaction over-masked the
   composition's structured execution arguments.** A secret-hinting diagnosis
   harvests mixed-alphanumeric identifiers (pod names included) as redaction
   literals; `redact_structure` then masked the plan's execution arguments,
   corrupting the step the staging digest guard compares against the staged
   call. Fixed with a field-aware `structured_redactor` seam
   (`redact_composition_artifact`): the structured artifact is **internal
   execution input** — the same sensitivity class as the raw parked payload
   signing re-reads — so dict `arguments` stay raw, every string field keeps
   prose-literal masking, and malformed shapes fall back to the blanket layer.
   Every display/durable consumer keeps its existing independent masking,
   unchanged: the parked card, the plan review card (R-7), the plan export
   (R-7 + literal scrub), and the agent-state snapshot. An R-7-on-arguments
   variant was tried and **rejected**: it broke non-string schema validation
   and would silently substitute `***` into most of the catalog's execution
   inputs. Permanent regressions cover raw-under-harvest, non-string
   executability, fail-closed exposure projections, prose credential
   restatement, and malformed fallback.

## Gated positive-acceptance machinery

- **Provider-boundary budget transport** (`provider_budget.py`): a cumulative
  request/token/deadline **lease** reserved before every provider attempt;
  missing/undersized usage and cumulative-actual overshoot poison the lease
  fail-closed; concurrent reservations never overshoot the request cap.
- **Retry-pinned model wrapper**: SDK `max_retries` pinned to 0; blocking,
  streaming, and structured-output accounting; failed calls release the
  reservation without free retries.
- **Deny/dispose-only live adapter** (`positive_live_adapter.py`): drives the
  real in-process app (real routes/parks/signing seams/durable record store)
  with a scripted model boundary and injected audit-client factory; verifies
  raw parked payloads, exact actions/order, advisory-review traversal, and
  zero execution/approval across the session family.
- **CLI gate**: the positive livecheck mode blocks before I/O without an
  explicit `--authorization <file>`; malformed/unknown-key/zero-budget/
  nonzero-retry/wrong-shape authorization files and missing/identical token
  sources block pre-I/O. The existing branch-tolerant livecheck remains the
  safety smoke; its `REFUSAL_PROOF` is never counted as a positive pass.

## Portal test-harness maintenance

The shared vitest scheduler-drain ceiling (`src/test/setup.ts`,
`DRAIN_ITERATIONS`) rose 3 → 6: under load, the IncidentsView preview-modal
rc-motion enter chain outlived the drain and the suite exited non-zero with
`window is not defined` while all 622 tests passed — the exact failure mode the
drain comment prescribes raising the ceiling for. Test-harness only; no
production portal change.

## Contract and schema impact

| Surface | Change | Breaking? |
|---|---|---|
| `execution-request` | **Byte-unchanged** | No |
| `agent-stream-event` | **Byte-unchanged** | No |
| Audit `event_type` | **Unchanged** — composition evidence rides existing event types; enum stays closed | No |
| Skill / plan / card schemas | **Byte-unchanged** | No |
| Policy actions | **No change** | No |
| Shared provider catalogs | **No change** | No |

## Configuration

No new runtime switch. The existing `AGENT_REMEDIATION_PLAN_FREEFORM_ENABLED`
flag is reused with its shipped code default **off**; the dev-k8s overlay's
existing opt-in is unchanged. No model repin and no GitOps flag flip accompany
this release.

## Verification

- Root `make verify` passed end-to-end — every leg: agent-platform **2493**
  (32 subtests), tool-gateway **1087**, platform-gateway **564**, skills-hub
  **296**, audit-service **150**, incident-service **138**, identity-broker
  **63**, execution-runtime **94**, portal **622** (44 files) with a clean
  `tsc && vite build`, policy **169 api / 42 tools**, version/secret/
  password-policy validation, the audit-contract and delegated
  custody/runtime/multi-process/edge proofs, and the SPEC-063 execution-failure
  campaign (**797 passed, exit 0**).
- Offline SPEC-083 proofs: schema/boundary/identity/cancellation regressions,
  real-route one/two-step park-and-deny proofs with injected provider/discovery
  doubles, the adapter lease/wrapper suite, and the full deny-only acceptance
  flow against the real in-process app.
- Positive live acceptance PASSED (drive r8) as recorded above; the two
  live-found defects carry permanent regressions.