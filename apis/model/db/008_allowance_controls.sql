-- Owner control of allowances leaves a durable, append-only receipt (#97). Every stop and reopen is written in the
-- same transaction as its change: which operation (the Matrix event or host invocation that carried it, unique, so
-- a replay returns the saved receipt and changes nothing), who, through which surface, why, and the allowance's
-- state before and after. A stopped allowance names the receipt that stopped it; a reopen must name that receipt,
-- so an old reopen can't lift a newer stop. Applied as zaum_models, in one transaction.

CREATE TABLE models.allowance_controls (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    allowance_id bigint NOT NULL REFERENCES models.allowances (id),
    operation text NOT NULL UNIQUE,
    verb text NOT NULL CHECK (verb IN ('stop', 'reopen')),
    actor text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    before jsonb NOT NULL,
    after jsonb NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER allowance_controls_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON models.allowance_controls
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();

ALTER TABLE models.allowances ADD COLUMN stop_control_id bigint REFERENCES models.allowance_controls (id);

-- Only owner tooling (zaum_models) controls allowances; the API reads the receipts.
GRANT SELECT ON models.allowance_controls TO zaum_model_api;
GRANT SELECT ON models.allowance_controls TO zaum_models_reader;

INSERT INTO models.migrations (name) VALUES ('008_allowance_controls');
