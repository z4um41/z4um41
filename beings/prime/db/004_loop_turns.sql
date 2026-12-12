-- A record of each turn of prime's loops (docs/BEINGS.md, "Turn records"): what woke the side, every model call and
-- tool call with its full arguments and result, the text it finished with, and what it cost. Written once, at the
-- end of the turn, by the side that took it; never changed. This, not the service log, is where a turn is read.
-- The inside's reader sees only the inside's records: an outside turn holds tool results, which are the outside's
-- private archive, reached by the inside only through its reported search.
-- Applied as postgres (it grants to prime_reader), in one transaction.

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('004_loop_turns');

CREATE TABLE being.loop_turns (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
    -- The session the turn belongs to, if any; an inside turn over Matrix messages may have none.
    session_id bigint REFERENCES being.sessions (id),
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
    CHECK (ended_at >= started_at)
);
CREATE INDEX loop_turns_by_time ON being.loop_turns (started_at);
CREATE INDEX loop_turns_by_session ON being.loop_turns (session_id);

CREATE TRIGGER loop_turns_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.loop_turns
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

ALTER TABLE being.loop_turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.loop_turns FORCE ROW LEVEL SECURITY;
CREATE POLICY read_all ON being.loop_turns FOR SELECT TO prime, prime_outside USING (true);
CREATE POLICY reader_sees_inside ON being.loop_turns FOR SELECT TO prime_reader USING (side = 'inside');
CREATE POLICY inside_records ON being.loop_turns FOR INSERT TO prime WITH CHECK (side = 'inside');
CREATE POLICY outside_records ON being.loop_turns FOR INSERT TO prime_outside WITH CHECK (side = 'outside');

GRANT SELECT, INSERT ON being.loop_turns TO prime_outside;
RESET ROLE;
GRANT SELECT ON being.loop_turns TO prime_reader;
