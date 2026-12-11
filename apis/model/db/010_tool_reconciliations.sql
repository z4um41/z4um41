-- The owner's reconciliation of a tool admission whose outcome was uncertain (#96, #97). An uncertain call stays
-- counted with its whole reservation; only the owner can settle it, after checking what actually happened:
-- 'known' (it completed; optionally with its cost) or 'lost' (it did not take effect). Each reconciliation is an
-- immutable receipt keyed by the owner command's operation, written in the same transaction as the settlement.
-- Applied as zaum_models, in one transaction.

CREATE TABLE models.tool_reconciliations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    admission_id bigint NOT NULL UNIQUE REFERENCES models.tool_admissions (id),
    operation text NOT NULL UNIQUE,
    resolution text NOT NULL CHECK (resolution IN ('known', 'lost')),
    usd numeric(14, 6) CHECK (usd >= 0),
    actor text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (resolution = 'known' OR usd IS NULL)
);
CREATE TRIGGER tool_reconciliations_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON models.tool_reconciliations
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
-- Only owner tooling (zaum_models) reconciles; the API reads.
GRANT SELECT ON models.tool_reconciliations TO zaum_model_api, zaum_models_reader;

-- A reconciled admission is over: it has a finish time and keeps its uncertain settlement as given. 009's checks
-- were unnamed, so they are found by their definition and replaced.
DO $$
DECLARE c record;
BEGIN
    FOR c IN SELECT conname FROM pg_constraint WHERE conrelid = 'models.tool_admissions'::regclass AND contype = 'c'
             AND (pg_get_constraintdef(oid) LIKE '%''admitted''%''uncertain''%'
                  OR pg_get_constraintdef(oid) LIKE '%''finished''%finished_at IS NOT NULL%'
                  OR pg_get_constraintdef(oid) LIKE '%settle_outcome IS NOT NULL%') LOOP
        EXECUTE format('ALTER TABLE models.tool_admissions DROP CONSTRAINT %I', c.conname);
    END LOOP;
END $$;
ALTER TABLE models.tool_admissions ADD CONSTRAINT tool_admissions_state
    CHECK (state IN ('admitted', 'started', 'finished', 'uncertain', 'reconciled'));
ALTER TABLE models.tool_admissions ADD CONSTRAINT tool_admissions_finished
    CHECK ((state IN ('finished', 'reconciled')) = (finished_at IS NOT NULL AND seconds IS NOT NULL));
ALTER TABLE models.tool_admissions ADD CONSTRAINT tool_admissions_settled
    CHECK ((state IN ('finished', 'uncertain', 'reconciled')) = (settle_outcome IS NOT NULL));

INSERT INTO models.migrations (name) VALUES ('010_tool_reconciliations');
