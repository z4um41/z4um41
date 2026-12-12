-- Shared standard-Inside store in zaum_models. Apply as postgres after verified backup.

BEGIN;

CREATE ROLE zaum_inside_store NOLOGIN;

GRANT zaum_inside_store TO zaum_api;

CREATE SCHEMA being;

GRANT USAGE ON SCHEMA being TO zaum_inside_store;

CREATE FUNCTION being.proposal_id(p_installation text, p_being text, p_side text, p_tool text, p_definition text,
                                  p_purpose text, p_expires_in_s integer, p_no_expiry boolean) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT encode(sha256(convert_to(jsonb_build_array(p_installation, p_being, p_side, p_tool, p_definition, p_purpose,
                                                      p_expires_in_s, p_no_expiry)::text, 'UTF8')), 'hex')
$$;

CREATE TABLE being.sessions (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cause jsonb NOT NULL,
    ended_at timestamptz,
    ending jsonb,
    CHECK ((ended_at IS NULL) = (ending IS NULL))
);

ALTER TABLE being.sessions ADD UNIQUE (being,id);

ALTER TABLE being.sessions ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.sessions FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.sessions TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

CREATE TABLE being.dialogue (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id bigint NOT NULL ,
    seq integer NOT NULL,
    speaker text NOT NULL CHECK (speaker IN ('inside', 'outside')),
    body text NOT NULL CHECK (length(body) > 0),
    refs jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (being, session_id, seq)
);

ALTER TABLE being.dialogue ADD UNIQUE (being,id);

ALTER TABLE being.dialogue ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.dialogue FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.dialogue TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

ALTER TABLE being.dialogue ADD FOREIGN KEY (being,session_id) REFERENCES being.sessions(being,id);

CREATE TABLE being.work (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side = 'inside'),
    state text NOT NULL CHECK (state IN ('running', 'retrying', 'ended', 'failed')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempt integer NOT NULL DEFAULT 1,
    -- Who holds the work, and until when; a lease that runs out lets another worker continue it.
    owner text,
    lease_until timestamptz,
    next_try_at timestamptz,
    -- The turn so far, after the system context, which is rebuilt each attempt: model messages and their steps,
    -- appended as they happen.
    messages jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(messages) = 'array'),
    steps jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(steps) = 'array'),
    session_id bigint ,
    note text,
    error text,
    finished_at timestamptz,
    CHECK ((state IN ('ended', 'failed')) = (finished_at IS NOT NULL))
);

ALTER TABLE being.work ADD UNIQUE (being,id);

ALTER TABLE being.work ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.work FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.work TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

ALTER TABLE being.work ADD FOREIGN KEY (being,session_id) REFERENCES being.sessions(being,id);

CREATE TABLE being.queue (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side = 'inside'),
    source_key text NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- The work that took it, and on which attempt: an event taken on a later attempt joined a turn in progress.
    work_id bigint ,
    taken_on_attempt integer,
    UNIQUE (being, side, source_key),
    CHECK ((work_id IS NULL) = (taken_on_attempt IS NULL))
);

ALTER TABLE being.queue ADD UNIQUE (being,id);

ALTER TABLE being.queue ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.queue FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.queue TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

ALTER TABLE being.queue ADD FOREIGN KEY (being,work_id) REFERENCES being.work(being,id);

CREATE TABLE being.loop_turns (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side = 'inside'),
    -- The session the turn belongs to, if any; an inside turn over Matrix messages may have none.
    session_id bigint ,
    started_at timestamptz NOT NULL,
    ended_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- What woke the side: Matrix events, or the dialogue turn it answers.
    trigger jsonb NOT NULL,
    -- In order: {"model": {call_id, route, fallback_used, finish_reason, usage, cost_usd, content}} and
    -- {"tool": {name, arguments, result}}.
    steps jsonb NOT NULL CHECK (jsonb_typeof(steps) = 'array'),
    -- The text the side finished with: for the inside, its private note.
    note text,
    -- ended, model_unreachable or failed; error holds the failure, in full.
    outcome text NOT NULL CHECK (outcome IN ('ended', 'model_unreachable', 'failed')),
    error text,
    cost_usd numeric,
    work_id bigint,
    CHECK (ended_at >= started_at)
);

ALTER TABLE being.loop_turns ADD UNIQUE (being,id);

ALTER TABLE being.loop_turns ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.loop_turns FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.loop_turns TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

ALTER TABLE being.loop_turns ADD FOREIGN KEY (being,session_id) REFERENCES being.sessions(being,id);

ALTER TABLE being.loop_turns ADD FOREIGN KEY (being,work_id) REFERENCES being.work(being,id);

CREATE TABLE being.summaries (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side = 'inside'),
    scope text NOT NULL,
    level integer NOT NULL CHECK (level >= 0),
    -- What it covers, oldest first: item keys (such as dialogue seq) at level 0, summary ids above.
    covers jsonb NOT NULL CHECK (jsonb_typeof(covers) = 'array' AND jsonb_array_length(covers) > 0),
    text text NOT NULL CHECK (length(text) > 0),
    route text,
    call_id bigint,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE being.summaries ADD UNIQUE (being,id);

ALTER TABLE being.summaries ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.summaries FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.summaries TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

CREATE TABLE being.schedule (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    text text NOT NULL CHECK (length(text) > 0),
    room_id text NOT NULL,
    first_at timestamptz NOT NULL,
    -- Repeats every so many seconds when set; once when null.
    every_s integer CHECK (every_s IS NULL OR every_s >= 60),
    next_at timestamptz,
    sent_count integer NOT NULL DEFAULT 0,
    last_sent_at timestamptz,
    last_event text,
    cancelled_at timestamptz,
    why text
);

ALTER TABLE being.schedule ADD UNIQUE (being,id);

ALTER TABLE being.schedule ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.schedule FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.schedule TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

CREATE TABLE being.work_recoveries (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_id bigint NOT NULL ,
    operation text NOT NULL,           -- the owner command that did it: a Matrix event or a host invocation
    stop_kind text NOT NULL CHECK (stop_kind IN ('allowance_refused', 'context_unfit')),
    stop_sha256 text NOT NULL CHECK (stop_sha256 ~ '^[0-9a-f]{64}$'),
    stop_position integer NOT NULL CHECK (stop_position >= 1),   -- the stop step's 1-based place in work.steps
    actor text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    recovered_txid bigint NOT NULL DEFAULT txid_current(),
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (being, work_id, stop_sha256)             -- one stop is lifted once; a later stop needs its own confirmation
);

ALTER TABLE being.work_recoveries ADD UNIQUE (being,id);

ALTER TABLE being.work_recoveries ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.work_recoveries FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.work_recoveries TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

ALTER TABLE being.work_recoveries ADD FOREIGN KEY (being,work_id) REFERENCES being.work(being,id);

CREATE TABLE being.tool_proposals (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{64}$'),
    installation text NOT NULL CHECK (installation <> ''),
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    side text NOT NULL CHECK (side = 'inside'),
    tool text NOT NULL CHECK (tool ~ '^[a-z][a-z0-9_]{0,63}$'),
    definition_sha256 text NOT NULL CHECK (definition_sha256 ~ '^[0-9a-f]{64}$'),
    purpose text NOT NULL CHECK (btrim(purpose) <> ''),
    expires_in_s integer CHECK (expires_in_s IS NULL OR expires_in_s > 0),
    no_expiry boolean NOT NULL,
    proposed_by text NOT NULL,
    proposed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((expires_in_s IS NULL) = no_expiry),
    CHECK (id = being.proposal_id(installation, being, side, tool, definition_sha256, purpose, expires_in_s, no_expiry))
);

ALTER TABLE being.tool_proposals ADD UNIQUE (being,id);

ALTER TABLE being.tool_proposals ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.tool_proposals FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.tool_proposals TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

CREATE TABLE being.tool_grants (
    being text NOT NULL DEFAULT current_setting('zaum.being') REFERENCES api.beings(being),
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id text NOT NULL ,
    tool text NOT NULL,
    definition_sha256 text NOT NULL,
    operation text NOT NULL,
    granted_by text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz,                      -- NULL only for a proposal that explicitly asked for no expiry
    revoked_at timestamptz,
    revoke_operation text UNIQUE,
    revoked_by text,
    revoke_surface text,
    revoke_reason text,
    CHECK ((revoked_at IS NULL) = (revoke_operation IS NULL) AND (revoked_at IS NULL) = (revoked_by IS NULL)
           AND (revoked_at IS NULL) = (revoke_surface IS NULL) AND (revoked_at IS NULL) = (revoke_reason IS NULL))
);

ALTER TABLE being.tool_grants ADD UNIQUE (being,id);

ALTER TABLE being.tool_grants ENABLE ROW LEVEL SECURITY;

ALTER TABLE being.tool_grants FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant ON being.tool_grants TO zaum_inside_store USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));

ALTER TABLE being.tool_grants ADD FOREIGN KEY (being,proposal_id) REFERENCES being.tool_proposals(being,id);

CREATE UNIQUE INDEX work_one_active_per_side ON being.work(being,side) WHERE state IN ('running','retrying');

CREATE UNIQUE INDEX summaries_once ON being.summaries(being,side,scope,level,(covers->>0));

CREATE INDEX queue_waiting ON being.queue(being,side,id) WHERE work_id IS NULL;

CREATE FUNCTION being.refuse_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;

CREATE FUNCTION being.queue_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.work_id IS NOT NULL OR NEW.work_id IS NULL
       OR (NEW.side, NEW.source_key, NEW.kind, NEW.payload, NEW.queued_at)
          IS DISTINCT FROM (OLD.side, OLD.source_key, OLD.kind, OLD.payload, OLD.queued_at) THEN
        RAISE EXCEPTION 'a queued event is only ever taken, once';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION being.work_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.side, NEW.created_at) IS DISTINCT FROM (OLD.side, OLD.created_at) THEN
        RAISE EXCEPTION 'work % cannot change side or creation time', OLD.id;
    END IF;
    IF OLD.state IN ('ended', 'failed') THEN
        RAISE EXCEPTION 'work % is %', OLD.id, OLD.state;
    END IF;
    IF NOT ((OLD.state = 'running' AND NEW.state IN ('running', 'retrying', 'ended', 'failed'))
            OR (OLD.state = 'retrying' AND NEW.state IN ('running', 'failed'))) THEN
        RAISE EXCEPTION 'work % cannot go from % to %', OLD.id, OLD.state, NEW.state;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION being.schedule_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.id, NEW.created_at, NEW.text, NEW.room_id, NEW.first_at, NEW.every_s)
       IS DISTINCT FROM (OLD.id, OLD.created_at, OLD.text, OLD.room_id, OLD.first_at, OLD.every_s) THEN
        RAISE EXCEPTION 'a scheduled message changes only by being delivered or cancelled';
    END IF;
    IF OLD.cancelled_at IS NOT NULL THEN
        RAISE EXCEPTION 'scheduled message % was cancelled', OLD.id;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION being.latest_stop(steps jsonb) RETURNS TABLE (kind text, sha256 text, step jsonb, place integer)
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN elem ? 'allowance_refused' THEN 'allowance_refused' ELSE 'context_unfit' END,
           encode(sha256(convert_to(ord::text || ':' || elem::text, 'UTF8')), 'hex'), elem, ord::integer
    FROM jsonb_array_elements(steps) WITH ORDINALITY AS t(elem, ord)
    WHERE elem ? 'allowance_refused' OR elem ? 'context_unfit'
    ORDER BY ord DESC LIMIT 1
$$;

CREATE TRIGGER changes BEFORE UPDATE ON being.queue FOR EACH ROW EXECUTE FUNCTION being.queue_change();

CREATE TRIGGER changes BEFORE UPDATE ON being.work FOR EACH ROW EXECUTE FUNCTION being.work_change();

CREATE TRIGGER changes BEFORE UPDATE ON being.schedule FOR EACH ROW EXECUTE FUNCTION being.schedule_change();

CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON being.loop_turns FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON being.summaries FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON being.work_recoveries FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON being.tool_proposals FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

GRANT SELECT ON ALL TABLES IN SCHEMA being TO zaum_inside_store;

GRANT INSERT ON being.queue,being.work,being.loop_turns,being.summaries,being.schedule TO zaum_inside_store;

GRANT UPDATE ON being.queue,being.work,being.schedule TO zaum_inside_store;

GRANT USAGE ON ALL SEQUENCES IN SCHEMA being TO zaum_inside_store;

CREATE TABLE being.runtime_state (
 being text PRIMARY KEY REFERENCES api.beings(being),
 revision bigint NOT NULL DEFAULT 0,
 state jsonb NOT NULL,
 self_text text NOT NULL,
 dialogue_stop jsonb,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE being.runtime_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.runtime_state FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON being.runtime_state TO zaum_inside_store
 USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));
GRANT SELECT, UPDATE ON being.runtime_state TO zaum_inside_store;


INSERT INTO models.migrations(name) VALUES ('009_shared_inside_store');

COMMIT;
