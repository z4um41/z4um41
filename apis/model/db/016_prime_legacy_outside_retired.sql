-- Applied as postgres, after backing up zaum_models; psql -1 -v ON_ERROR_STOP=1.
-- outside-identity task 4: Prime's outside now uses the Zaum API with SPIRE.
-- This registry is only for legacy host-bound tokens, not api.outside_identities.
BEGIN;
SET ROLE zaum_models;
UPDATE models.outside_grants SET
    revoked_by = 'owner: Prime Matrix/SPIRE cutover',
    revoked_at = clock_timestamp(),
    revoked_reason = 'Prime uses zaumai through the Zaum API with SPIRE'
WHERE revoked_at IS NULL AND outside_id IN (SELECT id FROM models.outsides WHERE being = 'prime');
UPDATE models.outsides SET
    deregistered_by = 'owner: Prime Matrix/SPIRE cutover',
    deregistered_at = clock_timestamp(),
    deregistered_reason = 'Prime uses zaumai through the Zaum API with SPIRE'
WHERE being = 'prime' AND deregistered_at IS NULL;
INSERT INTO models.migrations (name) VALUES ('016_prime_legacy_outside_retired');
RESET ROLE;
COMMIT;
