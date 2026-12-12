-- Apply as postgres to zaum_models after a separate verified backup.
BEGIN;
UPDATE being.tool_grants SET revoked_at = clock_timestamp(),
    revoke_operation = 'retire-exact-reads-014:' || being || ':' || id,
    revoked_by = 'the human', revoke_surface = 'Approved 2026-12-04 build plan PR #273',
    revoke_reason = 'Exact Matrix reads use search_memory'
WHERE tool IN ('read_matrix', 'search_matrix', 'read_summary') AND revoked_at IS NULL;
INSERT INTO models.migrations(name) VALUES ('014_retire_exact_reads');
COMMIT;
