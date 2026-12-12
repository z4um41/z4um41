-- Apply as postgres to e2e_inside after verified backup.
BEGIN;
SET LOCAL ROLE e2e_inside_owner;
SELECT being.owner_grant('ЗАУМ',
  being.propose_tool('ЗАУМ','inside','search_memory','aba32c6e069d976df9956412b5180e7efcf3083120cd272395577e3bff63c15f',
    'Meaning and exact reads under current memory access',NULL,true,'memory-read-modes release'),
  'e2e_inside-memory-read-modes','memory-read-modes release','reviewed release',
  'Approved: the human, 2026-12-04, build plan PR #273');
COMMIT;
