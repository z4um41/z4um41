BEGIN;
CREATE TABLE models.gate_calls (
    being text NOT NULL,
    operation text NOT NULL,
    input jsonb NOT NULL,
    result jsonb,
    PRIMARY KEY (being, operation)
);
ALTER TABLE models.gate_calls OWNER TO zaum_models;
GRANT SELECT, INSERT, UPDATE ON models.gate_calls TO zaum_api;
GRANT SELECT ON models.gate_calls TO zaum_models_reader;
INSERT INTO models.migrations(name) VALUES ('015_gate_calls');
COMMIT;
