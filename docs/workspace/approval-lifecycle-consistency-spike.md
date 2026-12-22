# Spike: Approval-Lifecycle Consistency — Orphaned Pending Confirmations and Read-Only Park Tier Bridging

> **Promoted 2026-12-22:** this memo is promoted to
> [SPEC-087 — Approval-lifecycle consistency](../specs/SPEC-087-approval-lifecycle-consistency/spec.md)
> (`draft`, **approved the same day** — target v0.69.0 pinned) at operator
> direction; Q-1..Q-5 were ratified **exactly as
> recommended** the same day (inbox-load sweep + lazy 410; batch-scoped
> derivation; dev auto-allow left out; one spec; within-TTL restart recovery
> out of scope). Per the promoted-memo convention, the dated study body below
> is kept intact. The memo continues to authorize no implementation.

Status: assessment / spike memo — records two live-evidenced findings from the
SPEC-086 R-5 full-drive (v0.68.1, 2026-12-22), their root causes in code, the
fix options, and a recommendation. **No implementation, spec, spec number, ADR,
approval, deployment, commit/push, or version bump is authorized by this memo.**
Date: 2026-12-22
Roadmap home: R4 approval-gated bounded action hardening (the SPEC-020/030/031/036
confirmation family); surfaced under [R6](../agentic-aiops-platform/delivery-roadmap.md#r6-external-system-integration-via-mcp-ingestion)
by the [SPEC-086 R-5 full-drive evidence](../specs/SPEC-086-ansible-write-tier-runbook-launch/tasks.md#r-5-full-drive-evidence-2026-12-22-v0681-0681-dev-k8s-75e6e273).
Lineage: SPEC-020 (park/resume), SPEC-030 R-3 (confirm-bridge action), SPEC-031
R-1/R-4 (expiry as an outcome; resolved-record answers), SPEC-036 R-2 (the
always-complete pending inbox), SPEC-006 (session durability).

## 1. Question and recommendation

> The SPEC-086 full-drive exposed two approval-lifecycle behaviors: (F-1) a
> parked confirmation whose live session was TTL-evicted stays `pending` in the
> durable store forever and shows in the approver inbox as an item that 404s on
> approve; (F-2) a parked **read-only** call bridges to `tools:mutate` and
> demands a designated approver, because the confirm-bridge action is derived
> from the **whole toolkit's** risk map, not the parked batch. Are these
> defects, what are the fix options, and what stays deliberately conservative?

Recommendation: **one small hardening spec** (number assigned at its own
drafting) with two behavior changes, each independent and separately testable:

1. **F-1:** expire durable pending records past the confirmation TTL
   (sweep + lazy confirm-route reconciliation), so the inbox never carries an
   unconfirmable item and expiry is recorded as an outcome, not a disappearance.
2. **F-2:** derive `highest_action()` from the **parked batch's own calls** —
   matching its documented SPEC-030 R-3 contract ("the strictest policy action
   in the parked batch") — so a read-only park bridges to `tools:invoke`
   (tier-0, owner-confirmable) while any batch containing a write/admin call
   stays `tools:mutate` (tier_2, distinct approver). No mutation can ride a
   read-tier confirmation (§4).

Both reuse existing vocabulary (`expired` status, `tools:invoke` action); no
contract, schema, policy-bundle, audit-enum, or ADR change. The dev-posture
question of auto-allowing Ansible reads (§3, O-2a) is a **separate** operator
decision, deliberately not bundled.

## 2. Findings and root causes

### F-1 — Orphaned pending confirmation (durable/live consistency defect)

Live evidence (2026-12-21/22, dev-k8s v0.68.1): session
`ses-a81aedc1-e826-4c87-a35d-8d5bc89c65b0` parked confirmation
`b1118d9e-914b-465d-9624-6d61751c1b55` at 17:49:10Z. A ~8.5 h host-sleep gap
exceeded the session store's 1-hour idle TTL
(`session_store.py`, `DEFAULT_SESSION_TTL_SECONDS = 3600.0`), evicting the live
session. The durable `sessions` row survived; the confirmation record stayed
`status='pending'` with no `decided_at` — permanently. The approver inbox
listed it; approving returned 404 `session not found`. (The session's *first*
confirmation `fbf8ae3f` did reach `expired` — only because a route touched it
while the session was still live.)

Root cause chain (all verified in code):

- Durable status leaves `pending` **only** via `mark_resolved`, called from the
  live claim/resolve/expire paths (`confirmation_records.py`;
  `kernel_confirmations.py` `_record_resolution` / `expire_confirmation`).
- Expiry is **request-driven only**: `_reject_if_parked` on a new turn
  (`api/v2/routes.py`) and the confirm route's `is_expired` branch. There is
  **no background sweep** of the durable store.
- `load_pending_inbox()` selects every `status='pending'` confirmation with no
  TTL filter — deliberate, per SPEC-036 R-2 ("an always-complete pending queue;
  hiding parked work must stay impossible").
- The live registry is per-process in-memory by design ("a parked confirmation
  never survives a restart", `hitl_confirmations.py` module docstring), and the
  session store TTL-evicts idle sessions. Once either is gone, **no code path
  can ever transition the durable record** — it is an orphan the inbox must
  show and the confirm route cannot resolve.

The defect is not the eviction (documented dev-store behavior) nor the
always-complete inbox (a ratified invariant); it is that **nothing reconciles
the durable record when its live counterpart is provably gone**.

### F-2 — Read-only park bridges to `tools:mutate` (implementation broader than its contract)

Live evidence: the drive's `ansible.get_environment_health` park (a pure read)
carried `action='tools:mutate'`; the operator's approve was correctly refused
403 `not_a_designated_approver` (audit `confirmation_decided` deny,
`approval_tier=tier_2`, rule `require-approval-tools-mutate`). In the successful
re-drive, the `ansible.get_job` poll's durable record likewise carried
`action='tools:mutate'` and the inbox rendered "mutating / approver required"
for a read. Every read follow-up in the `mutating-dev` posture needs the
designated approver — doubling approval load and mislabeling the card.

Root cause chain:

- Read calls park at all because the permission middleware ASKs every gateway
  tool outside the vetted auto-allow list (`kernel_middleware.py`; dev-k8s adds
  only `http.get` via `AGENT_GATEWAY_TOOL_AUTO_ALLOW_EXTRA`). That park is an
  **admission-vetting gate**, not an approval-tier decision.
- At park time the coordinator passes the **whole toolkit** risk map
  (`kernel_confirmations.py:216`, `risk_levels=self._kernel._toolkit_risk_map(toolkit)`).
  The map legitimately serves per-call risk lookup for the card payload.
- `HitlConfirmationBatch.highest_action()` (`hitl_confirmations.py:222-238`)
  then takes the strictest action over **every value in that map** — while its
  docstring says "the strictest policy action **in the parked batch**
  (SPEC-030 R-3)". In `mutating-dev` the toolkit contains write tools, so every
  park — read-only included — bridges to `tools:mutate`.
- That one value feeds both the durable record's `action`
  (`kernel_confirmations.py:285`, the inbox badge) and the live bridge's
  `action` (`api/v2/routes.py:1373`, which the gateway's
  `_enforce_approval_tier` reads).

The implementation is broader than its documented contract; the existing test
`test_highest_action_prefers_tools_mutate` pins the broader behavior
*incidentally* — its risk map (`a.read`/`b.write`/`c.admin`) does not even
contain the batch's own tool (`k8s.restart_service`), so batch-scoped
derivation would return `None` on that fixture. The test must be re-pinned
deliberately under ratification, not silently.

## 3. Options

### F-1

- **O-1a — TTL-based durable expiry (recommended).** A sweep (background task
  or inbox-load-triggered) marks pending confirmation records with
  `parked_at < now - hitl_confirm_timeout` as `expired` via the existing
  `mark_resolved` (decider `None`, decision `None` — the same shape the live
  expiry writes). A past-TTL record is **definitionally unconfirmable**: the
  live path 410s it, an evicted session 404s it. Expiring it is truthful
  reconciliation, not hiding parked work — SPEC-036 R-2's invariant protects
  *live* parked work from concealment, not dead records from closure. No
  registry consultation is needed, so the sweep is multi-replica-safe.
- **O-1b — lazy confirm-route reconciliation (recommended, complements O-1a).**
  A confirm targeting a past-TTL pending record whose live entry is gone
  answers **410 expired** (SPEC-031 R-4 posture: an outcome, not an opaque 404)
  and marks the record `expired`. Closes the stale-tab race between sweeps.
- **O-1c — inbox display filter only (rejected).** Hiding past-TTL pending
  rows without resolving them contradicts SPEC-036 R-2 and leaves the durable
  status lying.

Boundary: a **within-TTL** orphan after a pod restart (registry lost, record
still young) is the documented "a parked confirmation never survives a
restart" design and belongs to the SPEC-006/SPEC-063 durability/recovery
family — **out of scope here**, noted for the backlog, not silently widened.

### F-2

- **O-2a — dev-posture config only.** Add the Ansible read tools to
  `AGENT_GATEWAY_TOOL_AUTO_ALLOW_EXTRA` in the dev profile so reads never park
  (the gateway still enforces admission, policy, and audit on every call).
  Zero code change, but it is a **posture** decision (auto-executing reads in
  the mutating-dev demo), does not fix the mislabeled tier for any *other*
  unvetted read, and leaves the contract/implementation mismatch in place.
  Legitimate as a separate operator decision; not a substitute for O-2b.
- **O-2b — batch-scoped derivation (recommended).** `highest_action()`
  iterates the parked batch's own calls (per-call `risk_levels` lookup, the
  same lookup `pending_calls_payload()` already does) instead of the whole
  map. Read-only park → `tools:invoke` → the canonical bundle's allow rule →
  the owner may confirm their own read park, exactly the tier-0 posture
  auto-allowed reads already enjoy. Mixed or write/admin batches stay
  `tools:mutate` (strictest **within the batch**); task-tool batches stay
  `None` (implicit no-rule path). The durable badge and the live bridge fix
  together because both consume the one value. Requires re-pinning
  `test_highest_action_prefers_tools_mutate` with a fixture whose map contains
  the batch's tools, plus a new read-only-batch-in-mutating-toolkit regression
  test.
- **O-2c — keep behavior, fix the docstring.** Zero behavior change; the
  approval friction and the "mutating" badge on reads stay. Honest, but pays
  the friction forever to guard a risk §4 shows is already gated per-call.

## 4. Security analysis (why O-2b grants no new authority)

- The confirm bridge's tier check is **defense-in-depth over the per-call
  gate**, not the only gate. On resume, only the exact confirmed calls carry
  `ToolCallState.ALLOWED`; any *subsequent* mutating call re-traverses the
  permission middleware, ASKs, and parks its **own** card
  (`kernel_middleware.py`). A read-tier confirmation can never admit a write.
- The tool-gateway still evaluates `tools:mutate` allow/deny on the
  confirmer's delegated token at dispatch (SPEC-021 unchanged), and the
  signed-execution / isolated-worker / durable-claim path is untouched.
- Browser-flow authority (SPEC-051 R-1) is unchanged: a flow batch contains
  its writes, so its strictest within-batch action stays `tools:mutate`.
- The SPEC-074 executor→human-approver disjointness rule matches on
  `tools:mutate` and is unaffected: executor staging batches carry a write.
- O-1a/O-1b only ever write `expired` — a terminal, non-authorizing outcome
  already in the vocabulary; `mark_resolved` is claim-once (a resolved record
  is never rewritten), so a racing approve cannot be downgraded.

SPEC-018 four-point gate: no new orchestration edge, no new identity/token
edge, no autonomy change, no contract change (the `action`/`status` values are
existing vocabulary; `agent-stream-event` and `execution-request`
byte-unchanged). **No ADR needed.**

## 5. Open questions for ratification

- **Q-1 (F-1 shape):** adopt O-1a + O-1b? Sweep trigger preference:
  inbox-load-triggered (no new background task, dev-simple) vs periodic
  background sweep (bounded staleness even with an idle inbox). *Recommend:
  inbox-load-triggered plus the lazy route reconciliation; a background task
  only if the operator wants bounded staleness.*
- **Q-2 (F-2 shape):** adopt O-2b batch-scoped derivation (behavior change,
  test re-pin) vs O-2c doc-only? *Recommend O-2b.*
- **Q-3 (dev posture, separate):** also auto-allow the Ansible read tools in
  the dev profile (O-2a)? *Recommend leaving out of this spec — with O-2b the
  read park is owner-confirmable, which keeps the visible confirmation demo
  while removing the approver bottleneck.*
- **Q-4 (packaging):** one spec covering both findings (they share the
  confirmation lifecycle and the same test surfaces) vs two. *Recommend one;
  target version assigned at approval (next MINOR, v0.69.0 candidate).*
- **Q-5 (scope boundary):** confirm within-TTL restart recovery stays out of
  scope (documented design; SPEC-006/063 family). *Recommend yes.*

## 6. What this memo does not authorize

No implementation, spec promotion, spec number reservation, ADR, policy-bundle
edit, contract/schema change, deployment, commit/push, or version bump. The
promotion trigger is operator ratification of Q-1..Q-5; the spec is then
drafted under the house SDD flow with its own approval gate.