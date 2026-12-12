-- The model doctor's reach into ЗАУМ's model record (docs/BEINGS.md, "Models"): it reads all of it, through a
-- read-only role the API takes for its queries, and the API may write a new pointer when the doctor sets one.
-- Applied as postgres:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/003_doctor.sql
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_models_reader') THEN
        CREATE ROLE zaum_models_reader NOLOGIN NOINHERIT;
    END IF;
END $$;
GRANT zaum_models_reader TO zaum_model_api WITH INHERIT FALSE, SET TRUE;
GRANT USAGE ON SCHEMA models, model_catalog, history TO zaum_models_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA models, model_catalog, history TO zaum_models_reader;
GRANT INSERT ON models.pointers TO zaum_model_api;
SET ROLE zaum_models;
INSERT INTO models.migrations (name) VALUES ('003_doctor') ON CONFLICT DO NOTHING;
