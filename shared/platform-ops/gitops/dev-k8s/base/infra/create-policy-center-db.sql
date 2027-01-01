-- Create the empty policy_center database for the SPEC-089 approval queue.
-- Runs on fresh clusters via /docker-entrypoint-initdb.d; existing clusters
-- are covered by sync-policy-center-secrets.sh (idempotent CREATE DATABASE).
-- The dedicated policy_center role, its generated password, and database
-- ownership are applied by that script at deploy time — never committed
-- (the SPEC-070 custody pattern).
CREATE DATABASE policy_center;