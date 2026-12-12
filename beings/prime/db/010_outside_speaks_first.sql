-- An outside may open a session by speaking first, as when a watch its inside set has matched.
-- Applied as postgres, after the files before it.
SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('010_outside_speaks_first');
GRANT INSERT ON being.sessions TO prime_outside;
