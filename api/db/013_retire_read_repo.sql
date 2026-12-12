-- Apply as postgres to zaum_models after a separate verified backup.
BEGIN;
UPDATE being.tool_grants SET revoked_at = clock_timestamp(),
    revoke_operation = 'retire-read-repo-013:' || being || ':' || id,
    revoked_by = 'the human', revoke_surface = 'Approved 2026-12-04 build plan PR #273',
    revoke_reason = 'Source reading is outside work'
WHERE tool = 'read_repo' AND revoked_at IS NULL;
INSERT INTO models.migrations(name) VALUES ('013_retire_read_repo');
COMMIT;
