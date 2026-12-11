-- ЗАУМ's model API: each side's model pointer and every call's usage (docs/BEINGS.md, "Models").
-- Applied as zaum_models, in one transaction. The model doctor's history is restored separately into the
-- schema `history` (tools/carry_model_history.sh) and is read-only here.

CREATE SCHEMA models;

CREATE TABLE models.migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
INSERT INTO models.migrations (name) VALUES ('001_models');

-- Append-only: a side's current pointer is its latest row. Only the creator at birth, and after that the
-- model doctor, write here; the API enforces who.
CREATE TABLE models.pointers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    being text NOT NULL,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
    route text NOT NULL CHECK (route ~ '^[^/]+/[^/]+/[^/]+$'),
    fallbacks text[] NOT NULL DEFAULT '{}',
    set_by text NOT NULL,
    reason text NOT NULL,
    source jsonb NOT NULL DEFAULT '{}'::jsonb,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX pointers_current ON models.pointers (being, side, id DESC);

CREATE VIEW models.current_pointers AS
    SELECT DISTINCT ON (being, side) * FROM models.pointers ORDER BY being, side, id DESC;

-- One row per call: who, which route was asked for and which answered, outcome, tokens, latency and cost.
-- Prompt and response text are not kept: an outside's calls carry its private archive.
CREATE TABLE models.calls (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    being text NOT NULL,
    side text NOT NULL,
    pointer_id bigint REFERENCES models.pointers (id),
    route text,
    attempts jsonb NOT NULL,
    ok boolean NOT NULL,
    error text,
    latency_ms integer,
    prompt_tokens integer,
    completion_tokens integer,
    cost_usd numeric,
    finish_reason text,
    provider_request_id text
);
CREATE INDEX calls_by_caller ON models.calls (being, side, at);

CREATE FUNCTION models.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER pointers_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON models.pointers
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
CREATE TRIGGER calls_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON models.calls
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();

GRANT USAGE ON SCHEMA models TO zaum_model_api;
GRANT SELECT, INSERT ON models.pointers, models.calls TO zaum_model_api;
GRANT SELECT ON models.current_pointers TO zaum_model_api;
