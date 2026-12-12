-- Scripted rehearsals (scripted-mock-tools, ratified 2026-11-15). A rehearsal pins one script by its SHA-256 before
-- it starts. Each chat call from the rehearsing being to a script/... route gets that script's next answer for its
-- side, in order, and is recorded as a step. A call the script does not cover, or one that fails the step's
-- expectations, is recorded and ends the rehearsal: there is no default answer. The owner (zaum_models) opens and
-- stops rehearsals; the model API may only record steps and end a rehearsal it ran to failure or completion.
-- Applied as zaum_models, in one transaction:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/013_rehearsals.sql

CREATE TABLE models.rehearsals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    being text NOT NULL,
    script jsonb NOT NULL,
    script_sha256 text NOT NULL CHECK (script_sha256 ~ '^[0-9a-f]{64}$'),
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'completed', 'failed', 'stopped')),
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    opened_by text NOT NULL,
    ended_at timestamptz,
    end_reason text,
    CHECK ((state = 'open') = (ended_at IS NULL AND end_reason IS NULL))
);
CREATE UNIQUE INDEX rehearsals_one_open_per_being ON models.rehearsals (being) WHERE state = 'open';

CREATE TABLE models.rehearsal_steps (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rehearsal_id bigint NOT NULL REFERENCES models.rehearsals (id),
    side text NOT NULL,
    step integer NOT NULL CHECK (step >= 0),
    kind text NOT NULL,
    request_last jsonb NOT NULL,               -- the request's last message, as the being sent it
    offered_tools text[] NOT NULL,
    answer jsonb,                              -- the scripted answer; NULL when the step failed
    failure text,                              -- why the call was not answered; ends the rehearsal
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (rehearsal_id, side, step),
    CHECK ((answer IS NULL) <> (failure IS NULL))
);
CREATE TRIGGER rehearsal_steps_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON models.rehearsal_steps
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();

GRANT SELECT ON models.rehearsals, models.rehearsal_steps TO zaum_model_api, zaum_models_reader;
GRANT UPDATE (state, ended_at, end_reason) ON models.rehearsals TO zaum_model_api;
GRANT INSERT ON models.rehearsal_steps TO zaum_model_api;

INSERT INTO models.migrations (name) VALUES ('013_rehearsals');
