-- Work on ЗАУМ's own machines costs nothing per call but is still bounded (#96): a standing allowance states how
-- many owned-route calls and how many seconds of them it may use per rolling hour. Until the owner sets both, owned
-- routes are refused for that side; there is no default. Each owned call reserves a duration before dispatch (its
-- wait is held to it) and records its actual seconds when it ends. An unfinished call keeps its whole reservation
-- counted until it is finished or reconciled: a lost process is not evidence the work stopped.
-- Applied as zaum_models, in one transaction.

ALTER TABLE models.allowances ADD COLUMN owned_calls_per_hour integer CHECK (owned_calls_per_hour >= 0);
ALTER TABLE models.allowances ADD COLUMN owned_seconds_per_hour integer CHECK (owned_seconds_per_hour >= 0);

CREATE TABLE models.owned_calls (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    allowance_id bigint NOT NULL REFERENCES models.allowances (id),  -- the standing allowance that bounds it
    route text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reserved_seconds numeric(12, 3) NOT NULL CHECK (reserved_seconds > 0),
    finished_at timestamptz,
    seconds numeric(12, 3) CHECK (seconds >= 0),
    CHECK ((finished_at IS NULL) = (seconds IS NULL))
);
CREATE INDEX owned_calls_recent ON models.owned_calls (allowance_id, started_at);
CREATE INDEX owned_calls_outstanding ON models.owned_calls (allowance_id) WHERE finished_at IS NULL;

GRANT SELECT, INSERT, UPDATE ON models.owned_calls TO zaum_model_api;
GRANT SELECT ON models.owned_calls TO zaum_models_reader;

INSERT INTO models.migrations (name) VALUES ('007_owned_limits');
