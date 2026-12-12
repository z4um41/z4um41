-- The memory indexer as its own funding subject (#96). Embedding work for Matrix indexing belongs to no being's side,
-- so it gets one installation-owned subject: being 'memory-indexer', side 'service', standing allowance only, set by
-- the owner like any other. A search is still charged to the verified caller's own side. The memory service connects
-- as zaum_memory_service: trusted installation code with the model API's ledger privileges and nothing more. It
-- cannot open, stop or resize envelopes, set or resize allowances, or touch lifecycle and owner records.
-- The installer creates the role (as postgres) and makes it settable, not inherited, by the memory service's existing
-- peer login (deploy/zaum-memory-api.service runs as zaum_memory):
--   CREATE ROLE zaum_memory_service NOLOGIN;  GRANT zaum_memory_service TO zaum_memory WITH INHERIT FALSE, SET TRUE;
-- (PostgreSQL 16 syntax; on 14/15 use NOINHERIT on zaum_memory instead.) The memory service's ledger pool runs
-- SET ROLE zaum_memory_service on each connection; its own memory pool stays zaum_memory. This file only grants.
-- Applied as zaum_models, in one transaction:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/012_service_subject.sql

ALTER TABLE models.allowances DROP CONSTRAINT allowances_side_check,
    ADD CONSTRAINT allowances_side_check
        CHECK (side IN ('inside', 'outside') OR (side = 'service' AND being = 'memory-indexer' AND scope = 'standing'));
ALTER TABLE models.tool_admissions DROP CONSTRAINT tool_admissions_side_check,
    ADD CONSTRAINT tool_admissions_side_check
        CHECK (side IN ('inside', 'outside') OR (side = 'service' AND being = 'memory-indexer' AND kind = 'embedding'));

GRANT USAGE ON SCHEMA models TO zaum_memory_service;
GRANT SELECT ON models.allowances, models.reservations, models.tool_admissions, models.tool_reconciliations,
    models.envelopes TO zaum_memory_service;
GRANT INSERT, UPDATE ON models.tool_admissions, models.reservations TO zaum_memory_service;
GRANT UPDATE (reserved_usd, settled_usd, unknown_usd) ON models.allowances TO zaum_memory_service;
GRANT UPDATE (reserved_usd, settled_usd, unknown_usd, attempts, tool_executions) ON models.envelopes
    TO zaum_memory_service;

INSERT INTO models.migrations (name) VALUES ('012_service_subject');
