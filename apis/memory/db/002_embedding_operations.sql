-- One durable result or uncertainty per embedding operation. Results are saved in the same transaction as the
-- vectors/search records they describe; an interrupted call is never silently embedded again. Applied as
-- zaum_memory after 001_memory.sql.
SET ROLE zaum_memory;
CREATE TABLE memory.migrations(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT clock_timestamp());
INSERT INTO memory.migrations(name) VALUES ('001_memory'), ('002_embedding_operations');

CREATE TABLE memory.embedding_operations (
    operation text PRIMARY KEY CHECK (operation <> ''),
    being text NOT NULL CHECK (being <> ''),
    side text NOT NULL CHECK (side IN ('inside', 'outside', 'service')),
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    admission_id bigint NOT NULL,
    state text NOT NULL CHECK (state IN ('starting', 'started', 'stored', 'uncertain', 'finished')),
    result jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    CHECK ((being = 'memory-indexer') = (side = 'service')),
    CHECK ((state IN ('stored', 'finished')) = (result IS NOT NULL)),
    CHECK ((state = 'finished') = (finished_at IS NOT NULL))
);
CREATE INDEX embedding_operations_by_subject ON memory.embedding_operations(being, side, created_at DESC);

-- Link source chunks to an embedding attempt. This prevents changed Matrix page or batch boundaries from hiding an
-- uncertain operation and dispatching the same missing chunk under a new key.
CREATE TABLE memory.embedding_operation_chunks (
    operation text NOT NULL REFERENCES memory.embedding_operations(operation) ON DELETE CASCADE,
    event_id text NOT NULL,
    chunk_no integer NOT NULL CHECK (chunk_no >= 0),
    PRIMARY KEY (event_id, chunk_no)
);
CREATE INDEX embedding_operation_chunks_by_operation ON memory.embedding_operation_chunks(operation);
