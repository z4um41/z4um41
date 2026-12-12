SET ROLE prime;
-- prime's sessions and internal dialogue (docs/BEINGS.md, "The internal dialogue" and "A session").
-- Applied as prime, in one transaction: psql -v ON_ERROR_STOP=1 --single-transaction -f this file.
-- Requires the role prime_outside (beings/prime/db/roles.sql).

CREATE SCHEMA being;

CREATE TABLE being.migrations (
    name text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO being.migrations (name) VALUES ('001_dialogue');

-- A session starts at the inside and ends when the inside stops. `cause` is what woke the inside;
-- `ending` records how the session ended, including a failure.
CREATE TABLE being.sessions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cause jsonb NOT NULL,
    ended_at timestamptz,
    ending jsonb,
    CHECK ((ended_at IS NULL) = (ending IS NULL))
);

-- The internal dialogue: append-only, ordered within its session. `refs` points at what a turn rests on,
-- such as archived tool results.
CREATE TABLE being.dialogue (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id bigint NOT NULL REFERENCES being.sessions (id),
    seq integer NOT NULL,
    speaker text NOT NULL CHECK (speaker IN ('inside', 'outside')),
    body text NOT NULL CHECK (length(body) > 0),
    refs jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (session_id, seq)
);

-- Numbers each turn and refuses turns in an ended session. SECURITY DEFINER so the outside can append
-- without holding UPDATE on sessions, which the row lock would otherwise need.
CREATE FUNCTION being.dialogue_number() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
DECLARE
    ended timestamptz;
BEGIN
    SELECT ended_at INTO ended FROM being.sessions WHERE id = NEW.session_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'session % does not exist', NEW.session_id;
    END IF;
    IF ended IS NOT NULL THEN
        RAISE EXCEPTION 'session % ended at %', NEW.session_id, ended;
    END IF;
    SELECT coalesce(max(seq), 0) + 1 INTO NEW.seq FROM being.dialogue WHERE session_id = NEW.session_id;
    NEW.created_at := clock_timestamp();
    RETURN NEW;
END $$;

CREATE TRIGGER dialogue_number BEFORE INSERT ON being.dialogue
    FOR EACH ROW EXECUTE FUNCTION being.dialogue_number();

-- Wakes whichever side is listening; the payload names the turn, not its content.
CREATE FUNCTION being.dialogue_notify() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('prime_dialogue',
                      json_build_object('session', NEW.session_id, 'seq', NEW.seq, 'speaker', NEW.speaker)::text);
    RETURN NULL;
END $$;

CREATE TRIGGER dialogue_notify AFTER INSERT ON being.dialogue
    FOR EACH ROW EXECUTE FUNCTION being.dialogue_notify();

CREATE FUNCTION being.refuse_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;

-- Statement-level, so an UPDATE or DELETE fails loud even when row-level security hides every row from it.
CREATE TRIGGER dialogue_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.dialogue
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

CREATE TRIGGER sessions_never_truncated BEFORE TRUNCATE ON being.sessions
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

-- A session may be ended once; nothing else about it changes, and it is never deleted.
CREATE FUNCTION being.session_end_once() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sessions are never deleted';
    END IF;
    IF OLD.ended_at IS NOT NULL THEN
        RAISE EXCEPTION 'session % already ended', OLD.id;
    END IF;
    IF NEW.id <> OLD.id OR NEW.started_at <> OLD.started_at OR NEW.cause <> OLD.cause THEN
        RAISE EXCEPTION 'only ended_at and ending of a session can change';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER session_end_once BEFORE UPDATE OR DELETE ON being.sessions
    FOR EACH ROW EXECUTE FUNCTION being.session_end_once();

-- Each side speaks only as itself. FORCE applies the policies to prime, the owner, as well.
ALTER TABLE being.dialogue ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.dialogue FORCE ROW LEVEL SECURITY;
CREATE POLICY read_all ON being.dialogue FOR SELECT TO prime, prime_outside USING (true);
CREATE POLICY inside_speaks ON being.dialogue FOR INSERT TO prime WITH CHECK (speaker = 'inside');
CREATE POLICY outside_speaks ON being.dialogue FOR INSERT TO prime_outside WITH CHECK (speaker = 'outside');

-- The outside reads sessions and the dialogue, and appends its own turns. Nothing else in prime's store.
GRANT USAGE ON SCHEMA being TO prime_outside;
GRANT SELECT ON being.sessions TO prime_outside;
GRANT SELECT, INSERT ON being.dialogue TO prime_outside;
