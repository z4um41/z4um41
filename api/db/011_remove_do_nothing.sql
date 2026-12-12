-- Apply as postgres to zaum_models after a separate verified backup.
BEGIN;
-- One owner-authorized migration; retain the grant and its original attribution.
UPDATE being.tool_grants SET revoked_at = clock_timestamp(),
    revoke_operation = 'remove-do_nothing-011:' || being || ':' || id,
    revoked_by = 'the human', revoke_surface = 'Approved 2026-12-03 chat',
    revoke_reason = 'get rid of the do_nothing'
WHERE tool = 'do_nothing' AND revoked_at IS NULL;
INSERT INTO models.migrations(name) VALUES ('011_remove_do_nothing');
COMMIT;
