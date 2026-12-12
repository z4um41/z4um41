-- Summaries of prime's history (docs/BEINGS.md, "Context"): each covers a fixed stretch, made exactly once, never
-- changed. Level 0 summaries cover raw items (a scope's turns); a level n+1 summary covers ten level n summaries.
-- A scope is one history, such as dialogue:session:2. The raw history is never changed or removed.
-- Applied as postgres, in one transaction.

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('007_summaries');

CREATE TABLE being.summaries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    side text NOT NULL CHECK (side IN ('inside', 'outside')),
    scope text NOT NULL,
    level integer NOT NULL CHECK (level >= 0),
    -- What it covers, oldest first: item keys (such as dialogue seq) at level 0, summary ids above.
    covers jsonb NOT NULL CHECK (jsonb_typeof(covers) = 'array' AND jsonb_array_length(covers) > 0),
    text text NOT NULL CHECK (length(text) > 0),
    route text,
    call_id bigint,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- A stretch is summarized once: a retry that covers the same first item is refused.
CREATE UNIQUE INDEX summaries_once ON being.summaries (side, scope, level, (covers->>0));
CREATE INDEX summaries_by_scope ON being.summaries (side, scope, level, id);

CREATE TRIGGER summaries_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.summaries
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

ALTER TABLE being.summaries ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.summaries FORCE ROW LEVEL SECURITY;
CREATE POLICY inside_own ON being.summaries FOR ALL TO prime USING (side = 'inside') WITH CHECK (side = 'inside');
CREATE POLICY outside_own ON being.summaries FOR ALL TO prime_outside USING (side = 'outside')
    WITH CHECK (side = 'outside');
GRANT SELECT, INSERT ON being.summaries TO prime_outside;
RESET ROLE;
GRANT SELECT ON being.summaries TO prime_reader;
CREATE POLICY reader_sees_inside ON being.summaries FOR SELECT TO prime_reader USING (side = 'inside');
GRANT SELECT ON being.summaries TO prime_admin;
