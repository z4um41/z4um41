-- The outside's turns move onto the queue (docs/BEINGS.md, "The queue"): each inside turn in the dialogue now queues
-- itself for the outside too, in the same transaction, as each outside turn already does for the inside.
-- Applied as postgres, in one transaction.

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('006_outside_queue');

CREATE OR REPLACE FUNCTION being.dialogue_enqueue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
BEGIN
    INSERT INTO being.queue (side, source_key, kind, payload)
    VALUES (CASE NEW.speaker WHEN 'outside' THEN 'inside' ELSE 'outside' END, 'dialogue:' || NEW.id, NEW.speaker,
            json_build_object('id', NEW.id, 'session_id', NEW.session_id, 'seq', NEW.seq,
                              'speaker', NEW.speaker, 'body', NEW.body, 'refs', NEW.refs)::jsonb);
    RETURN NULL;
END $$;
RESET ROLE;
-- Owned by postgres, which row-level security does not bind: each side may write only its own queue, and this
-- trigger, with its fixed search_path, is how each side's dialogue turns reach the other's.
ALTER FUNCTION being.dialogue_enqueue() OWNER TO postgres;
