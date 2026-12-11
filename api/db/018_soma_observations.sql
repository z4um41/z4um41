-- Hardware-signed soma observation chains with lazy Held History Witness anchoring.
BEGIN;

CREATE TABLE api.soma_observations (
    obs_id bigserial PRIMARY KEY,
    device_id text NOT NULL CHECK (device_id ~ '^[A-Za-z0-9._-]{2,64}$'),
    seq bigint NOT NULL CHECK (seq > 0),
    prev_device_hash text CHECK (prev_device_hash IS NULL OR prev_device_hash ~ '^[a-f0-9]{64}$'),
    observation_hash text NOT NULL UNIQUE CHECK (observation_hash ~ '^[a-f0-9]{64}$'),
    device_pubkey_pem text NOT NULL CHECK (device_pubkey_pem <> ''),
    device_signature_b64 text NOT NULL CHECK (device_signature_b64 <> ''),
    recorded_at timestamptz NOT NULL,
    payload_json jsonb NOT NULL,
    witness_commit_hash text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (device_id, seq)
);

GRANT SELECT, INSERT, UPDATE ON api.soma_observations TO zaum_api;
GRANT USAGE, SELECT ON SEQUENCE api.soma_observations_obs_id_seq TO zaum_api;

INSERT INTO models.migrations(name) VALUES ('018_soma_observations');

COMMIT;
