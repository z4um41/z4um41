-- Applied as postgres to zaum_models after a verified backup.
BEGIN;
-- Reviewed release setting; future births inherit the parent's explicit runtime.
UPDATE api.child_processes
SET settings = jsonb_set(settings, '{runtime,send_matrix_limit}', '16'::jsonb)
WHERE NOT (settings->'runtime' ? 'send_matrix_limit');
INSERT INTO models.migrations(name) VALUES ('012_send_matrix_limit');
COMMIT;
