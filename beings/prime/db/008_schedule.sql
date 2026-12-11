-- prime's scheduled messages to itself (docs/BEINGS.md, "A session"): each is delivered through Matrix when due, as
-- a message from roe marked scheduled, which wakes its inside like any other message. A repeating one moves its
-- next time on after each delivery; a cancelled one stays, cancelled. Only the inside schedules.
-- Applied as postgres, in one transaction.

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('008_schedule');

CREATE TABLE being.schedule (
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
CREATE INDEX schedule_due ON being.schedule (next_at) WHERE cancelled_at IS NULL AND next_at IS NOT NULL;

-- Only delivery and cancelling change a row; nothing is deleted.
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
CREATE TRIGGER schedule_change BEFORE UPDATE ON being.schedule FOR EACH ROW EXECUTE FUNCTION being.schedule_change();
CREATE TRIGGER schedule_no_delete BEFORE DELETE OR TRUNCATE ON being.schedule
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();
RESET ROLE;
GRANT SELECT ON being.schedule TO prime_reader, prime_admin;
