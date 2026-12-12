-- Applied as postgres after a separate verified backup.
BEGIN;
SELECT being.owner_revoke(id, 'retire-exact-reads-018:' || id,
    'the human', 'Approved 2026-12-04 build plan PR #273', 'Exact Matrix reads use search_memory')
FROM being.tool_grants WHERE tool IN ('read_matrix', 'search_matrix', 'read_summary') AND revoked_at IS NULL;
INSERT INTO being.migrations(name) VALUES ('018_retire_exact_reads');
COMMIT;
