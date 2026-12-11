-- Apply as postgres to zaum_models after a verified backup.
BEGIN;
ALTER TABLE api.births ADD COLUMN inside_id text;
-- Only new births carry a run_mode; old receipts are immutable history.
CREATE TABLE api.child_processes (
    being text PRIMARY KEY REFERENCES api.beings(being),
    run_mode text NOT NULL CHECK (run_mode = 'always'),
    settings jsonb NOT NULL,
    origin jsonb NOT NULL,
    started_at timestamptz,
    process jsonb
);
GRANT USAGE ON SCHEMA being TO zaum_api;
GRANT SELECT, INSERT, UPDATE ON api.child_processes TO zaum_api;
GRANT INSERT ON being.runtime_state, being.tool_proposals, being.tool_grants TO zaum_api;
GRANT SELECT ON ALL TABLES IN SCHEMA being TO zaum_api;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA being TO zaum_api;
-- Birth initialization runs as API, with the same transaction-local tenant binding.
CREATE POLICY birth_init ON being.runtime_state TO zaum_api
 USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));
CREATE POLICY birth_init ON being.tool_proposals TO zaum_api
 USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));
CREATE POLICY birth_init ON being.tool_grants TO zaum_api
 USING (being = current_setting('zaum.being',true)) WITH CHECK (being = current_setting('zaum.being',true));
INSERT INTO models.migrations(name) VALUES ('010_child_processes');
COMMIT;
