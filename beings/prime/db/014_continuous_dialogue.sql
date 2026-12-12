-- The internal dialogue as one continuous conversation in the being's store (internal-dialogue, ratified by the human
-- 2026-11-15, task 1.1). A message needs no session: a message without one belongs to the continuous dialogue,
-- numbered in its own order. Each side names every message with its own transaction id, so a retried send stores
-- nothing new; a message may answer an earlier one (reply_to), carry the inside's record of what it was asked for
-- (sources) and the funding envelope of a funded ask (funding). The sender is still fixed by row security, and each
-- message still queues the other side's wake (006).
-- Applied as postgres, in one transaction, after the files before it.

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('014_continuous_dialogue');

ALTER TABLE being.dialogue ALTER COLUMN session_id DROP NOT NULL;
ALTER TABLE being.dialogue
    ADD COLUMN transaction_id text CHECK (transaction_id IS NULL OR length(transaction_id) BETWEEN 1 AND 200),
    ADD COLUMN reply_to bigint REFERENCES being.dialogue (id),
    ADD COLUMN sources jsonb CHECK (sources IS NULL OR jsonb_typeof(sources) = 'array'),
    ADD COLUMN funding jsonb CHECK (funding IS NULL OR jsonb_typeof(funding) = 'object');
-- A continuous message always names its transaction; a session turn (the earlier dialogue) never has to.
ALTER TABLE being.dialogue ADD CONSTRAINT continuous_needs_transaction
    CHECK (session_id IS NOT NULL OR transaction_id IS NOT NULL);
CREATE UNIQUE INDEX dialogue_one_message_per_transaction ON being.dialogue (speaker, transaction_id)
    WHERE transaction_id IS NOT NULL;
-- Only the inside records what it was asked for and authorizes a funded request, as before over Matrix.
ALTER POLICY outside_speaks ON being.dialogue
    WITH CHECK (speaker = 'outside' AND sources IS NULL AND funding IS NULL);
-- seq is unique within a session, and within the continuous dialogue.
CREATE UNIQUE INDEX dialogue_continuous_seq ON being.dialogue (seq) WHERE session_id IS NULL;

-- Numbers each message: within its session as before, or within the continuous dialogue. A reply must answer an
-- earlier message of the same dialogue.
CREATE OR REPLACE FUNCTION being.dialogue_number() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
DECLARE
    ended timestamptz;
BEGIN
    IF NEW.session_id IS NULL THEN
        PERFORM pg_advisory_xact_lock(hashtext('being.dialogue continuous'));
        SELECT coalesce(max(seq), 0) + 1 INTO NEW.seq FROM being.dialogue WHERE session_id IS NULL;
    ELSE
        SELECT ended_at INTO ended FROM being.sessions WHERE id = NEW.session_id FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'session % does not exist', NEW.session_id;
        END IF;
        IF ended IS NOT NULL THEN
            RAISE EXCEPTION 'session % ended at %', NEW.session_id, ended;
        END IF;
        SELECT coalesce(max(seq), 0) + 1 INTO NEW.seq FROM being.dialogue WHERE session_id = NEW.session_id;
    END IF;
    IF NEW.reply_to IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM being.dialogue WHERE id = NEW.reply_to AND session_id IS NOT DISTINCT FROM NEW.session_id) THEN
        RAISE EXCEPTION 'message % is not an earlier message of this dialogue', NEW.reply_to;
    END IF;
    NEW.created_at := clock_timestamp();
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION being.dialogue_notify() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('prime_dialogue',
                      json_build_object('id', NEW.id, 'session', NEW.session_id, 'seq', NEW.seq,
                                        'speaker', NEW.speaker)::text);
    RETURN NULL;
END $$;
RESET ROLE;

-- The peer's wake carries the whole message, as the runtimes read it.
CREATE OR REPLACE FUNCTION being.dialogue_enqueue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
BEGIN
    -- A continuous message wakes the other side as a 'dialogue' event, the kind both runtimes take; a session turn
    -- keeps its speaker as its kind, as before.
    INSERT INTO being.queue (side, source_key, kind, payload)
    VALUES (CASE NEW.speaker WHEN 'outside' THEN 'inside' ELSE 'outside' END, 'dialogue:' || NEW.id,
            CASE WHEN NEW.session_id IS NULL THEN 'dialogue' ELSE NEW.speaker END,
            json_build_object('id', NEW.id, 'session_id', NEW.session_id, 'seq', NEW.seq,
                              'speaker', NEW.speaker, 'body', NEW.body, 'refs', NEW.refs,
                              'transaction_id', NEW.transaction_id, 'reply_to', NEW.reply_to,
                              'sources', NEW.sources, 'funding', NEW.funding,
                              'created_at', NEW.created_at)::jsonb);
    RETURN NULL;
END $$;
ALTER FUNCTION being.dialogue_enqueue() OWNER TO postgres;
