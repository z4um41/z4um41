-- Apply to e2e_inside as postgres after backup. Required before child activation.
BEGIN;
SET LOCAL ROLE e2e_inside_owner;
SELECT being.owner_grant('ЗАУМ',being.propose_tool('ЗАУМ','inside','send_matrix','28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295','Parent permission for child reply-and-silence acceptance',NULL,true,'standard-inside release'),'e2e-basic-send_matrix-010','standard-inside release','reviewed release','Approved being-management child runtime');
COMMIT;

-- Apply as postgres to e2e_inside, after a separate verified backup.
BEGIN;
SET LOCAL ROLE e2e_inside_owner;
SELECT being.owner_grant('ЗАУМ',
    being.propose_tool('ЗАУМ', 'inside', 'update_gate', '18ed2ec5cd003981050e47124433d8e3826f8efc1d769b0e84a280fc033696c6',
        'Inside-owned wake gate', NULL, true, 'inside-gate release'),
    'e2e_inside-inside-gate', 'the human', 'reviewed inside-gate release',
    'Approved by the human 2026-12-05 chat; each inside edits its own gate');
COMMIT;
