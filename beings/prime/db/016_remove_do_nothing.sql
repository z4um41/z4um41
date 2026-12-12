-- Applied as postgres after a separate verified backup.
BEGIN;
SELECT being.owner_revoke(id, 'remove-do_nothing-016:' || id,
    'the human', 'Approved 2026-12-03 chat', 'get rid of the do_nothing')
FROM being.tool_grants WHERE tool = 'do_nothing' AND revoked_at IS NULL;
INSERT INTO being.migrations(name) VALUES ('016_remove_do_nothing');
COMMIT;
