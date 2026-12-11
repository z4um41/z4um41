-- Apply with psql -X -v ON_ERROR_STOP=1 after backing up all four databases.
-- Cross-database additive grants; the models ledger is written last. No content is migrated.
BEGIN;
GRANT CONNECT ON DATABASE prime, e2e_inside, zaum_memory TO zaum_api;
COMMIT;
\connect zaum_memory
BEGIN;
GRANT USAGE ON SCHEMA memory TO zaum_api;
GRANT SELECT ON memory.chunks TO zaum_api;
GRANT SELECT, INSERT ON memory.searches TO zaum_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON memory.embedding_operations TO zaum_api;
GRANT SELECT ON memory.embedding_operation_chunks TO zaum_api;
GRANT USAGE ON SEQUENCE memory.searches_id_seq TO zaum_api;
COMMIT;
\connect prime
BEGIN;
GRANT USAGE ON SCHEMA being TO zaum_api;
GRANT SELECT ON being.work, being.queue, being.sessions, being.dialogue, being.summaries TO zaum_api;
GRANT INSERT ON being.summaries TO zaum_api;
GRANT USAGE ON SEQUENCE being.summaries_id_seq TO zaum_api;
CREATE POLICY zaum_context ON being.work FOR SELECT TO zaum_api USING (side='inside');
CREATE POLICY zaum_context ON being.queue FOR SELECT TO zaum_api USING (side='inside');
CREATE POLICY zaum_context ON being.sessions FOR SELECT TO zaum_api USING (true);
CREATE POLICY zaum_context ON being.dialogue FOR SELECT TO zaum_api USING (true);
CREATE POLICY zaum_context ON being.summaries FOR SELECT TO zaum_api USING (side='inside');
CREATE POLICY zaum_context_insert ON being.summaries FOR INSERT TO zaum_api WITH CHECK (side='inside');
COMMIT;
\connect e2e_inside
BEGIN;
GRANT USAGE ON SCHEMA being TO zaum_api;
GRANT SELECT ON being.work, being.queue, being.sessions, being.dialogue, being.summaries TO zaum_api;
GRANT INSERT ON being.summaries TO zaum_api;
GRANT USAGE ON SEQUENCE being.summaries_id_seq TO zaum_api;
CREATE POLICY zaum_context ON being.work FOR SELECT TO zaum_api USING (side='inside');
CREATE POLICY zaum_context ON being.queue FOR SELECT TO zaum_api USING (side='inside');
CREATE POLICY zaum_context ON being.sessions FOR SELECT TO zaum_api USING (true);
CREATE POLICY zaum_context ON being.dialogue FOR SELECT TO zaum_api USING (true);
CREATE POLICY zaum_context ON being.summaries FOR SELECT TO zaum_api USING (side='inside');
CREATE POLICY zaum_context_insert ON being.summaries FOR INSERT TO zaum_api WITH CHECK (side='inside');
COMMIT;
\connect zaum_models
BEGIN;
-- The acceptance inside now performs one local embedding search per turn.
-- Explicit fixture limits; do not replace an existing operator setting or touch Prime.
UPDATE models.allowances
SET tool_limits = coalesce(tool_limits, '{}'::jsonb) ||
    '{"embedding":{"calls_per_hour":100,"seconds_per_hour":36000}}'::jsonb
WHERE being='e2e_inside' AND side='inside' AND scope='standing'
  AND NOT (coalesce(tool_limits, '{}'::jsonb) ? 'embedding');
INSERT INTO models.migrations (name) VALUES ('002_context_memory');
COMMIT;
