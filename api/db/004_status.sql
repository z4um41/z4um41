-- Back up prime, e2e_inside and zaum_models. Apply with psql -X -v ON_ERROR_STOP=1.
-- Metadata only; no turn bodies, triggers, steps or notes are granted here.
\connect prime
BEGIN;
GRANT SELECT (id,side,work_id,started_at,ended_at,outcome,error) ON being.loop_turns TO zaum_api;
CREATE POLICY zaum_status ON being.loop_turns FOR SELECT TO zaum_api USING (side='inside');
COMMIT;
\connect e2e_inside
BEGIN;
GRANT SELECT (id,side,work_id,started_at,ended_at,outcome,error) ON being.loop_turns TO zaum_api;
CREATE POLICY zaum_status ON being.loop_turns FOR SELECT TO zaum_api USING (side='inside');
COMMIT;
\connect zaum_models
BEGIN;
INSERT INTO models.migrations (name) VALUES ('004_status');
COMMIT;
