-- policy-center approval queue (SPEC-089 R-2, v1).
--
-- Additive migration: one new table in policy-center's own dedicated
-- database (OQ-2). The approval resource is distinct from an execution /
-- operation — nothing is executed by this service.
--
-- Lifecycle hardening reuses the SPEC-087 patterns:
--   * idempotency_key UNIQUE — create-dedupe for free, race included
--     (insert-or-return on the unique constraint);
--   * claim-once decide — a conditional UPDATE guarded on
--     status = 'pending' AND expires_at > now(), so a settled record is
--     never overwritten and a past-TTL pending can never be granted;
--   * TTL-as-authority expiry — pending rows past expires_at close to
--     'expired' via the same claim-once guard (startup sweep + lazy
--     reconciliation), never a false 'expired' over an 'approved'.
--
-- The product copy lives at
-- products/policy-center/src/policy_center/contracts/policy-center-approvals-v1.sql
-- (byte-identical; a parity test pins it, the execution-ledger pattern).

CREATE TABLE IF NOT EXISTS policy_center_approvals (
    approval_id         TEXT PRIMARY KEY,
    idempotency_key     TEXT NOT NULL UNIQUE,
    status              TEXT NOT NULL,
    tool                TEXT NOT NULL,
    target              JSONB,
    requested_by        TEXT NOT NULL,
    on_behalf_of        TEXT,
    reason              TEXT,
    approver            TEXT,
    policy_matched_rule TEXT,
    created_at          TIMESTAMPTZ NOT NULL,
    expires_at          TIMESTAMPTZ NOT NULL,
    decided_at          TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_policy_center_approvals_status
    ON policy_center_approvals (status, expires_at);