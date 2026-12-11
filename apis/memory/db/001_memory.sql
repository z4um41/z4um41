-- ЗАУМ's shared memory: Matrix itself, chunked and embedded, each chunk with its provenance from Matrix
-- (docs/BEINGS.md, "Memory"). The index is derived: it can be rebuilt from the homeserver and the embedding model.
-- Applied as postgres:  psql -v ON_ERROR_STOP=1 -f apis/memory/db/001_memory.sql
CREATE ROLE zaum_memory LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE zaum_memory OWNER zaum_memory ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;
ALTER DATABASE zaum_memory SET timezone = 'UTC';
REVOKE ALL ON DATABASE zaum_memory FROM PUBLIC;
GRANT CONNECT ON DATABASE zaum_memory TO zaum_memory;
\c zaum_memory
CREATE EXTENSION vector;
SET ROLE zaum_memory;
CREATE SCHEMA memory;
-- One row per piece of a message. Provenance: the room, the event, who sent it and when, and where it sat in a thread.
CREATE TABLE memory.chunks (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    room_id    text NOT NULL,
    event_id   text NOT NULL,
    chunk_no   integer NOT NULL,
    of_chunks  integer NOT NULL,
    sender     text NOT NULL,
    sent_at    timestamptz NOT NULL,
    thread     text,
    reply_to   text,
    text       text NOT NULL,
    model      text NOT NULL,
    embedding  vector(1024) NOT NULL,
    indexed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (event_id, chunk_no));
CREATE INDEX chunks_room ON memory.chunks (room_id, sent_at);
CREATE INDEX chunks_meaning ON memory.chunks USING hnsw (embedding vector_cosine_ops);
-- Each room the indexer is in: its label, and how far back its history has been read.
CREATE TABLE memory.rooms (
    room_id       text PRIMARY KEY,
    label         text,
    first_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    back_token    text,
    back_done     boolean NOT NULL DEFAULT false);
CREATE TABLE memory.state (key text PRIMARY KEY, value text NOT NULL);
-- Every search: who asked, what, which rooms it was allowed to reach, and what came back. Queries have provenance too.
CREATE TABLE memory.searches (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    being    text NOT NULL,
    side     text NOT NULL,
    query    text NOT NULL,
    rooms    text[] NOT NULL,
    returned bigint[] NOT NULL);
