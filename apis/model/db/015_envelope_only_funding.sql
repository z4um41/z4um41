-- The envelope is the only funding limit (openspec/changes/envelope-only-funding, approved by the human 2026-11-18).
-- Request allowances are no longer created and no allowance budget caps spending; every funded attempt is still
-- quoted, reserved against the open envelope and settled. Without a request allowance to carry it, each record names
-- the work item it ran for and the inside request that caused it directly, so spend stays attributable per being,
-- side, work item and request. Additive only: no column, row or constraint is dropped, and older rows keep NULL.
-- Applied as zaum_models, in one transaction:  psql -1 -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/015_envelope_only_funding.sql
-- The file also carries its own BEGIN/COMMIT, ledger insert included, so a failure or interruption anywhere leaves
-- nothing applied and nothing recorded. Under -1 psql reports the nested BEGIN and the final COMMIT as warnings
-- ("already a transaction in progress", "no transaction in progress"); the work is still one transaction.

BEGIN;

ALTER TABLE models.calls ADD COLUMN work_ref text CHECK (work_ref ~ '^[A-Za-z0-9._:-]{1,200}$');
ALTER TABLE models.calls ADD COLUMN request_ref text CHECK (request_ref ~ '^[A-Za-z0-9._:-]{1,200}$');
ALTER TABLE models.calls ADD CONSTRAINT calls_request_names_work CHECK (request_ref IS NULL OR work_ref IS NOT NULL);
CREATE INDEX calls_by_request ON models.calls (being, request_ref) WHERE request_ref IS NOT NULL;

ALTER TABLE models.tool_admissions ADD COLUMN work_ref text CHECK (work_ref ~ '^[A-Za-z0-9._:-]{1,200}$');
ALTER TABLE models.tool_admissions ADD COLUMN request_ref text CHECK (request_ref ~ '^[A-Za-z0-9._:-]{1,200}$');
ALTER TABLE models.tool_admissions ADD CONSTRAINT tool_admissions_request_names_work
    CHECK (request_ref IS NULL OR work_ref IS NOT NULL);

INSERT INTO models.migrations (name) VALUES ('015_envelope_only_funding');

COMMIT;
