-- Additive API role. Apply as postgres to zaum_models after backup and release approval.
-- Existing zaum_model_api privileges do not change. No new data tables.
BEGIN;
CREATE ROLE zaum_api LOGIN;
GRANT zaum_model_api TO zaum_api;
GRANT INSERT (max_usd, max_attempts, max_tool_executions, ends_at, set_by, reason)
    ON models.envelopes TO zaum_api;
GRANT UPDATE (state, stop_operation, stopped_by, stop_surface, stop_reason, stopped_at)
    ON models.envelopes TO zaum_api;
GRANT USAGE ON SEQUENCE models.envelopes_id_seq TO zaum_api;
COMMIT;
