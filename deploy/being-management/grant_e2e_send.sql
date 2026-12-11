-- Apply as postgres to e2e_inside after backup, from the reviewed export.
-- Also apply grant_prime_send.sql to prime before this release.
BEGIN;
SET LOCAL ROLE e2e_inside_owner;
SELECT being.owner_grant('ЗАУМ',
    being.propose_tool('ЗАУМ', 'inside', 'send_matrix', '28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295',
        'Explicit pair-room acceptance answer', NULL, true, 'one-send-tool release'),
    'e2e-one-send-tool', 'one-send-tool release', 'reviewed release',
    'Approved one-send-tool; test inside only');
COMMIT;
