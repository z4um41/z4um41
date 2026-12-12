-- Applied as postgres after a separate verified backup.
BEGIN;
SELECT being.owner_revoke(id, 'retire-read-repo-017:' || id,
    'the human', 'Approved 2026-12-04 build plan PR #273', 'Source reading is outside work')
FROM being.tool_grants WHERE tool = 'read_repo' AND revoked_at IS NULL;
INSERT INTO being.migrations(name) VALUES ('017_retire_read_repo');
COMMIT;
