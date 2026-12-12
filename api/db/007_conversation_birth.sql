-- Apply as postgres to zaum_models after backup. The file owns its transaction.
BEGIN;
CREATE TABLE api.births (
    being text PRIMARY KEY,
    parent text NOT NULL REFERENCES api.beings(being),
    operation text NOT NULL,
    actor text NOT NULL,
    request jsonb NOT NULL,
    provenance jsonb NOT NULL,
    requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    result jsonb,
    failure text,
    UNIQUE (actor, operation),
    CHECK ((result IS NULL) = (completed_at IS NULL))
);
CREATE UNIQUE INDEX births_outside_identity ON api.births
    ((request->'outside_identity'->>'issuer'), (request->'outside_identity'->>'subject'));
GRANT SELECT, INSERT ON api.births TO zaum_api;
GRANT UPDATE (result,completed_at,failure) ON api.births TO zaum_api;
GRANT INSERT ON api.beings, api.outside_identities TO zaum_api;
INSERT INTO models.migrations (name) VALUES ('007_conversation_birth');
COMMIT;
