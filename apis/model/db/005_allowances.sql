-- Funded work is priced and reserved before it is dispatched (issue #96; the human, 2026-11-14: "you're told what the
-- price will be upfront"). An allowance is a budget a side spends from: a standing one per being and side, or one a
-- request carries (an inside's ask to its outside). Each provider attempt reserves its quoted upper bound before
-- the call; the reservation then settles to measured usage at the quoted prices, or stays unknown when the outcome is uncertain.
-- An allowance that cannot cover the next reservation refuses it, with no provider call. Nothing here has a live
-- default: allowances exist only when someone sets them, with who and why.
-- Applied as zaum_models, in one transaction:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/005_allowances.sql

CREATE TABLE models.allowances (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    being text NOT NULL,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
    scope text NOT NULL CHECK (scope IN ('standing', 'request')),
    request_ref text,                           -- for a request allowance: what it pays for (e.g. a work id)
    parent_id bigint REFERENCES models.allowances (id),  -- a request allowance also spends its side's standing one
    budget_usd numeric(14, 6) NOT NULL CHECK (budget_usd >= 0),
    reserved_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
    settled_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (settled_usd >= 0),
    unknown_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (unknown_usd >= 0),
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'stopped')),
    set_by text NOT NULL,
    reason text NOT NULL,
    stopped_by text,
    stop_reason text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((scope = 'request') = (request_ref IS NOT NULL)),
    CHECK ((scope = 'request') = (parent_id IS NOT NULL)),
    CHECK ((state = 'stopped') = (stopped_by IS NOT NULL AND stop_reason IS NOT NULL))
);
-- One standing allowance per being and side.
CREATE UNIQUE INDEX allowances_one_standing ON models.allowances (being, side) WHERE scope = 'standing';

CREATE TABLE models.reservations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    allowance_id bigint NOT NULL REFERENCES models.allowances (id),
    route text NOT NULL,
    quote jsonb NOT NULL,                       -- prices, their rows and time, token bounds, assumptions
    bound_usd numeric(14, 6) NOT NULL CHECK (bound_usd >= 0),
    state text NOT NULL DEFAULT 'reserved' CHECK (state IN ('reserved', 'settled', 'unknown', 'released')),
    usage_cost_usd numeric(14, 6),              -- measured usage x quoted prices, rounded up; not the invoice
    call_id bigint,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_at timestamptz,
    CHECK ((state = 'settled') = (usage_cost_usd IS NOT NULL)),
    CHECK ((state = 'reserved') = (closed_at IS NULL))
);
CREATE INDEX reservations_open ON models.reservations (allowance_id) WHERE state = 'reserved';

GRANT SELECT, INSERT, UPDATE ON models.allowances, models.reservations TO zaum_model_api;
GRANT SELECT ON models.allowances, models.reservations TO zaum_models_reader;

INSERT INTO models.migrations (name) VALUES ('005_allowances');
