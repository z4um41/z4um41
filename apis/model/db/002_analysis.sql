-- Analysis kinds in ЗАУМ's model API (docs/BEINGS.md, "Analyses"): a pointer is per being, side and kind. Chat is
-- one kind; transcript is the first analysis kind, and more are added by setting pointers for them, with no change
-- here. Each call records its kind, and for audio how many seconds it took in.
-- Applied as zaum_models, in one transaction.

INSERT INTO models.migrations (name) VALUES ('002_analysis');

ALTER TABLE models.pointers ADD COLUMN kind text NOT NULL DEFAULT 'chat' CHECK (kind ~ '^[a-z][a-z0-9_]{0,63}$');
DROP INDEX models.pointers_current;
CREATE INDEX pointers_current ON models.pointers (being, side, kind, id DESC);

DROP VIEW models.current_pointers;
CREATE VIEW models.current_pointers AS
    SELECT DISTINCT ON (being, side, kind) * FROM models.pointers ORDER BY being, side, kind, id DESC;
GRANT SELECT ON models.current_pointers TO zaum_model_api;

ALTER TABLE models.calls ADD COLUMN kind text NOT NULL DEFAULT 'chat';
ALTER TABLE models.calls ADD COLUMN input_seconds numeric;
