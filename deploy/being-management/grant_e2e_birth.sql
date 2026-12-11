-- Apply as postgres to e2e_inside after backup, from the reviewed export.
BEGIN;
SET LOCAL ROLE e2e_inside_owner;
SELECT being.owner_grant('ЗАУМ',
    being.propose_tool('ЗАУМ', 'inside', 'birth_being', 'a10d8a53f1ade8090ba34ea4fb00817647348b1267c6e83151297801b60978c6',
        'Conversation birth acceptance fixture', NULL, true, 'being-management release'),
    'e2e-child-process-always', 'being-management release', 'reviewed release',
    'Approved being-management; test parent only');
COMMIT;
