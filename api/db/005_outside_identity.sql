-- Apply to zaum_models after backup: psql -X -v ON_ERROR_STOP=1 -f this-file.
-- Seed the two existing beings; future registrations belong to being management.
BEGIN;
CREATE SCHEMA api;
CREATE TABLE api.outside_identities (
    issuer text NOT NULL CHECK (issuer <> ''),
    subject text NOT NULL CHECK (subject <> ''),
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    registered_by text NOT NULL CHECK (registered_by <> ''),
    reason text NOT NULL CHECK (reason <> ''),
    revoked_at timestamptz,
    revoked_by text,
    revocation_reason text,
    PRIMARY KEY (issuer, subject),
    CHECK ((revoked_at IS NULL AND revoked_by IS NULL AND revocation_reason IS NULL)
        OR (revoked_at IS NOT NULL AND revoked_by <> '' AND revocation_reason <> ''
            AND revoked_by IS NOT NULL AND revocation_reason IS NOT NULL))
);
CREATE UNIQUE INDEX outside_one_active_identity ON api.outside_identities (being) WHERE revoked_at IS NULL;
GRANT USAGE ON SCHEMA api TO zaum_api;
GRANT SELECT ON api.outside_identities TO zaum_api;
INSERT INTO api.outside_identities (issuer, subject, being, registered_by, reason) VALUES
    ('spiffe://zaum.local', 'spiffe://zaum.local/outside/prime', 'prime', 'migration 005',
     'Bootstrap existing Prime; outside-identity approved by the human 2026-11-29'),
    ('spiffe://zaum.local', 'spiffe://zaum.local/outside/e2e_inside', 'e2e_inside', 'migration 005',
     'Installation acceptance outside; outside-identity approved by the human 2026-11-29');
INSERT INTO models.migrations (name) VALUES ('005_outside_identity');
COMMIT;
