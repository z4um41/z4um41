-- Apply to zaum_models as postgres after backup. Import private registrations
-- with deploy/being-management/import_registry.py before releasing the API.
BEGIN;
CREATE TABLE api.beings (
    being text PRIMARY KEY CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    inside text UNIQUE NOT NULL CHECK (inside ~ '^@[^:]+:.+$'),
    outside text UNIQUE NOT NULL CHECK (outside ~ '^@zaum-outside-[^:]+:.+$'),
    room text UNIQUE NOT NULL CHECK (room ~ '^!.+$'),
    indexer text NOT NULL CHECK (indexer ~ '^@[^:]+:.+$'),
    registered_by text NOT NULL CHECK (registered_by <> ''),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (inside <> outside AND inside <> indexer AND outside <> indexer)
);
GRANT SELECT ON api.beings TO zaum_api;
INSERT INTO models.migrations (name) VALUES ('006_being_registry');
COMMIT;
