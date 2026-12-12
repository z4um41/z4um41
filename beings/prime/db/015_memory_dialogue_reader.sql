-- Let the shared Memory API index only canonical Prime dialogue rows. Applied as postgres after the files
-- before it; this is a deployment migration and must be backed up and applied through the coordinated cutover.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prime_memory_reader') THEN
        CREATE ROLE prime_memory_reader NOLOGIN NOINHERIT;
    END IF;
END $$;
GRANT CONNECT ON DATABASE prime TO zaum_memory;
GRANT prime_memory_reader TO zaum_memory;

SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('015_memory_dialogue_reader');
GRANT USAGE ON SCHEMA being TO prime_memory_reader;
GRANT SELECT ON being.dialogue TO prime_memory_reader;
ALTER POLICY read_all ON being.dialogue TO prime, prime_outside, prime_reader, prime_memory_reader;
RESET ROLE;
