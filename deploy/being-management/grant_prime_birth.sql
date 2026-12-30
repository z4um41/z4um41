-- Apply as postgres to prime after backup, from the reviewed export.
-- Same propose-tool -> grant-tool operations as docs/archive/PRIME_BIRTH.md section 10.
BEGIN;
SET LOCAL ROLE prime_owner;
SELECT being.owner_grant('ЗАУМ',
    being.propose_tool('ЗАУМ', 'inside', 'birth_being', 'a10d8a53f1ade8090ba34ea4fb00817647348b1267c6e83151297801b60978c6',
        'Register children from Prime pair conversations', NULL, true, 'being-management release'),
    'prime-child-process-always', 'being-management release', 'reviewed release',
    'Approved being-management: Prime registers children from its pair conversation');
COMMIT;
