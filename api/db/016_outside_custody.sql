-- Outside credential custody, exact-action permission gates, durable receipts, and dialogue idempotency.
BEGIN;

CREATE TABLE api.outside_credentials (
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    name text NOT NULL CHECK (name ~ '^[A-Za-z0-9._-]{1,128}$'),
    version integer NOT NULL CHECK (version > 0),
    provider text NOT NULL CHECK (provider <> ''),
    kind text NOT NULL CHECK (kind <> ''),
    ciphertext_b64 text NOT NULL,
    nonce_b64 text NOT NULL,
    expires_at timestamptz,
    authorization_events jsonb NOT NULL DEFAULT '[]'::jsonb,
    operation_id text NOT NULL CHECK (operation_id <> ''),
    receipt_event_id text NOT NULL CHECK (receipt_event_id <> ''),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (being, name, version),
    UNIQUE (being, name, operation_id)
);

CREATE TABLE api.outside_state (
    being text PRIMARY KEY CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    state text NOT NULL CHECK (state IN ('awake', 'asleep')),
    reason text NOT NULL,
    updated_by text NOT NULL CHECK (updated_by <> ''),
    operation_id text NOT NULL CHECK (operation_id <> ''),
    receipt_event_id text NOT NULL CHECK (receipt_event_id <> ''),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (being, operation_id)
);

CREATE TABLE api.outside_standing_grants (
    grant_id bigserial PRIMARY KEY,
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    action text NOT NULL CHECK (action <> ''),
    argument_constraints_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    granted_by text NOT NULL CHECK (granted_by <> ''),
    reason text NOT NULL DEFAULT '',
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz
);

CREATE TABLE api.outside_action_requests (
    request_id text PRIMARY KEY,
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    operation_id text NOT NULL CHECK (operation_id <> ''),
    request_event_id text NOT NULL CHECK (request_event_id <> ''),
    action text NOT NULL CHECK (action <> ''),
    arguments_json jsonb NOT NULL,
    credential_name text,
    credential_version integer,
    decision text NOT NULL CHECK (decision IN ('allow', 'pending', 'deny')),
    decided_by text,
    decision_grant_id bigint REFERENCES api.outside_standing_grants(grant_id),
    decision_event_id text,
    receipt_event_id text NOT NULL CHECK (receipt_event_id <> ''),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (being, operation_id)
);

CREATE TABLE api.outside_receipts (
    receipt_id bigserial PRIMARY KEY,
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    kind text NOT NULL CHECK (kind <> ''),
    operation_id text,
    payload_json jsonb NOT NULL,
    matrix_event_id text NOT NULL CHECK (matrix_event_id <> ''),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE api.dialogue_idempotency (
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9_]*$'),
    txn_id text NOT NULL CHECK (txn_id <> ''),
    body_sha256 text NOT NULL CHECK (body_sha256 ~ '^[a-f0-9]{64}$'),
    event_id text NOT NULL CHECK (event_id <> ''),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (being, txn_id)
);

GRANT SELECT, INSERT, UPDATE ON
    api.outside_credentials,
    api.outside_state,
    api.outside_standing_grants,
    api.outside_action_requests,
    api.outside_receipts,
    api.dialogue_idempotency
TO zaum_api;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA api TO zaum_api;

INSERT INTO models.migrations(name) VALUES ('016_outside_custody');

COMMIT;
