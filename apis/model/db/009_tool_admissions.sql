-- A specialty tool call (web search, page read, image search, receiver database, archive, embedding) is admitted
-- against the same allowance chain as a model call before it runs (#96). A standing allowance states, per kind, how
-- many calls and seconds it may use per rolling hour, and optionally a price per call; a kind it doesn't name is
-- refused (no default). Each admission is keyed by the caller's operation, so a retried request gets the same
-- admission back, and must be started exactly once before the tool runs, so a reused admission can never authorize
-- a second execution. A started call that ends uncertainly (a timeout, a lost answer) stays counted with its whole
-- reservation until the owner reconciles it. Applied as zaum_models, in one transaction.

ALTER TABLE models.allowances ADD COLUMN tool_limits jsonb CHECK (tool_limits IS NULL OR jsonb_typeof(tool_limits) = 'object');

CREATE TABLE models.tool_admissions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    being text NOT NULL,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
    operation text NOT NULL,                      -- the caller's key for this one tool call (its work and invocation)
    request_sha256 text NOT NULL,                 -- kind, longest_s and funding identity the operation was admitted for
    kind text NOT NULL,
    allowance_id bigint NOT NULL REFERENCES models.allowances (id),   -- what the call spends from (leaf)
    standing_id bigint NOT NULL REFERENCES models.allowances (id),    -- whose tool limits bound it
    reserved_seconds numeric(12, 3) NOT NULL CHECK (reserved_seconds > 0),
    reservation_id bigint REFERENCES models.reservations (id),        -- its USD bound, when the kind is priced
    state text NOT NULL DEFAULT 'admitted' CHECK (state IN ('admitted', 'started', 'finished', 'uncertain')),
    admitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    seconds numeric(12, 3) CHECK (seconds >= 0),
    settle_outcome text CHECK (settle_outcome IN ('known', 'uncertain')),   -- the settlement as given, so a replay
    settle_usd numeric(14, 6) CHECK (settle_usd >= 0),                     -- can be checked exactly; NULL cost = unknown
    UNIQUE (being, side, operation),
    CHECK ((state = 'admitted') = (started_at IS NULL)),
    CHECK ((state = 'finished') = (finished_at IS NOT NULL AND seconds IS NOT NULL)),
    CHECK ((state IN ('finished', 'uncertain')) = (settle_outcome IS NOT NULL)),
    CHECK (settle_outcome IS DISTINCT FROM 'uncertain' OR settle_usd IS NULL)
);
CREATE INDEX tool_admissions_recent ON models.tool_admissions (standing_id, kind, admitted_at);

GRANT SELECT, INSERT, UPDATE ON models.tool_admissions TO zaum_model_api;
GRANT SELECT ON models.tool_admissions TO zaum_models_reader;

INSERT INTO models.migrations (name) VALUES ('009_tool_admissions');
