-- The owner command surface can inspect saved embedding results and their source chunks without using the API's
-- table-owning login. Apply as postgres; it creates one separate read-only login and grants it only memory records.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_memory_owner') THEN
        CREATE ROLE zaum_memory_owner LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
END $$;
ALTER ROLE zaum_memory_owner LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE;
GRANT CONNECT ON DATABASE zaum_memory TO zaum_memory_owner;
\connect zaum_memory
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA memory TO zaum_memory_owner;
GRANT SELECT ON memory.embedding_operations, memory.embedding_operation_chunks, memory.rooms, memory.searches
    TO zaum_memory_owner;
-- Chunks with their provenance and text; the embedding vectors stay unreadable to the owner role.
GRANT SELECT (id, room_id, event_id, chunk_no, of_chunks, sender, sent_at, thread, reply_to, text, model, indexed_at)
    ON memory.chunks TO zaum_memory_owner;

INSERT INTO memory.migrations(name) VALUES ('003_owner_read');
