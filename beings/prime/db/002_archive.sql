SET ROLE prime;
-- prime's private archive index (docs/BEINGS.md, "Memory"). Text items are kept here; media files are kept in
-- gs://zaum-agent-archives/prime/ and indexed here with their size and SHA-256. Only the outside writes,
-- and nothing is ever changed or removed.
-- Applied as prime, in one transaction: psql -v ON_ERROR_STOP=1 --single-transaction -f this file.

INSERT INTO being.migrations (name) VALUES ('002_archive');

CREATE TABLE being.archive (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- The outside's own id for the item, made when it was captured; a retried upload is recognized by it.
    local_id text NOT NULL UNIQUE CHECK (local_id ~ '^[A-Za-z0-9._-]{8,128}$'),
    kind text NOT NULL CHECK (kind ~ '^[a-z0-9_]{1,64}$'),
    session_id bigint REFERENCES being.sessions (id),
    captured_at timestamptz NOT NULL,
    stored_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    content_type text NOT NULL,
    bytes bigint NOT NULL CHECK (bytes >= 0),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    -- Exactly one of: the text itself, or the object it was stored as.
    text_body text,
    object_name text,
    source jsonb NOT NULL DEFAULT '{}'::jsonb,
    meta jsonb NOT NULL DEFAULT '{}'::jsonb,
    CHECK ((text_body IS NULL) <> (object_name IS NULL))
);
CREATE INDEX archive_by_time ON being.archive (captured_at);
CREATE INDEX archive_by_session ON being.archive (session_id);

CREATE TRIGGER archive_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.archive
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

ALTER TABLE being.archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.archive FORCE ROW LEVEL SECURITY;
CREATE POLICY read_all ON being.archive FOR SELECT TO prime, prime_outside USING (true);
CREATE POLICY outside_writes ON being.archive FOR INSERT TO prime_outside WITH CHECK (true);

GRANT SELECT, INSERT ON being.archive TO prime_outside;
