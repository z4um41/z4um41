-- Apply as postgres to prime after backup, from the reviewed export.
-- Same propose-tool -> grant-tool operations as docs/archive/PRIME_BIRTH.md section 10.
BEGIN;
SET LOCAL ROLE prime_owner;
SELECT being.owner_grant('ЗАУМ',
    being.propose_tool('ЗАУМ', 'inside', 'send_matrix', '28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295',
        'Explicit Matrix communication from Prime', NULL, true, 'one-send-tool release'),
    'prime-one-send-tool', 'one-send-tool release', 'reviewed release',
    'Approved one-send-tool: Prime communicates through an explicit Matrix send');
COMMIT;
