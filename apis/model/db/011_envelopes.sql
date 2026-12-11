-- One installation-wide envelope that every funded attempt also draws on (#96, #99). Per-side allowances cap each
-- side by the hour; they cannot bound a trial across Prime, Skywatch, both sides and their summaries. The envelope
-- does: a total of reserved+settled+unknown USD, provider attempts (paid and owned-route calls), specialty tool
-- executions, and an end time. With no open envelope, every funded call is refused: there is no default. Counts
-- never reset on wake, retry, restart or side change; an unknown outcome keeps its count and its USD bound. The
-- owner (zaum_models) opens and stops envelopes; the model API may only move its counters.
-- Applied as zaum_models, in one transaction:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/011_envelopes.sql

CREATE TABLE models.envelopes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    max_usd numeric(14, 6) NOT NULL CHECK (max_usd >= 0),
    max_attempts integer NOT NULL CHECK (max_attempts >= 0),
    max_tool_executions integer NOT NULL CHECK (max_tool_executions >= 0),
    starts_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ends_at timestamptz NOT NULL,
    reserved_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
    settled_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (settled_usd >= 0),
    unknown_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (unknown_usd >= 0),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    tool_executions integer NOT NULL DEFAULT 0 CHECK (tool_executions >= 0),
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'stopped')),
    set_by text NOT NULL CHECK (btrim(set_by) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    stop_operation text UNIQUE,                  -- the owner command that stopped it
    stopped_by text,
    stop_surface text,
    stop_reason text,
    stopped_at timestamptz,
    CHECK (ends_at > starts_at),
    CHECK ((state = 'stopped') = (stop_operation IS NOT NULL AND stopped_by IS NOT NULL AND stop_surface IS NOT NULL
                                  AND stop_reason IS NOT NULL AND stopped_at IS NOT NULL))
);
CREATE UNIQUE INDEX envelopes_one_open ON models.envelopes ((true)) WHERE state = 'open';

-- Which envelope each charge went to, so its release or settlement returns to the same one.
ALTER TABLE models.reservations ADD COLUMN envelope_id bigint REFERENCES models.envelopes (id);
ALTER TABLE models.owned_calls ADD COLUMN envelope_id bigint REFERENCES models.envelopes (id);
ALTER TABLE models.tool_admissions ADD COLUMN envelope_id bigint REFERENCES models.envelopes (id);

GRANT SELECT ON models.envelopes TO zaum_model_api, zaum_models_reader;
GRANT UPDATE (reserved_usd, settled_usd, unknown_usd, attempts, tool_executions) ON models.envelopes TO zaum_model_api;

INSERT INTO models.migrations (name) VALUES ('011_envelopes');
