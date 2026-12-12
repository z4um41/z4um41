-- prime's queue and its turns' state (docs/BEINGS.md, "The queue"). Everything that moves a side, a Matrix message
-- or the other side's turn in the dialogue, is queued here once; a turn of that side's loop is a unit of work that
-- takes every waiting event, saves its progress after each step, and on retry continues from the last saved step.
-- One unit of work per side is active at a time, held by a lease, so turns stay in order however many workers run.
-- Applied as postgres, in one transaction.

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('005_queue');

-- A turn of one side's loop. state moves running -> retrying -> running ... -> ended | failed, and only so.
CREATE TABLE being.work (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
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
    session_id bigint REFERENCES being.sessions (id),
    note text,
    error text,
    finished_at timestamptz,
    CHECK ((state IN ('ended', 'failed')) = (finished_at IS NOT NULL))
);
CREATE UNIQUE INDEX work_one_active_per_side ON being.work (side) WHERE state IN ('running', 'retrying');

-- Something that moves a side. source_key names it where it came from, such as matrix:<event id> or
-- dialogue:<turn id>, so the same thing is queued once however often it is offered.
CREATE TABLE being.queue (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
    source_key text NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- The work that took it, and on which attempt: an event taken on a later attempt joined a turn in progress.
    work_id bigint REFERENCES being.work (id),
    taken_on_attempt integer,
    UNIQUE (side, source_key),
    CHECK ((work_id IS NULL) = (taken_on_attempt IS NULL))
);
CREATE INDEX queue_waiting ON being.queue (side, id) WHERE work_id IS NULL;

ALTER TABLE being.loop_turns ADD COLUMN work_id bigint REFERENCES being.work (id);

-- The only changes allowed: a queued event is taken once, and work moves through its states.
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
CREATE TRIGGER queue_change BEFORE UPDATE ON being.queue FOR EACH ROW EXECUTE FUNCTION being.queue_change();
CREATE TRIGGER queue_no_delete BEFORE DELETE OR TRUNCATE ON being.queue
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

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
CREATE TRIGGER work_change BEFORE UPDATE ON being.work FOR EACH ROW EXECUTE FUNCTION being.work_change();
CREATE TRIGGER work_no_delete BEFORE DELETE OR TRUNCATE ON being.work
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

-- Wakes waiting workers when there is something to take.
CREATE FUNCTION being.queue_notify() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('prime_queue', json_build_object('side', NEW.side)::text);
    RETURN NULL;
END $$;
CREATE TRIGGER queue_notify AFTER INSERT ON being.queue FOR EACH ROW EXECUTE FUNCTION being.queue_notify();
CREATE TRIGGER work_notify AFTER UPDATE ON being.work FOR EACH ROW EXECUTE FUNCTION being.queue_notify();

-- The outside's turns queue themselves for the inside, in the same transaction, so none is missed. (The outside
-- still waits on the dialogue itself; its turns move onto the queue next.) SECURITY DEFINER because the outside
-- cannot write the inside's queue.
CREATE FUNCTION being.dialogue_enqueue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
BEGIN
    IF NEW.speaker = 'outside' THEN
        INSERT INTO being.queue (side, source_key, kind, payload)
        VALUES ('inside', 'dialogue:' || NEW.id, 'outside',
                json_build_object('id', NEW.id, 'session_id', NEW.session_id, 'seq', NEW.seq,
                                  'speaker', NEW.speaker, 'body', NEW.body, 'refs', NEW.refs)::jsonb);
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER dialogue_enqueue AFTER INSERT ON being.dialogue
    FOR EACH ROW EXECUTE FUNCTION being.dialogue_enqueue();

-- Each side reaches only its own queue and work: the outside's work holds its tool results.
ALTER TABLE being.work ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.work FORCE ROW LEVEL SECURITY;
ALTER TABLE being.queue ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.queue FORCE ROW LEVEL SECURITY;
CREATE POLICY inside_own ON being.work FOR ALL TO prime USING (side = 'inside') WITH CHECK (side = 'inside');
CREATE POLICY outside_own ON being.work FOR ALL TO prime_outside USING (side = 'outside')
    WITH CHECK (side = 'outside');
CREATE POLICY inside_own ON being.queue FOR ALL TO prime USING (side = 'inside') WITH CHECK (side = 'inside');
CREATE POLICY outside_own ON being.queue FOR ALL TO prime_outside USING (side = 'outside')
    WITH CHECK (side = 'outside');
GRANT SELECT, INSERT, UPDATE ON being.work, being.queue TO prime_outside;
RESET ROLE;
-- The inside's reader sees how its own turns went, not their content or the outside's.
GRANT SELECT (id, side, state, created_at, attempt, next_try_at, session_id, error, finished_at)
    ON being.work TO prime_reader;
CREATE POLICY reader_sees_inside ON being.work FOR SELECT TO prime_reader USING (side = 'inside');
GRANT SELECT ON being.queue TO prime_reader;
CREATE POLICY reader_sees_inside ON being.queue FOR SELECT TO prime_reader USING (side = 'inside');
